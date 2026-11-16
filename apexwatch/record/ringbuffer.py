from __future__ import annotations

import threading
from collections import deque

from ..frames import Frame


class FrameRing:
    """Keeps the last N seconds of frames (pre-roll)."""

    def __init__(self, seconds: float):
        self.seconds = float(seconds)
        self._q: deque[Frame] = deque()
        self._lock = threading.Lock()

    def push(self, f: Frame) -> None:
        with self._lock:
            self._q.append(f)
            cutoff = f.ts - self.seconds
            while self._q and self._q[0].ts < cutoff:
                self._q.popleft()

    def drain(self) -> list[Frame]:
        with self._lock:
            items = list(self._q)
            self._q.clear()
            return items

    def snapshot(self) -> list[Frame]:
        with self._lock:
            return list(self._q)

    def __len__(self) -> int:
        return len(self._q)
