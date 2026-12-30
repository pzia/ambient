from __future__ import annotations

import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import AppConfig
from .storage import get_session

_TOKEN_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _safe_component(value: str) -> str:
    text = re.sub(r"[\\/\x00-\x1f]+", "-", str(value)).strip().strip(".")
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text, flags=re.UNICODE)
    text = re.sub(r"-+", "-", text).strip("-._")
    return text or "document"


def _session_datetime(session: dict[str, Any]) -> datetime:
    raw = str(session.get("started_at") or "").strip()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now().astimezone()


def _render_pattern(pattern: str, values: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        key = match.group(1)
        return values.get(key, match.group(0))
    return _TOKEN_RE.sub(repl, pattern)


def _target_path(cfg: AppConfig, session: dict[str, Any], document_type: str) -> Path:
    export = cfg.documents.export
    root = Path(str(export.root or "")).expanduser().resolve()
    dt = _session_datetime(session)
    sid = int(session["id"])
    values = {
        "YYYY": f"{dt.year:04d}",
        "MM": f"{dt.month:02d}",
        "DD": f"{dt.day:02d}",
        "date": dt.date().isoformat(),
        "session_id": str(sid),
        "session_slug": f"session-{sid}",
        "title_slug": _safe_component(str(session.get("title") or f"session-{sid}")),
        "document_type": _safe_component(document_type),
    }
    tree_raw = _render_pattern(str(export.tree_pattern or ""), values).strip("/\\")
    filename_raw = _render_pattern(str(export.filename_pattern or "{date}-{session_slug}-{document_type}.md"), values)
    filename = _safe_component(Path(filename_raw).stem) + ".md"
    tree_parts = [_safe_component(part) for part in re.split(r"[/\\]+", tree_raw) if part and part not in {".", ".."}]
    target = root.joinpath(*tree_parts, filename).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("document_export_path_escape") from exc
    return target


def externalize_markdown(cfg: AppConfig, session_id: int, *, document_type: str, markdown: str) -> dict[str, Any]:
    """Écrit une copie documentaire atomique hors SQLite.

    Le chemin est stable pour une session/type avec le pattern par défaut. Une
    nouvelle version remplace atomiquement la précédente. Aucune suppression de
    session n'appelle cette fonction en sens inverse : la copie reste donc pérenne.
    """
    export = cfg.documents.export
    allowed = {str(x).strip() for x in (export.types or []) if str(x).strip()}
    if not bool(export.enabled) or not str(export.root or "").strip() or document_type not in allowed:
        return {"enabled": False, "written": False, "path": None}
    session = get_session(cfg.storage.database_path, int(session_id))
    if not session:
        raise KeyError("session")
    target = _target_path(cfg, session, document_type)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = markdown if markdown.endswith("\n") else markdown + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return {"enabled": True, "written": True, "path": str(target)}
