from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class Notification:
    """What gets fanned out to every destination."""
    title: str
    message: str
    event_id: str
    timestamp: float
    video: Path | None = None
    snapshot: Path | None = None
    attach_video: bool = True
    attach_snapshot: bool = True
    max_attachment_bytes: int = 45 * 1024 * 1024
    meta: dict = field(default_factory=dict)

    def video_ok(self) -> bool:
        return bool(self.attach_video and self.video and self.video.exists()
                    and self.video.stat().st_size <= self.max_attachment_bytes)

    def snapshot_ok(self) -> bool:
        return bool(self.attach_snapshot and self.snapshot and self.snapshot.exists())

    def to_json(self) -> dict:
        return {
            "title": self.title, "message": self.message, "event_id": self.event_id, "timestamp": self.timestamp,
            "video": str(self.video) if self.video else None, "snapshot": str(self.snapshot) if self.snapshot else None,
            "attach_video": self.attach_video, "attach_snapshot": self.attach_snapshot,
            "max_attachment_bytes": self.max_attachment_bytes, "meta": self.meta,
        }

    @classmethod
    def from_json(cls, d: dict) -> "Notification":
        return cls(title=d["title"], message=d["message"], event_id=d["event_id"], timestamp=d["timestamp"],
                   video=Path(d["video"]) if d.get("video") else None,
                   snapshot=Path(d["snapshot"]) if d.get("snapshot") else None,
                   attach_video=d.get("attach_video", True), attach_snapshot=d.get("attach_snapshot", True),
                   max_attachment_bytes=d.get("max_attachment_bytes", 45 * 1024 * 1024), meta=d.get("meta") or {})


class Destination:
    """A place a notification can be sent to.  Subclasses implement ``send``; raise to signal failure
    (the dispatcher retries)."""

    type = "base"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.name = cfg.get("name") or self.type
        self.enabled = bool(cfg.get("enabled", True))
        self.only_snapshot = bool(cfg.get("only_snapshot", False))

    def send(self, n: Notification) -> str:
        """Deliver; return a short human-readable result (e.g. a URL or file path)."""
        raise NotImplementedError

    def test(self) -> str:
        """Send a test message."""
        import time
        return self.send(Notification(title="apexwatch test", message="Test notification from apexwatch",
                                      event_id="test", timestamp=time.time()))


class DestinationError(Exception):
    pass
