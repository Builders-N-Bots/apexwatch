from __future__ import annotations

import json
import logging
import subprocess
import sys

import requests

from .base import Destination, DestinationError, Notification

log = logging.getLogger(__name__)


class WebhookDestination(Destination):
    """Generic HTTP webhook (Home Assistant, n8n, Discord, Slack, Gotify, Pushover proxies ...).
    cfg: url, method (POST), headers {}, json (true) | form, include_file: video|snapshot|none."""

    type = "webhook"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        if not cfg.get("url"):
            raise ValueError("webhook destination needs url")
        self.url = cfg["url"]
        self.method = cfg.get("method", "POST").upper()
        self.headers = dict(cfg.get("headers") or {})
        self.include_file = cfg.get("include_file", "none")
        self.timeout = float(cfg.get("timeout", 60))

    def send(self, n: Notification) -> str:
        payload = n.to_json()
        f = None
        if self.include_file == "video" and n.video_ok():
            f = n.video
        elif self.include_file in ("video", "snapshot") and n.snapshot_ok():
            f = n.snapshot
        if f:
            with open(f, "rb") as fh:
                r = requests.request(self.method, self.url, data={"payload": json.dumps(payload)},
                                     files={"file": (f.name, fh)}, headers=self.headers, timeout=self.timeout)
        else:
            r = requests.request(self.method, self.url, json=payload, headers=self.headers, timeout=self.timeout)
        if r.status_code >= 300:
            raise DestinationError(f"webhook HTTP {r.status_code}: {r.text[:200]}")
        return f"HTTP {r.status_code}"


class CommandDestination(Destination):
    """Run any program/script with the clip path (rclone, scp, rsync, a custom uploader ...).
    cfg: command (list or string; {video} {snapshot} {event_id} {title} {message} are substituted)."""

    type = "command"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        if not cfg.get("command"):
            raise ValueError("command destination needs command")
        self.command = cfg["command"]
        self.timeout = float(cfg.get("timeout", 600))

    def send(self, n: Notification) -> str:
        subs = {"video": str(n.video or ""), "snapshot": str(n.snapshot or ""), "event_id": n.event_id,
                "title": n.title, "message": n.message}
        if isinstance(self.command, list):
            cmd = [str(c).format(**subs) for c in self.command]
            shell = False
        else:
            cmd = str(self.command).format(**{k: _q(v) for k, v in subs.items()})
            shell = True
        r = subprocess.run(cmd, shell=shell, capture_output=True, text=True, timeout=self.timeout)
        if r.returncode != 0:
            raise DestinationError(f"command exited {r.returncode}: {r.stderr[-300:]}")
        return (r.stdout.strip() or "ok")[-200:]


def _q(s: str) -> str:
    if sys.platform == "win32":
        return '"' + s.replace('"', '""') + '"'
    return "'" + s.replace("'", "'\\''") + "'"


class RcloneDestination(CommandDestination):
    """Upload with rclone to ANY cloud (Google Drive, OneDrive, Dropbox, S3, SFTP, ...).
    cfg: remote (e.g. 'gdrive:apexcam'), rclone (binary, default 'rclone'), subfolder_by_date."""

    type = "rclone"

    def __init__(self, cfg: dict):
        if not cfg.get("remote"):
            raise ValueError("rclone destination needs remote (e.g. gdrive:apexcam)")
        self.remote = cfg["remote"].rstrip("/")
        self.rclone = cfg.get("rclone", "rclone")
        self.by_date = bool(cfg.get("subfolder_by_date", True))
        super().__init__({**cfg, "command": ["true"]})

    def send(self, n: Notification) -> str:
        import time
        dest = self.remote
        if self.by_date:
            dest += "/" + time.strftime("%Y-%m-%d", time.localtime(n.timestamp))
        out = []
        for f in (n.video if (n.attach_video and not self.only_snapshot) else None, n.snapshot if n.attach_snapshot else None):
            if f and f.exists():
                r = subprocess.run([self.rclone, "copy", str(f), dest], capture_output=True, text=True, timeout=self.timeout)
                if r.returncode != 0:
                    raise DestinationError(f"rclone exited {r.returncode}: {r.stderr[-300:]}")
                out.append(f"{dest}/{f.name}")
        return ", ".join(out) or "nothing to upload"
