from __future__ import annotations

import logging
import shutil
from pathlib import Path

from .base import Destination, Notification

log = logging.getLogger(__name__)


class LocalFolderDestination(Destination):
    """Copy (or move/hardlink) the clip and snapshot to a folder of your choosing: a second disk,
    a NAS mount (SMB/NFS), a synced folder (Syncthing/Dropbox/OneDrive) ... cfg: path, mode: copy|move|link,
    subfolder_by_date: bool."""

    type = "local"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        if not cfg.get("path"):
            raise ValueError("local destination needs path")
        self.path = Path(cfg["path"]).expanduser()
        self.mode = cfg.get("mode", "copy")
        self.by_date = bool(cfg.get("subfolder_by_date", True))

    def send(self, n: Notification) -> str:
        import time
        dest = self.path
        if self.by_date:
            dest = dest / time.strftime("%Y-%m-%d", time.localtime(n.timestamp))
        dest.mkdir(parents=True, exist_ok=True)
        done = []
        for src in (n.video if (n.attach_video and not self.only_snapshot) else None,
                    n.snapshot if n.attach_snapshot else None):
            if not src or not Path(src).exists():
                continue
            target = dest / Path(src).name
            if self.mode == "move":
                shutil.move(str(src), str(target))
            elif self.mode == "link":
                try:
                    if target.exists():
                        target.unlink()
                    target.hardlink_to(src)
                except OSError:
                    shutil.copy2(src, target)
            else:
                shutil.copy2(src, target)
            done.append(str(target))
        if not done:
            # still leave a trace that an event happened
            (dest / f"{n.event_id}.txt").write_text(f"{n.title}\n{n.message}\n", encoding="utf-8")
            done.append(str(dest / f"{n.event_id}.txt"))
        return ", ".join(done)
