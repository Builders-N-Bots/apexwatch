from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from ..frames import Frame

log = logging.getLogger(__name__)

FrameCallback = Callable[[Frame], None]


class SourceError(Exception):
    pass


class BaseSource:
    """A source produces JPEG frames and pushes them to a callback.

    Subclasses implement ``_run_once`` which must block while connected and
    raise (or return) when the connection is lost.  ``start`` runs it under a
    supervisor thread that reconnects with exponential backoff.
    """

    name = "base"

    def __init__(self, on_frame: FrameCallback, reconnect_min: float = 2.0, reconnect_max: float = 30.0):
        self.on_frame = on_frame
        self.reconnect_min = reconnect_min
        self.reconnect_max = reconnect_max
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.connected = False
        self.last_frame_ts = 0.0
        self.frames = 0
        self.last_error: str | None = None
        self.info: dict = {}
        self._seq = 0

    # --- subclass API -----------------------------------------------------
    def _run_once(self) -> None:
        raise NotImplementedError

    def _emit(self, jpeg: bytes, ts: float | None = None) -> None:
        self._seq += 1
        f = Frame(jpeg=jpeg, ts=ts or time.time(), seq=self._seq)
        self.frames += 1
        self.last_frame_ts = f.ts
        try:
            self.on_frame(f)
        except Exception:  # never let a consumer kill the source
            log.exception("frame consumer raised")

    # --- lifecycle --------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._supervise, name=f"source-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)

    def stopping(self) -> bool:
        return self._stop.is_set()

    def _supervise(self) -> None:
        delay = self.reconnect_min
        while not self._stop.is_set():
            started = time.time()
            try:
                log.info("[%s] connecting", self.name)
                self._run_once()
                self.last_error = None
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("[%s] disconnected: %s", self.name, self.last_error)
            finally:
                self.connected = False
            if self._stop.is_set():
                break
            # if we were up for a while, reset the backoff
            if time.time() - started > 60:
                delay = self.reconnect_min
            log.info("[%s] reconnecting in %.0fs", self.name, delay)
            self._stop.wait(delay)
            delay = min(delay * 2, self.reconnect_max)

    def status(self) -> dict:
        return {
            "type": self.name,
            "connected": self.connected,
            "frames": self.frames,
            "last_frame_age": round(time.time() - self.last_frame_ts, 1) if self.last_frame_ts else None,
            "last_error": self.last_error,
            "info": self.info,
        }
