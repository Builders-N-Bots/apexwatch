"""Fan-out notification dispatcher.

Every configured destination gets every event; there is no limit on how many
destinations you configure or how many of the same type (two Telegram chats,
three folders, ...).  Deliveries run in parallel, failures are retried with
backoff, and still-failing deliveries are persisted to a JSONL queue so they
are retried on the next start (e.g. after an internet outage).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .base import Destination, DestinationError, Notification
from .email import EmailDestination
from .gdrive import GoogleDriveDestination
from .local import LocalFolderDestination
from .ntfy import NtfyDestination
from .telegram import TelegramDestination
from .webhook import CommandDestination, RcloneDestination, WebhookDestination

log = logging.getLogger(__name__)

REGISTRY: dict[str, type[Destination]] = {
    "telegram": TelegramDestination,
    "ntfy": NtfyDestination,
    "local": LocalFolderDestination,
    "folder": LocalFolderDestination,
    "email": EmailDestination,
    "smtp": EmailDestination,
    "gdrive": GoogleDriveDestination,
    "google_drive": GoogleDriveDestination,
    "webhook": WebhookDestination,
    "command": CommandDestination,
    "rclone": RcloneDestination,
}

__all__ = ["Destination", "DestinationError", "Notification", "Dispatcher", "REGISTRY", "build_destinations"]


def build_destinations(cfgs: list[dict]) -> list[Destination]:
    out: list[Destination] = []
    for i, c in enumerate(cfgs or []):
        t = str(c.get("type", "")).lower()
        cls = REGISTRY.get(t)
        if not cls:
            raise ValueError(f"destination #{i}: unknown type '{t}' (known: {', '.join(sorted(REGISTRY))})")
        if not c.get("enabled", True):
            log.info("destination %s (%s) disabled", c.get("name") or t, t)
            continue
        try:
            d = cls(c)
        except ValueError as e:
            raise ValueError(f"destination #{i} ({t}): {e}") from e
        out.append(d)
    return out


class Dispatcher:
    def __init__(self, destinations: list[Destination], retry_attempts: int = 5, retry_backoff: float = 10.0,
                 queue_file: Path | None = None, workers: int = 8):
        self.destinations = destinations
        self.retry_attempts = max(1, int(retry_attempts))
        self.retry_backoff = float(retry_backoff)
        self.queue_file = Path(queue_file) if queue_file else None
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="notify")
        self.history: list[dict] = []
        self._lock = threading.Lock()
        self.stats = {"sent": 0, "failed": 0, "queued": 0}

    # -- public -------------------------------------------------------------
    def dispatch(self, n: Notification, only: list[str] | None = None) -> None:
        """Send to every destination (or those named in ``only``) asynchronously."""
        for d in self.destinations:
            if only and d.name not in only and d.type not in only:
                continue
            self.pool.submit(self._deliver, d, n)

    def dispatch_sync(self, n: Notification, only: list[str] | None = None) -> list[tuple[str, bool, str]]:
        futs = []
        for d in self.destinations:
            if only and d.name not in only and d.type not in only:
                continue
            futs.append((d, self.pool.submit(self._deliver, d, n)))
        return [(d.name, *f.result()) for d, f in futs]

    def retry_queue(self) -> int:
        """Re-send deliveries persisted from a previous run.  Returns number re-queued."""
        if not self.queue_file or not self.queue_file.exists():
            return 0
        lines = [ln for ln in self.queue_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.queue_file.unlink(missing_ok=True)
        count = 0
        for ln in lines:
            try:
                item = json.loads(ln)
                n = Notification.from_json(item["notification"])
                dest = next((d for d in self.destinations if d.name == item["destination"]), None)
                if dest:
                    self.pool.submit(self._deliver, dest, n)
                    count += 1
            except Exception as e:  # noqa: BLE001
                log.warning("bad queue line skipped: %s", e)
        if count:
            log.info("re-queued %d pending notification(s)", count)
        return count

    def shutdown(self, wait: bool = True) -> None:
        self.pool.shutdown(wait=wait)

    # -- internal -----------------------------------------------------------
    def _deliver(self, d: Destination, n: Notification) -> tuple[bool, str]:
        delay = self.retry_backoff
        last = ""
        for attempt in range(1, self.retry_attempts + 1):
            try:
                result = d.send(n)
                self._record(d, n, True, result)
                log.info("notify %s ok: %s", d.name, result)
                return True, result
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {e}"
                log.warning("notify %s attempt %d/%d failed: %s", d.name, attempt, self.retry_attempts, last)
                if attempt < self.retry_attempts:
                    time.sleep(delay)
                    delay = min(delay * 2, 300)
        self._record(d, n, False, last)
        self._persist(d, n)
        return False, last

    def _record(self, d: Destination, n: Notification, ok: bool, msg: str) -> None:
        with self._lock:
            self.stats["sent" if ok else "failed"] += 1
            self.history.append({"ts": time.time(), "destination": d.name, "event_id": n.event_id, "ok": ok,
                                 "result": msg[:300]})
            del self.history[:-200]

    def _persist(self, d: Destination, n: Notification) -> None:
        if not self.queue_file:
            return
        try:
            self.queue_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.queue_file, "a", encoding="utf-8") as f:
                f.write(json.dumps({"destination": d.name, "notification": n.to_json()}) + "\n")
            with self._lock:
                self.stats["queued"] += 1
        except OSError as e:
            log.error("cannot persist failed notification: %s", e)
