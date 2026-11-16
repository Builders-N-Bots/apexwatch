from __future__ import annotations

import logging
import smtplib
import ssl
import time
from email.message import EmailMessage
from pathlib import Path

from .base import Destination, Notification

log = logging.getLogger(__name__)


class EmailDestination(Destination):
    """SMTP e-mail.  cfg: host, port (587 STARTTLS / 465 SSL / 25 plain), username, password,
    from, to (list), security: starttls|ssl|none, attach_video (default: true, within max_attachment_mb)."""

    type = "email"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        for k in ("host", "from", "to"):
            if not cfg.get(k):
                raise ValueError(f"email destination needs {k}")
        self.host = cfg["host"]
        self.port = int(cfg.get("port", 587))
        self.security = cfg.get("security", "starttls" if self.port == 587 else "ssl" if self.port == 465 else "none")
        self.username, self.password = cfg.get("username"), cfg.get("password")
        self.sender = cfg["from"]
        to = cfg["to"]
        self.to = to if isinstance(to, list) else [to]
        self.attach_video = bool(cfg.get("attach_video", True))
        self.timeout = float(cfg.get("timeout", 120))

    def send(self, n: Notification) -> str:
        msg = EmailMessage()
        msg["Subject"] = n.title
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.to)
        body = f"{n.message}\n\nEvent: {n.event_id}\nTime: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(n.timestamp))}\n"
        if n.video:
            body += f"Clip: {n.video}\n"
        msg.set_content(body)
        if n.snapshot_ok():
            msg.add_attachment(Path(n.snapshot).read_bytes(), maintype="image", subtype="jpeg",
                               filename=Path(n.snapshot).name)
        if self.attach_video and not self.only_snapshot and n.video_ok():
            p = Path(n.video)
            sub = {"mp4": "mp4", "mkv": "x-matroska", "avi": "x-msvideo"}.get(p.suffix.lstrip("."), "octet-stream")
            msg.add_attachment(p.read_bytes(), maintype="video", subtype=sub, filename=p.name)
        if self.security == "ssl":
            server = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        with server:
            server.ehlo()
            if self.security == "starttls":
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
            if self.username:
                server.login(self.username, self.password or "")
            server.send_message(msg)
        return f"mailed {', '.join(self.to)}"
