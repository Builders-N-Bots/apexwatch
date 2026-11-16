"""Optional: push the live feed as H.264 RTSP to a MediaMTX server so anything that only
speaks RTSP (motion's netcam_url rtsp://, Frigate, Blue Iris, VLC) can consume it."""
from __future__ import annotations

import logging
import subprocess
import sys
import threading

from ..frames import Frame
from ..sources.ffmpeg_source import find_ffmpeg

log = logging.getLogger(__name__)


class RtspPublisher:
    def __init__(self, url: str, fps: int = 15):
        self.url, self.fps = url, fps
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._stop = False

    def start(self) -> None:
        exe = find_ffmpeg()
        if not exe:
            log.error("rtsp_publish enabled but ffmpeg not found")
            return
        cmd = [exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-re", "-f", "mjpeg", "-framerate", str(self.fps),
               "-i", "pipe:0", "-an", "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
               "-pix_fmt", "yuv420p", "-g", str(self.fps * 2), "-f", "rtsp", "-rtsp_transport", "tcp", self.url]
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=creation)
        log.info("publishing RTSP to %s", self.url)

    def on_frame(self, f: Frame) -> None:
        with self._lock:
            if self._stop or not self.proc or self.proc.poll() is not None:
                if self.proc and self.proc.poll() is not None and not self._stop:
                    log.warning("rtsp publisher exited (%s); restarting", self.proc.returncode)
                    self.start()
                return
            try:
                self.proc.stdin.write(f.jpeg)  # type: ignore[union-attr]
            except (BrokenPipeError, OSError):
                pass

    def stop(self) -> None:
        self._stop = True
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()  # type: ignore[union-attr]
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()
