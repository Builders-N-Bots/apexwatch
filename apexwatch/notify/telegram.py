from __future__ import annotations

import logging

import requests

from .base import Destination, DestinationError, Notification

log = logging.getLogger(__name__)


class TelegramDestination(Destination):
    """Telegram bot.  cfg: bot_token, chat_ids (list or single), parse_mode (optional).
    Sends the clip with sendVideo (<=50 MB per Bot API) and falls back to photo+text."""

    type = "telegram"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.token = cfg.get("bot_token")
        ids = cfg.get("chat_ids") or cfg.get("chat_id")
        self.chat_ids = [str(i) for i in (ids if isinstance(ids, list) else [ids])] if ids else []
        if not self.token or not self.chat_ids:
            raise ValueError("telegram destination needs bot_token and chat_ids")
        self.api = f"https://api.telegram.org/bot{self.token}"
        self.timeout = float(cfg.get("timeout", 120))

    def _call(self, method: str, data: dict, files: dict | None = None) -> dict:
        r = requests.post(f"{self.api}/{method}", data=data, files=files, timeout=self.timeout)
        try:
            j = r.json()
        except ValueError:
            raise DestinationError(f"telegram {method}: HTTP {r.status_code} {r.text[:200]}")
        if not j.get("ok"):
            raise DestinationError(f"telegram {method}: {j.get('description')}")
        return j

    def send(self, n: Notification) -> str:
        caption = f"{n.title}\n{n.message}"[:1000]
        results = []
        for chat in self.chat_ids:
            sent = False
            if n.video_ok() and not self.only_snapshot:
                with open(n.video, "rb") as f:  # type: ignore[arg-type]
                    self._call("sendVideo", {"chat_id": chat, "caption": caption, "supports_streaming": "true"},
                               {"video": (n.video.name, f, "video/mp4")})  # type: ignore[union-attr]
                sent = True
            if n.snapshot_ok() and (not sent or self.cfg.get("always_send_snapshot")):
                with open(n.snapshot, "rb") as f:  # type: ignore[arg-type]
                    self._call("sendPhoto", {"chat_id": chat, "caption": caption},
                               {"photo": (n.snapshot.name, f, "image/jpeg")})  # type: ignore[union-attr]
                sent = True
            if not sent:
                self._call("sendMessage", {"chat_id": chat, "text": caption})
            results.append(chat)
        return f"sent to {len(results)} chat(s)"
