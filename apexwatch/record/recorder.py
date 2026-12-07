"""Event recorder: pre-roll + motion + post-roll -> video clip (+ snapshot).

Frames are JPEG; the clip is written through ffmpeg (H.264 mp4 by default or
``copy`` to keep MJPEG with zero CPU) or, without ffmpeg, as an MJPEG AVI.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..frames import Frame, jpeg_dimensions
from ..sources.ffmpeg_source import find_ffmpeg
from .avi import AviMjpegWriter
from .ringbuffer import FrameRing

log = logging.getLogger(__name__)


@dataclass
class Event:
    id: str
    name: str
    started: float
    ended: float | None = None
    video_path: Path | None = None
    snapshot_path: Path | None = None
    frames: int = 0
    peak_percent: float = 0.0
    duration: float = 0.0
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "started": self.started, "ended": self.ended,
            "video": str(self.video_path) if self.video_path else None,
            "snapshot": str(self.snapshot_path) if self.snapshot_path else None,
            "frames": self.frames, "peak_percent": round(self.peak_percent, 2), "duration": round(self.duration, 1),
            **self.extra,
        }


class _ClipWriter:
    def __init__(self, path: Path, container: str, encode: str, fps: float, crf: int, preset: str,
                 first: bytes):
        self.path = path
        self.tmp = path.with_suffix(path.suffix + ".part")
        w, h = jpeg_dimensions(first)
        self.fps = max(1.0, fps)
        self.proc: subprocess.Popen | None = None
        self.avi: AviMjpegWriter | None = None
        ffmpeg = find_ffmpeg()
        if container == "avi" or not ffmpeg:
            if not ffmpeg:
                log.warning("ffmpeg not found: writing MJPEG AVI instead of %s", container)
            self.tmp = path.with_suffix(".avi.part")
            self.path = path.with_suffix(".avi")
            self.avi = AviMjpegWriter(self.tmp, w or 1280, h or 720, self.fps)
            return
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-f", "mjpeg", "-framerate", f"{self.fps:.3f}", "-i", "pipe:0", "-an"]
        if encode == "copy":
            cmd += ["-c:v", "copy"]
        else:
            cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
                    "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
        if container == "mp4":
            cmd += ["-movflags", "+faststart"]
        cmd += ["-f", {"mp4": "mp4", "mkv": "matroska"}[container], str(self.tmp)]
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creation)

    def write(self, jpeg: bytes) -> None:
        if self.avi:
            self.avi.write(jpeg)
        elif self.proc and self.proc.stdin:
            self.proc.stdin.write(jpeg)

    def close(self) -> Path:
        if self.avi:
            self.avi.close()
        elif self.proc:
            try:
                # communicate() closes stdin itself (that is ffmpeg's end-of-input). Closing it
                # first breaks on Python 3.10, where communicate() flushes stdin before closing it.
                _, err = self.proc.communicate(timeout=120)
                if self.proc.returncode != 0:
                    log.error("ffmpeg clip writer failed: %s", err.decode(errors="replace")[-500:])
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.tmp.exists():
            os.replace(self.tmp, self.path)
        return self.path


class Recorder:
    def __init__(self, cfg: dict, data_dir: Path, name: str, on_event: Callable[[Event], None]):
        self.cfg = cfg
        self.data_dir = Path(data_dir)
        self.name = name
        self.on_event = on_event
        self.ring = FrameRing(float(cfg.get("pre_roll_seconds", 5)))
        self.mode = cfg.get("mode", "event")
        self.post_roll = float(cfg.get("post_roll_seconds", 10))
        self.fixed_seconds = float(cfg.get("fixed_seconds", 30))
        self.max_clip = float(cfg.get("max_clip_seconds", 120))
        self.min_clip = float(cfg.get("min_clip_seconds", 2))
        self.cooldown = float(cfg.get("cooldown_seconds", 5))
        self._lock = threading.Lock()
        self._active: Event | None = None
        self._writer: _ClipWriter | None = None
        self._last_motion_ts = 0.0
        self._last_end_ts = float("-inf")
        self._fps_est = 10.0
        self._fps_last = 0.0
        self._fps_count = 0
        self.events: list[Event] = []
        self._seq = 0

    # ------------------------------------------------------------------
    @property
    def recording(self) -> bool:
        return self._active is not None

    def _estimate_fps(self, f: Frame) -> None:
        if not self._fps_last:
            self._fps_last = f.ts
            return
        self._fps_count += 1
        dt = f.ts - self._fps_last
        if dt >= 2.0:
            self._fps_est = max(1.0, min(60.0, self._fps_count / dt))
            self._fps_last = f.ts
            self._fps_count = 0

    def push(self, frame: Frame, motion: bool, percent: float = 0.0) -> None:
        """Feed every frame; ``motion`` is the detector verdict for this frame."""
        self._estimate_fps(frame)
        with self._lock:
            if self._active is None:
                self.ring.push(frame)
                if motion and (frame.ts - self._last_end_ts) >= self.cooldown:
                    self._start(frame, percent)
                return
            ev = self._active
            ev.frames += 1
            ev.peak_percent = max(ev.peak_percent, percent)
            if motion:
                self._last_motion_ts = frame.ts
            if self._writer:
                try:
                    self._writer.write(frame.jpeg)
                except (BrokenPipeError, OSError) as e:
                    log.error("clip writer broke: %s", e)
                    self._finish(frame.ts)
                    return
            elapsed = frame.ts - ev.started
            if self.mode == "fixed":
                if elapsed >= self.fixed_seconds:
                    self._finish(frame.ts)
            else:
                if (frame.ts - self._last_motion_ts) >= self.post_roll or elapsed >= self.max_clip:
                    self._finish(frame.ts)

    def _start(self, frame: Frame, percent: float) -> None:
        self._seq += 1
        t = time.localtime(frame.ts)
        stamp_date, stamp_time = time.strftime("%Y-%m-%d", t), time.strftime("%H-%M-%S", t)
        base = str(self.cfg.get("filename", "{name}_{date}_{time}")).format(
            name=self.name, date=stamp_date, time=stamp_time, seq=self._seq)
        day_dir = self.data_dir / stamp_date
        day_dir.mkdir(parents=True, exist_ok=True)
        container = self.cfg.get("container", "mp4")
        ev = Event(id=f"{stamp_date}_{stamp_time}_{self._seq}", name=self.name, started=frame.ts, peak_percent=percent)
        pre = self.ring.drain()
        ev.frames = len(pre) + 1
        if self.cfg.get("snapshot", True):
            ev.snapshot_path = day_dir / f"{base}.jpg"
            try:
                ev.snapshot_path.write_bytes(frame.jpeg)
            except OSError as e:
                log.error("cannot write snapshot: %s", e)
                ev.snapshot_path = None
        if self.cfg.get("enabled", True):
            ev.video_path = day_dir / f"{base}.{container}"
            first = pre[0].jpeg if pre else frame.jpeg
            try:
                self._writer = _ClipWriter(ev.video_path, container, self.cfg.get("encode", "h264"),
                                           self._fps_est, int(self.cfg.get("h264_crf", 23)),
                                           str(self.cfg.get("h264_preset", "veryfast")), first)
                for f in pre:
                    self._writer.write(f.jpeg)
                self._writer.write(frame.jpeg)
            except Exception as e:  # noqa: BLE001
                log.error("cannot start clip writer: %s", e)
                self._writer = None
                ev.video_path = None
        # the pre-roll starts the clip; keep the real start for duration purposes
        ev.started = pre[0].ts if pre else frame.ts
        self._active = ev
        self._last_motion_ts = frame.ts
        log.info("event %s started (motion %.1f%%, pre-roll %d frames)", ev.id, percent, len(pre))

    def _finish(self, ts: float) -> None:
        ev = self._active
        if ev is None:
            return
        self._active = None
        ev.ended = ts
        ev.duration = ts - ev.started
        self._last_end_ts = ts
        writer, self._writer = self._writer, None
        log.info("event %s ended after %.1fs (%d frames); finalising clip", ev.id, ev.duration, ev.frames)

        def finalize() -> None:
            if writer:
                try:
                    ev.video_path = writer.close()
                except Exception as e:  # noqa: BLE001
                    log.error("finalising clip failed: %s", e)
                    ev.video_path = None
            if ev.duration < self.min_clip:
                log.info("event %s shorter than min_clip_seconds; discarding", ev.id)
                for p in (ev.video_path, ev.snapshot_path):
                    if p and p.exists():
                        p.unlink(missing_ok=True)
                return
            self.events.append(ev)
            del self.events[:-200]
            try:
                self.on_event(ev)
            except Exception:
                log.exception("on_event handler failed")

        threading.Thread(target=finalize, name="clip-finalize", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            if self._active:
                self._finish(time.time())

    # -- retention ---------------------------------------------------------
    def cleanup(self) -> int:
        """Delete recordings older than retention_days, then oldest until under retention_max_gb."""
        days = self.cfg.get("retention_days")
        max_gb = self.cfg.get("retention_max_gb")
        removed = 0
        files = sorted((p for p in self.data_dir.rglob("*") if p.is_file() and p.suffix in (".mp4", ".mkv", ".avi", ".jpg")),
                       key=lambda p: p.stat().st_mtime)
        if days:
            cutoff = time.time() - float(days) * 86400
            for p in list(files):
                if p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
                    files.remove(p)
                    removed += 1
        if max_gb:
            limit = float(max_gb) * (1 << 30)
            total = sum(p.stat().st_size for p in files)
            while files and total > limit:
                p = files.pop(0)
                total -= p.stat().st_size
                p.unlink(missing_ok=True)
                removed += 1
        for d in sorted((d for d in self.data_dir.iterdir() if d.is_dir()), reverse=True):
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass
        if removed:
            log.info("retention: removed %d old files", removed)
        return removed

    def disk_free_gb(self) -> float:
        return shutil.disk_usage(self.data_dir).free / (1 << 30)
