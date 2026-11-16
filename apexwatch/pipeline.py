"""Wires everything together: source -> detector -> recorder -> dispatcher, plus bridge/RTSP."""
from __future__ import annotations

import logging
import platform
import subprocess
import threading
import time
from pathlib import Path

from .bridge import BridgeServer, RtspPublisher
from .config import Config
from .detect import MotionDetector, in_schedule
from .frames import Frame
from .notify import Dispatcher, Notification, build_destinations
from .record import Event, Recorder
from .sources import build_source

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.name = cfg["general"]["name"]
        self.started = time.time()
        self.running = False
        self.armed = bool(cfg["detection"].get("armed", True))
        self.detection_enabled = bool(cfg["detection"].get("enabled", True))
        det = cfg["detection"]
        self.detector = MotionDetector(
            analysis_width=int(det["analysis_width"]), sensitivity=int(det["sensitivity"]),
            min_changed_percent=float(det["min_changed_percent"]), min_frames=int(det["min_frames"]),
            background_seconds=float(det["background_seconds"]), frame_skip=int(det["frame_skip"]), zones=det.get("zones") or [])
        self.schedule = det.get("schedule") or []
        self.recorder = Recorder(cfg["recording"], cfg.data_dir, self.name, self._on_event)
        n = cfg["notifications"]
        self.destinations = build_destinations(n.get("destinations") or [])
        qf = n.get("queue_file") or (cfg.data_dir / "notify-queue.jsonl")
        self.dispatcher = Dispatcher(self.destinations, int(n["retry_attempts"]), float(n["retry_backoff_seconds"]), Path(qf))
        self.source = build_source(cfg["camera"], self._on_frame)
        s = cfg["server"]
        self.bridge = BridgeServer(self, s["bind"], int(s["port"]), s.get("username"), s.get("password"),
                                   int(s.get("stream_fps") or 0), int(s.get("stream_quality") or 0)) if s.get("enabled", True) else None
        r = cfg["rtsp_publish"]
        self.rtsp = RtspPublisher(r["url"], int(r.get("fps", 15))) if r.get("enabled") else None
        self._manual_until = 0.0
        self._lock = threading.Lock()
        self.frames = 0
        self.decode_errors = 0
        self.motion = False
        self.changed_percent = 0.0
        self._fps_window: list[float] = []
        self._housekeeper: threading.Thread | None = None
        self._stop = threading.Event()

    # -- lifecycle ------------------------------------------------------------
    def start(self) -> None:
        self.running = True
        log.info("apexwatch starting: camera=%s destinations=%s", self.cfg["camera"]["type"],
                 [d.name for d in self.destinations] or "none")
        if self.bridge:
            self.bridge.start()
        if self.rtsp:
            self.rtsp.start()
        self.dispatcher.retry_queue()
        self.source.start()
        self._housekeeper = threading.Thread(target=self._housekeeping, name="housekeeping", daemon=True)
        self._housekeeper.start()

    def stop(self) -> None:
        log.info("stopping")
        self.running = False
        self._stop.set()
        self.source.stop()
        self.recorder.stop()
        if self.rtsp:
            self.rtsp.stop()
        if self.bridge:
            self.bridge.stop()
        self.dispatcher.shutdown(wait=True)

    def run_forever(self) -> None:
        self.start()
        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    # -- frame path -----------------------------------------------------------
    def _on_frame(self, f: Frame) -> None:
        self.frames += 1
        self._fps_window.append(f.ts)
        if len(self._fps_window) > 200:
            del self._fps_window[:-200]
        if self.bridge:
            self.bridge.on_frame(f)
        if self.rtsp:
            self.rtsp.on_frame(f)
        motion = False
        percent = 0.0
        if self.detection_enabled:
            res = self.detector.process(f)
            if res is None and self.detector.frame_skip:
                motion, percent = self.motion, self.changed_percent   # reuse last verdict on skipped frames
            elif res is None:
                self.decode_errors += 1
            else:
                motion, percent = res.motion, res.changed_percent
        active = self.armed and in_schedule(self.schedule)
        manual = f.ts < self._manual_until
        self.motion, self.changed_percent = motion, percent
        self.recorder.push(f, (motion and active) or manual, percent)

    # -- events ---------------------------------------------------------------
    def _on_event(self, ev: Event) -> None:
        log.info("event %s finalised: video=%s snapshot=%s", ev.id, ev.video_path, ev.snapshot_path)
        n = self.cfg["notifications"]
        when = time.localtime(ev.started)
        msg = str(n.get("message", "")).format(name=self.name, datetime=time.strftime("%Y-%m-%d %H:%M:%S", when),
                                               date=time.strftime("%Y-%m-%d", when), time=time.strftime("%H:%M:%S", when),
                                               duration=ev.duration, peak=ev.peak_percent, event_id=ev.id)
        note = Notification(
            title=f"Motion: {self.name}", message=msg, event_id=ev.id, timestamp=ev.started,
            video=ev.video_path, snapshot=ev.snapshot_path, attach_video=bool(n.get("attach_video", True)),
            attach_snapshot=bool(n.get("attach_snapshot", True)),
            max_attachment_bytes=int(float(n.get("max_attachment_mb", 45)) * 1024 * 1024),
            meta={"name": self.name, "duration": ev.duration, "peak_percent": ev.peak_percent,
                  "video_url": f"/recordings/{ev.video_path.parent.name}/{ev.video_path.name}" if ev.video_path else None},
        )
        self.dispatcher.dispatch(note)

    # -- controls -------------------------------------------------------------
    def set_armed(self, armed: bool) -> None:
        self.armed = armed
        log.info("detection %s", "armed" if armed else "disarmed")

    def manual_trigger(self, seconds: float = 0.0) -> None:
        self._manual_until = time.time() + (seconds or float(self.cfg["recording"].get("fixed_seconds", 30)))

    def test_notify(self) -> list[tuple[str, bool, str]]:
        snap = None
        if self.bridge and self.bridge.latest.frame:
            snap = self.cfg.data_dir / "test-snapshot.jpg"
            snap.write_bytes(self.bridge.latest.frame.jpeg)
        n = Notification(title=f"apexwatch test: {self.name}", message="Test notification. If you can read this, delivery works.",
                         event_id="test", timestamp=time.time(), snapshot=snap, attach_video=False)
        return self.dispatcher.dispatch_sync(n)

    # -- status ---------------------------------------------------------------
    def fps(self) -> float:
        w = self._fps_window
        if len(w) < 2:
            return 0.0
        span = w[-1] - w[0]
        return (len(w) - 1) / span if span > 0 else 0.0

    def healthy(self) -> bool:
        return self.source.connected and (time.time() - self.source.last_frame_ts) < 10

    def status(self) -> dict:
        det = self.cfg["detection"]
        rec = self.cfg["recording"]
        return {
            "name": self.name, "uptime_h": round((time.time() - self.started) / 3600, 2), "armed": self.armed,
            "in_schedule": in_schedule(self.schedule), "detection_enabled": self.detection_enabled,
            "recording": self.recorder.recording, "motion": self.motion, "changed_percent": round(self.changed_percent, 2),
            "detection_threshold": det["min_changed_percent"], "recording_mode": rec["mode"],
            "pre_roll": rec["pre_roll_seconds"], "post_roll": rec["post_roll_seconds"] if rec["mode"] == "event" else rec["fixed_seconds"],
            "fps": round(self.fps(), 1), "frames": self.frames, "decode_errors": self.decode_errors,
            "stream_clients": self.bridge.clients if self.bridge else 0, "events": len(self.recorder.events),
            "disk_free_gb": self.recorder.disk_free_gb(), "notify": self.dispatcher.stats,
            "destinations": [{"name": d.name, "type": d.type} for d in self.destinations],
            "source": self.source.status(), "host": platform.node(),
        }

    # -- housekeeping ---------------------------------------------------------
    def _housekeeping(self) -> None:
        last_cleanup = 0.0
        wifi = self.cfg.get("wifi") or {}
        last_wifi = 0.0
        while not self._stop.is_set():
            now = time.time()
            if now - last_cleanup > 3600:
                last_cleanup = now
                try:
                    self.recorder.cleanup()
                except Exception:
                    log.exception("retention cleanup failed")
            if wifi.get("auto_connect") and wifi.get("ssid") and now - last_wifi > float(wifi.get("check_interval_seconds", 15)):
                last_wifi = now
                if not self.source.connected:
                    try:
                        ensure_wifi(wifi["ssid"], wifi.get("password"), wifi.get("interface"))
                    except Exception as e:  # noqa: BLE001
                        log.warning("wifi auto-connect failed: %s", e)
            self._stop.wait(2)


def ensure_wifi(ssid: str, password: str | None, iface: str | None = None) -> None:
    """Best-effort re-association with the camera's access point (nmcli on Linux, netsh on Windows)."""
    system = platform.system()
    if system == "Linux":
        cur = subprocess.run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], capture_output=True, text=True)
        if f"yes:{ssid}" in cur.stdout:
            return
        log.info("wifi: connecting to %s", ssid)
        cmd = ["nmcli", "dev", "wifi", "connect", ssid]
        if password:
            cmd += ["password", password]
        if iface:
            cmd += ["ifname", iface]
        subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    elif system == "Windows":
        cur = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True)
        if ssid in cur.stdout and "connected" in cur.stdout.lower():
            return
        log.info("wifi: connecting to %s", ssid)
        cmd = ["netsh", "wlan", "connect", f"name={ssid}"]
        if iface:
            cmd.append(f"interface={iface}")
        subprocess.run(cmd, capture_output=True, text=True, timeout=60)
