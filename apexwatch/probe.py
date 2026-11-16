"""Camera discovery: figure out HOW the camera can be reached and print a config suggestion.

Checks, in order:
  1. ICMP/TCP reachability of the host (default 192.168.1.1)
  2. Jieli CTP on TCP 3333: handshake, dump the NOTIFY state (model/firmware/SSID/battery/SD),
     open the live stream and count JPEG frames for a few seconds (UDP, then TCP 2229)
  3. HTTP 8080 (Jieli file server: /mnt/spiflash/res/dev_desc.txt)
  4. RTSP 554 with common paths (via ffprobe when available)
  5. Local video devices (/dev/video* on Linux, DirectShow on Windows) - USB webcam / HDMI capture
"""
from __future__ import annotations

import glob
import json
import platform
import socket
import subprocess
import sys
import time

import requests

from .sources.ffmpeg_source import find_ffmpeg
from .sources.jieli_ctp import PORT_CTP, PORT_HTTP, PORT_TCP_STREAM, JieliCtpSource

RTSP_PATHS = ["", "/live", "/stream1", "/stream", "/live/ch00_0", "/h264", "/mjpeg", "/video", "/cam", "/11", "/1"]


def tcp_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_ctp(host: str, seconds: float = 6.0, transport: str = "udp", width: int = 1280, height: int = 720,
              fps: int = 25) -> dict:
    frames: list[int] = []
    sizes: list[int] = []
    last: list[bytes] = [b""]

    def on_frame(f):
        frames.append(f.seq)
        sizes.append(len(f.jpeg))
        last[0] = f.jpeg

    src = JieliCtpSource(on_frame, host=host, transport=transport, width=width, height=height, fps=fps,
                         stale_seconds=seconds, reconnect_min=1, reconnect_max=1)
    result: dict = {"transport": transport, "ok": False}
    try:
        from .sources.jieli_ctp import CtpConnection
        ctp = CtpConnection(host, PORT_CTP, timeout=4)
        try:
            src.handshake(ctp)
            result["camera"] = src.info
            result["raw_state"] = {k: v for k, v in ctp.state.items()}
        finally:
            ctp.close()
        # now stream through the regular machinery for N seconds
        src.start()
        t0 = time.time()
        while time.time() - t0 < seconds:
            time.sleep(0.2)
        src.stop()
        result["frames"] = len(frames)
        result["fps"] = round(len(frames) / seconds, 1)
        result["avg_jpeg_kb"] = round(sum(sizes) / len(sizes) / 1024, 1) if sizes else 0
        result["ok"] = len(frames) > 0
        result["last_error"] = src.last_error
        if frames:
            from .frames import jpeg_dimensions
            result["resolution"] = "x".join(map(str, jpeg_dimensions(last[0])))
    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
    return result


def probe_http(host: str) -> dict:
    out: dict = {"port_open": tcp_open(host, PORT_HTTP)}
    if out["port_open"]:
        try:
            r = requests.get(f"http://{host}:{PORT_HTTP}/mnt/spiflash/res/dev_desc.txt", timeout=4)
            out["dev_desc_status"] = r.status_code
            out["dev_desc"] = r.text[:500]
        except Exception as e:  # noqa: BLE001
            out["error"] = str(e)
    return out


def probe_rtsp(host: str) -> dict:
    out: dict = {"port_open": tcp_open(host, 554)}
    if not out["port_open"]:
        return out
    ffmpeg = find_ffmpeg()
    ffprobe = ffmpeg.replace("ffmpeg", "ffprobe") if ffmpeg else None
    found = []
    for p in RTSP_PATHS:
        url = f"rtsp://{host}:554{p}"
        if ffprobe:
            r = subprocess.run([ffprobe, "-v", "error", "-rtsp_transport", "tcp", "-show_streams", "-of", "json", url],
                               capture_output=True, text=True, timeout=10)
            if r.returncode == 0 and '"codec_type": "video"' in r.stdout:
                found.append(url)
        else:
            found.append(url + " (untested: ffprobe missing)")
    out["working_urls"] = found
    return out


def probe_local_devices() -> dict:
    sysname = platform.system()
    out: dict = {"platform": sysname}
    if sysname == "Linux":
        devs = sorted(glob.glob("/dev/video*"))
        out["devices"] = devs
        ffmpeg = find_ffmpeg()
        names = {}
        for d in devs:
            try:
                r = subprocess.run(["v4l2-ctl", "-d", d, "--info"], capture_output=True, text=True, timeout=5)
                for ln in r.stdout.splitlines():
                    if "Card type" in ln:
                        names[d] = ln.split(":", 1)[1].strip()
            except Exception:
                pass
        out["names"] = names
        if not devs and ffmpeg:
            out["hint"] = "no /dev/video*: on WSL2 USB devices need usbipd-win (see docs/WSL.md)"
    elif sysname == "Windows":
        ffmpeg = find_ffmpeg()
        if ffmpeg:
            r = subprocess.run([ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                               capture_output=True, text=True, timeout=10)
            out["dshow"] = [ln.strip() for ln in r.stderr.splitlines() if "(video)" in ln]
        else:
            out["hint"] = "install ffmpeg (winget install Gyan.FFmpeg) to list DirectShow devices"
    return out


def run_probe(host: str = "192.168.1.1", seconds: float = 6.0, skip_stream: bool = False) -> dict:
    report: dict = {"host": host, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    report["reachable_ctp_3333"] = tcp_open(host, PORT_CTP)
    report["reachable_tcp_stream_2229"] = tcp_open(host, PORT_TCP_STREAM)
    if report["reachable_ctp_3333"] and not skip_stream:
        report["ctp_udp"] = probe_ctp(host, seconds, "udp")
        if not report["ctp_udp"].get("ok"):
            report["ctp_tcp"] = probe_ctp(host, seconds, "tcp")
    report["http_8080"] = probe_http(host)
    report["rtsp_554"] = probe_rtsp(host)
    report["local_devices"] = probe_local_devices()
    report["suggested_config"] = suggest(report)
    return report


def suggest(report: dict) -> dict:
    host = report["host"]
    if report.get("ctp_udp", {}).get("ok"):
        return {"camera": {"type": "jieli_ctp", "host": host, "transport": "udp"}}
    if report.get("ctp_tcp", {}).get("ok"):
        return {"camera": {"type": "jieli_ctp", "host": host, "transport": "tcp"}}
    rtsp = report.get("rtsp_554", {}).get("working_urls") or []
    if rtsp:
        return {"camera": {"type": "ffmpeg", "url": rtsp[0]}}
    devs = report.get("local_devices", {}).get("devices") or []
    if devs:
        return {"camera": {"type": "ffmpeg", "url": devs[0]}}
    ds = report.get("local_devices", {}).get("dshow") or []
    if ds:
        name = ds[0].split('"')[1] if '"' in ds[0] else ds[0]
        return {"camera": {"type": "ffmpeg", "url": f"video={name}"}}
    return {"note": "Nothing answered. Is this computer connected to the camera's Wi-Fi (press the Up/WiFi button on the "
                    "camera, join 'Action Cam-xxxx' / 'Live DV', password 12345678)? Then re-run: apexwatch probe"}


def print_report(report: dict) -> None:
    print(json.dumps(report, indent=2, default=str))
    s = report.get("suggested_config", {})
    print("\n=== Suggested config.yaml snippet ===")
    import yaml
    print(yaml.safe_dump(s, sort_keys=False))
    sys.stdout.flush()
