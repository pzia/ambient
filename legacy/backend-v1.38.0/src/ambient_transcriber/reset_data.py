from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import AppConfig
from .storage import ensure_database_ready

SERVICES = ("ambient-transcriber-api.service", "ambient-transcriber.service")

def _active(service: str) -> bool:
    try:
        return subprocess.run(["systemctl","--user","is-active","--quiet",service]).returncode == 0
    except FileNotFoundError:
        return False

def reset_data(cfg: AppConfig) -> dict[str, Any]:
    active = {svc: _active(svc) for svc in SERVICES}
    for svc in SERVICES:
        if active[svc]:
            subprocess.run(["systemctl","--user","stop",svc], check=True)
    deleted: list[str] = []
    try:
        db = cfg.storage.database_path.expanduser()
        for path in (db, Path(str(db)+"-wal"), Path(str(db)+"-shm")):
            if path.exists():
                path.unlink(); deleted.append(str(path))
        for dirname in ("speaker-samples", "attachments", "retained-audio"):
            folder = db.parent / dirname
            if folder.exists():
                shutil.rmtree(folder); deleted.append(str(folder))
        temp = cfg.audio.temp_root.expanduser()
        if temp.exists():
            # Preserve the runtime directory itself; remove only Ambient contents.
            for child in list(temp.iterdir()):
                try:
                    if child.is_dir() and not child.is_symlink(): shutil.rmtree(child)
                    else: child.unlink(missing_ok=True)
                    deleted.append(str(child))
                except FileNotFoundError:
                    pass
        ensure_database_ready(db)
    finally:
        # Daemon first, then API.
        for svc in reversed(SERVICES):
            if active[svc]:
                subprocess.run(["systemctl","--user","start",svc], check=True)
    return {"ok": True, "deleted": deleted, "database": str(cfg.storage.database_path),
            "config_preserved": True, "ui_preserved": True,
            "restarted_services": [svc for svc,v in active.items() if v]}
