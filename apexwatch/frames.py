"""Frame container and JPEG helpers shared by sources, detector and recorder."""
from __future__ import annotations

import io
import time
from dataclasses import dataclass, field

import numpy as np
from PIL import Image


@dataclass
class Frame:
    jpeg: bytes
    ts: float = field(default_factory=time.time)   # wall clock seconds
    seq: int = 0
    width: int = 0
    height: int = 0

    def image(self) -> Image.Image:
        return Image.open(io.BytesIO(self.jpeg))

    def gray_small(self, width: int = 320) -> np.ndarray:
        """Decode to a small grayscale float32 array (fast path using JPEG draft mode)."""
        img = Image.open(io.BytesIO(self.jpeg))
        # draft() lets libjpeg decode at 1/2, 1/4, 1/8 scale: much faster than full decode
        img.draft("L", (width, width))
        img = img.convert("L")
        if img.width > width:
            h = max(1, int(img.height * width / img.width))
            img = img.resize((width, h), Image.BILINEAR)
        return np.asarray(img, dtype=np.float32)

    def size(self) -> tuple[int, int]:
        if not self.width:
            try:
                with Image.open(io.BytesIO(self.jpeg)) as im:
                    self.width, self.height = im.size
            except Exception:
                return (0, 0)
        return (self.width, self.height)


def jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Parse SOF marker to get dimensions without decoding."""
    i = 2
    n = len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seglen = (data[i + 2] << 8) | data[i + 3]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = (data[i + 5] << 8) | data[i + 6]
            w = (data[i + 7] << 8) | data[i + 8]
            return (w, h)
        i += 2 + seglen
    return (0, 0)


def reencode_jpeg(data: bytes, quality: int = 70, max_width: int | None = None) -> bytes:
    img = Image.open(io.BytesIO(data)).convert("RGB")
    if max_width and img.width > max_width:
        img = img.resize((max_width, int(img.height * max_width / img.width)), Image.BILINEAR)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality)
    return out.getvalue()


def make_test_jpeg(width: int, height: int, seq: int = 0, blob: tuple[int, int] | None = None) -> bytes:
    """Synthetic frame used by the simulator and tests: grey background, optional white blob."""
    from PIL import ImageDraw

    img = Image.new("RGB", (width, height), (80, 80, 80))
    d = ImageDraw.Draw(img)
    d.text((10, 10), f"frame {seq}", fill=(200, 200, 200))
    if blob:
        x, y = blob
        d.rectangle([x, y, x + width // 6, y + height // 6], fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=75)
    return out.getvalue()
