"""Frame-differencing motion detector (numpy + Pillow, no OpenCV required).

Algorithm: each frame is decoded to a small grayscale image, compared against a
running-average background; pixels whose absolute difference exceeds
``sensitivity`` are "changed".  If the changed fraction (inside include zones,
outside exclude zones) exceeds ``min_changed_percent`` for ``min_frames``
consecutive frames, motion is reported.  The background adapts with a time
constant of ``background_seconds`` so lighting drift does not trigger; while
motion is present adaptation is slowed (x2) so a person standing still is not
absorbed immediately.  Being time based, behaviour is the same at 10 or 25 fps.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from dataclasses import dataclass

import numpy as np

from ..frames import Frame

log = logging.getLogger(__name__)

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@dataclass
class Zone:
    x: float
    y: float
    w: float
    h: float
    mode: str = "include"   # include | exclude

    @classmethod
    def from_dict(cls, d: dict) -> "Zone":
        return cls(float(d.get("x", 0)), float(d.get("y", 0)), float(d.get("w", 100)), float(d.get("h", 100)),
                   str(d.get("mode", "include")))


def build_mask(shape: tuple[int, int], zones: list[Zone]) -> np.ndarray | None:
    if not zones:
        return None
    h, w = shape
    includes = [z for z in zones if z.mode == "include"]
    mask = np.zeros((h, w), dtype=bool) if includes else np.ones((h, w), dtype=bool)
    for z in zones:
        x0, y0 = int(w * z.x / 100), int(h * z.y / 100)
        x1, y1 = int(w * (z.x + z.w) / 100), int(h * (z.y + z.h) / 100)
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        mask[y0:y1, x0:x1] = z.mode == "include"
    return mask


def in_schedule(schedule: list[dict], now: dt.datetime | None = None) -> bool:
    """True if detection is active now.  Empty schedule = always active.
    Each entry: {days: [mon, ...] (optional), start: "22:00", end: "06:00"}; ranges may cross midnight."""
    if not schedule:
        return True
    now = now or dt.datetime.now()
    day = DAYS[now.weekday()]
    t = now.time()
    for entry in schedule:
        days = [d[:3].lower() for d in entry.get("days", DAYS)]
        start = dt.time.fromisoformat(str(entry.get("start", "00:00")))
        end = dt.time.fromisoformat(str(entry.get("end", "23:59:59")))
        if start <= end:
            if day in days and start <= t <= end:
                return True
        else:  # crosses midnight: today after start, or (yesterday in days) before end
            if day in days and t >= start:
                return True
            yday = DAYS[(now.weekday() - 1) % 7]
            if yday in days and t <= end:
                return True
    return False


@dataclass
class MotionResult:
    motion: bool
    changed_percent: float
    frame: Frame


class MotionDetector:
    def __init__(self, analysis_width: int = 320, sensitivity: int = 25, min_changed_percent: float = 1.5,
                 min_frames: int = 2, background_seconds: float = 2.0, frame_skip: int = 0,
                 zones: list[dict] | None = None):
        self.analysis_width = analysis_width
        self.sensitivity = float(sensitivity)
        self.min_changed_percent = float(min_changed_percent)
        self.min_frames = max(1, int(min_frames))
        self.background_seconds = max(0.1, float(background_seconds))
        self.frame_skip = max(0, int(frame_skip))
        self._last_ts = 0.0
        self.zones = [Zone.from_dict(z) for z in (zones or [])]
        self._bg: np.ndarray | None = None
        self._mask: np.ndarray | None = None
        self._mask_count = 0
        self._streak = 0
        self._skip = 0
        self.last_percent = 0.0
        self.last_motion = False

    def reset(self) -> None:
        self._bg = None
        self._streak = 0

    def process(self, frame: Frame) -> MotionResult | None:
        """Returns None for skipped frames, else a MotionResult."""
        if self.frame_skip:
            self._skip = (self._skip + 1) % (self.frame_skip + 1)
            if self._skip:
                return None
        try:
            g = frame.gray_small(self.analysis_width)
        except Exception as e:  # corrupt JPEG from a lossy Wi-Fi link
            log.debug("skip undecodable frame: %s", e)
            return None
        if self._bg is None or self._bg.shape != g.shape:
            self._bg = g.copy()
            self._mask = build_mask(g.shape, self.zones)
            self._mask_count = int(self._mask.sum()) if self._mask is not None else g.size
            self._last_ts = frame.ts
            return MotionResult(False, 0.0, frame)
        dt_s = min(1.0, max(0.0, frame.ts - self._last_ts))
        self._last_ts = frame.ts
        diff = np.abs(g - self._bg)
        changed = diff > self.sensitivity
        if self._mask is not None:
            changed &= self._mask
        percent = 100.0 * float(changed.sum()) / max(1, self._mask_count)
        motion_now = percent >= self.min_changed_percent
        if motion_now:
            self._streak += 1
            tau = self.background_seconds * 2.0   # adapt slower while something moves
        else:
            self._streak = 0
            tau = self.background_seconds
        lr = 1.0 - math.exp(-dt_s / tau) if dt_s > 0 else 0.0
        self._bg += lr * (g - self._bg)
        motion = self._streak >= self.min_frames
        self.last_percent = percent
        self.last_motion = motion
        return MotionResult(motion, percent, frame)
