"""Minimal AVI (MJPEG) writer - zero-dependency fallback when ffmpeg is unavailable.
Produces a standard RIFF AVI with an idx1 index playable by VLC/Windows Media Player."""
from __future__ import annotations

import struct
from pathlib import Path


class AviMjpegWriter:
    def __init__(self, path: str | Path, width: int, height: int, fps: float):
        self.path = Path(path)
        self.width, self.height = width, height
        self.fps = max(1.0, float(fps))
        self._f = open(self.path, "wb")
        self._frames: list[tuple[int, int]] = []  # (offset in movi, size)
        self._write_header_placeholder()
        self._movi_start = self._f.tell()
        self._f.write(b"LIST" + struct.pack("<I", 0) + b"movi")

    def _write_header_placeholder(self) -> None:
        self._f.write(b"\x00" * 224)

    def write(self, jpeg: bytes) -> None:
        off = self._f.tell() - self._movi_start - 8
        size = len(jpeg)
        self._f.write(b"00dc" + struct.pack("<I", size) + jpeg)
        if size % 2:
            self._f.write(b"\x00")
        self._frames.append((off, size))

    def close(self) -> None:
        movi_end = self._f.tell()
        # idx1
        self._f.write(b"idx1" + struct.pack("<I", 16 * len(self._frames)))
        for off, size in self._frames:
            self._f.write(b"00dc" + struct.pack("<III", 0x10, off + 4, size))
        riff_end = self._f.tell()
        # patch movi list size
        self._f.seek(self._movi_start + 4)
        self._f.write(struct.pack("<I", movi_end - self._movi_start - 8))
        # header
        n = len(self._frames)
        us_per_frame = int(1_000_000 / self.fps)
        max_bytes = max((s for _, s in self._frames), default=0)
        avih = struct.pack("<IIIIIIIIIIIIII", us_per_frame, max_bytes * int(self.fps), 0, 0x10, n, 0, 1,
                           max_bytes, self.width, self.height, 0, 0, 0, 0)
        strh = struct.pack("<4s4sIHHIIIIIIIIhhhh", b"vids", b"MJPG", 0, 0, 0, 0, 1, int(self.fps), 0, n,
                           max_bytes, 0xFFFFFFFF, 0, 0, 0, self.width, self.height)
        strf = struct.pack("<IiiHHIIiiII", 40, self.width, self.height, 1, 24, 0x47504A4D,
                           self.width * self.height * 3, 0, 0, 0, 0)
        strl = b"LIST" + struct.pack("<I", 4 + 8 + len(strh) + 8 + len(strf)) + b"strl" \
            + b"strh" + struct.pack("<I", len(strh)) + strh + b"strf" + struct.pack("<I", len(strf)) + strf
        hdrl_body = b"avih" + struct.pack("<I", len(avih)) + avih + strl
        hdrl = b"LIST" + struct.pack("<I", 4 + len(hdrl_body)) + b"hdrl" + hdrl_body
        header = b"RIFF" + struct.pack("<I", riff_end - 8) + b"AVI " + hdrl
        pad = 224 - len(header)
        assert pad >= 8, "header larger than placeholder"
        header += b"JUNK" + struct.pack("<I", pad - 8) + b"\x00" * (pad - 8)
        self._f.seek(0)
        self._f.write(header)
        self._f.close()
