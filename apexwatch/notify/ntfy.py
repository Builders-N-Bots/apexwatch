from __future__ import annotations

import logging

import requests

from .base import Destination, DestinationError, Notification

log = logging.getLogger(__name__)


class NtfyDestination(Destination):
    """ntfy.sh (or self-hosted).  cfg: url (server, default https://ntfy.sh), topic, token or
    username/password, priority (1-5), tags, attach: video|snapshot|none, click (URL template)."""

    type = "ntfy"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.server = (cfg.get("url") or "https://ntfy.sh").rstrip("/")
        self.topic = cfg.get("topic")
        if not self.topic:
            raise ValueError("ntfy destination needs topic")
        self.headers = {}
        if cfg.get("token"):
            self.headers["Authorization"] = f"Bearer {cfg['token']}"
        self.auth = (cfg["username"], cfg.get("password", "")) if cfg.get("username") else None
        self.priority = str(cfg.get("priority", 4))
        self.tags = cfg.get("tags", "rotating_light,video_camera")
        self.attach = cfg.get("attach", "video")
        self.click = cfg.get("click")
        self.timeout = float(cfg.get("timeout", 120))

    def _post(self, headers: dict, body) -> str:
        h = {**self.headers, **headers}
        r = requests.post(f"{self.server}/{self.topic}", data=body, headers=h, auth=self.auth, timeout=self.timeout)
        if r.status_code >= 300:
            raise DestinationError(f"ntfy HTTP {r.status_code}: {r.text[:200]}")
        return r.text[:120]

    def send(self, n: Notification) -> str:
        base = {"Title": n.title.encode("latin-1", "replace").decode("latin-1"), "Priority": self.priority,
                "Tags": self.tags}
        if self.click:
            base["Click"] = self.click.format(**n.meta, event_id=n.event_id)
        msg = n.message.encode("latin-1", "replace").decode("latin-1")
        attach = None
        if self.attach == "video" and n.video_ok() and not self.only_snapshot:
            attach = n.video
        elif self.attach in ("video", "snapshot") and n.snapshot_ok():
            attach = n.snapshot
        if attach:
            with open(attach, "rb") as f:
                try:
                    return self._post({**base, "Filename": attach.name, "Message": msg}, f)
                except DestinationError as e:
                    # typical: attachment too large for the server -> fall back to text
                    if "413" not in str(e) and "too large" not in str(e).lower():
                        raise
                    log.warning("ntfy rejected attachment (%s); sending text only", e)
        return self._post(base, msg.encode("utf-8"))
