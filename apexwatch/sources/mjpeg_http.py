"""Pure-Python HTTP multipart MJPEG source (e.g. motion's stream, another apexwatch bridge,
or an IP camera's /video.mjpg).  No ffmpeg needed."""
from __future__ import annotations

import logging

import requests

from .base import BaseSource, FrameCallback, SourceError
from .ffmpeg_source import split_mjpeg

log = logging.getLogger(__name__)


class MjpegHttpSource(BaseSource):
    name = "mjpeg_http"

    def __init__(self, on_frame: FrameCallback, url: str, username: str | None = None,
                 password: str | None = None, **kw):
        super().__init__(on_frame, **kw)
        self.url = url
        self.auth = (username, password) if username else None

    def _run_once(self) -> None:
        with requests.get(self.url, stream=True, timeout=(5, 10), auth=self.auth) as r:
            if r.status_code != 200:
                raise SourceError(f"HTTP {r.status_code} from {self.url}")
            buf = bytearray()
            for chunk in r.iter_content(chunk_size=65536):
                if self.stopping():
                    return
                if not chunk:
                    continue
                buf.extend(chunk)
                for jpeg in split_mjpeg(buf):
                    if not self.connected:
                        self.connected = True
                        log.info("[mjpeg_http] receiving video")
                    self._emit(jpeg)
        raise SourceError("stream ended")
