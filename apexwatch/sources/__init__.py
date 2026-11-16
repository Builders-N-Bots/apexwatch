from __future__ import annotations

from .base import BaseSource, FrameCallback, SourceError
from .ffmpeg_source import FfmpegSource
from .jieli_ctp import JieliCtpSource
from .mjpeg_http import MjpegHttpSource

__all__ = ["BaseSource", "FrameCallback", "SourceError", "FfmpegSource", "JieliCtpSource",
           "MjpegHttpSource", "build_source"]


def build_source(cam: dict, on_frame: FrameCallback) -> BaseSource:
    common = {
        "reconnect_min": float(cam.get("reconnect_min_seconds", 2)),
        "reconnect_max": float(cam.get("reconnect_max_seconds", 30)),
    }
    t = cam.get("type", "jieli_ctp")
    if t == "jieli_ctp":
        return JieliCtpSource(
            on_frame,
            host=cam.get("host", "192.168.1.1"),
            ctp_port=int(cam.get("ctp_port", 3333)),
            udp_port=int(cam.get("udp_port", 2224)),
            transport=cam.get("transport", "udp"),
            width=int(cam.get("width", 1280)),
            height=int(cam.get("height", 720)),
            fps=int(cam.get("fps", 25)),
            fmt=int(cam.get("format", 0)),
            keepalive_seconds=float(cam.get("keepalive_seconds", 10)),
            stale_seconds=float(cam.get("stale_seconds", 5)),
            **common,
        )
    if t == "ffmpeg":
        return FfmpegSource(on_frame, url=cam["url"], fps=int(cam.get("ffmpeg_fps", 10) or 0),
                            scale=cam.get("ffmpeg_scale"), input_args=cam.get("ffmpeg_input_args") or [], **common)
    if t == "mjpeg_http":
        return MjpegHttpSource(on_frame, url=cam["url"], username=cam.get("username"),
                               password=cam.get("password"), **common)
    raise ValueError(f"unknown camera type {t}")
