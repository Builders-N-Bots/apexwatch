"""Generic source via ffmpeg: RTSP/RTMP/HTTP streams, V4L2 devices (/dev/video0),
Windows DirectShow (``video=Apexcam``), HDMI capture dongles ...  ffmpeg decodes
whatever it is and hands us an MJPEG pipe which we split into JPEG frames.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys

from .base import BaseSource, FrameCallback, SourceError

log = logging.getLogger(__name__)


def find_ffmpeg() -> str | None:
    exe = os.environ.get("APEXWATCH_FFMPEG") or shutil.which("ffmpeg")
    if exe:
        return exe
    for cand in ("/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg", r"C:\ffmpeg\bin\ffmpeg.exe"):
        if os.path.exists(cand):
            return cand
    return None


def build_input_args(url: str, extra: list[str] | None = None) -> list[str]:
    args: list[str] = []
    if url.startswith("rtsp://"):
        args += ["-rtsp_transport", "tcp", "-stimeout", "5000000"]
    elif url.startswith("/dev/video"):
        args += ["-f", "v4l2"]
    elif url.startswith("video=") or url.startswith("dshow:"):
        args += ["-f", "dshow"]
        url = url[len("dshow:"):] if url.startswith("dshow:") else url
    elif url.startswith(("http://", "https://")):
        args += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
    args += list(extra or [])
    args += ["-i", url]
    return args


class FfmpegSource(BaseSource):
    name = "ffmpeg"

    def __init__(self, on_frame: FrameCallback, url: str, fps: int = 10, scale: str | None = None,
                 input_args: list[str] | None = None, quality: int = 5, **kw):
        super().__init__(on_frame, **kw)
        self.url, self.fps, self.scale, self.input_args, self.quality = url, fps, scale, input_args or [], quality
        self.proc: subprocess.Popen | None = None

    def command(self) -> list[str]:
        exe = find_ffmpeg()
        if not exe:
            raise SourceError("ffmpeg not found; install it or set APEXWATCH_FFMPEG")
        vf = [f"fps={self.fps}"] if self.fps else []
        if self.scale:
            vf.append(f"scale={self.scale}")
        cmd = [exe, "-hide_banner", "-loglevel", "warning", "-nostdin"]
        cmd += build_input_args(self.url, self.input_args)
        cmd += ["-an"]
        if vf:
            cmd += ["-vf", ",".join(vf)]
        cmd += ["-c:v", "mjpeg", "-q:v", str(self.quality), "-f", "mjpeg", "pipe:1"]
        return cmd

    def _run_once(self) -> None:
        cmd = self.command()
        log.info("[ffmpeg] %s", " ".join(cmd))
        creation = 0
        if sys.platform == "win32":
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                     creationflags=creation)
        assert self.proc.stdout is not None
        buf = bytearray()
        try:
            while not self.stopping():
                chunk = self.proc.stdout.read(65536)
                if not chunk:
                    err = b""
                    if self.proc.stderr:
                        try:
                            err = self.proc.stderr.read() or b""
                        except Exception:
                            pass
                    raise SourceError(f"ffmpeg exited ({self.proc.poll()}): {err.decode(errors='replace')[-400:]}")
                buf.extend(chunk)
                for jpeg in split_mjpeg(buf):
                    if not self.connected:
                        self.connected = True
                        log.info("[ffmpeg] receiving video")
                    self._emit(jpeg)
        finally:
            self._kill()

    def _kill(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()
        self.proc = None

    def stop(self) -> None:
        super().stop()
        self._kill()


def split_mjpeg(buf: bytearray) -> list[bytes]:
    """Extract complete JPEGs (SOI..EOI) from a raw MJPEG byte buffer, in place."""
    out: list[bytes] = []
    while True:
        soi = buf.find(b"\xff\xd8")
        if soi < 0:
            if len(buf) > 1:
                del buf[:-1]
            return out
        eoi = buf.find(b"\xff\xd9", soi + 2)
        if eoi < 0:
            if soi > 0:
                del buf[:soi]
            return out
        out.append(bytes(buf[soi:eoi + 2]))
        del buf[:eoi + 2]
