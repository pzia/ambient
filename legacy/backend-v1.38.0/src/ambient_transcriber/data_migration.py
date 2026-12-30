from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

from .config import AppConfig, default_config_path
from .storage import initialize_database
from .util import sha256_file

SERVICES = ("ambient-transcriber.service", "ambient-transcriber-api.service")


def _tree_inventory(root: Path, *, skip_db: Path | None = None) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    if not root.exists():
        return out
    skip_names = set()
    if skip_db:
        skip_names = {skip_db.name, skip_db.name + "-wal", skip_db.name + "-shm"}
    for path in root.rglob("*"):
        if not path.is_file() or path.name in skip_names:
            continue
        rel = str(path.relative_to(root))
        out[rel] = (path.stat().st_size, sha256_file(path))
    return out


def storage_status(cfg: AppConfig) -> dict[str, Any]:
    root = cfg.storage.data_root.expanduser().resolve()
    hot = cfg.storage.hot_root.expanduser().resolve()
    archive = cfg.storage.archive_root.expanduser().resolve()
    retained = cfg.storage.retained_audio_path.expanduser().resolve()
    staging = cfg.storage.retained_audio_staging_path.expanduser().resolve()
    db = cfg.storage.database_path.expanduser().resolve()
    files = _tree_inventory(root, skip_db=db)
    retained_external = retained != root and root not in retained.parents
    retained_files = _tree_inventory(retained) if retained_external else {
        rel: meta for rel, meta in files.items() if rel == "retained-audio" or rel.startswith("retained-audio/")
    }
    return {
        "data_root": str(root),
        "hot_root": str(hot),
        "archive_root": str(archive),
        "database_path": str(db),
        "event_log_path": str(cfg.storage.event_log_path.expanduser()),
        "retained_audio_path": str(retained),
        "retained_audio_staging_path": str(staging),
        "archive_on_close": bool(cfg.storage.archive_on_close),
        "retained_audio_external": retained_external,
        "retained_audio_files": len(retained_files),
        "retained_audio_bytes": sum(x[0] for x in retained_files.values()),
        "exists": root.exists(),
        "files": len(files),
        "bytes": sum(x[0] for x in files.values()) + (db.stat().st_size if db.exists() else 0),
    }


def _systemctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, check=False)


def _rewrite_storage_config(path: Path, target: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    backup = path.with_name(path.name + ".before-storage-migrate-" + time.strftime("%Y%m%d-%H%M%S"))
    if path.exists():
        shutil.copy2(path, backup)
    values = {
        "data_root": target,
        "database_path": target / "transcriber.sqlite3",
        "event_log_path": target / "pipewire-events.jsonl",
        "retained_audio_path": target / "retained-audio",
    }
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "[storage]"), None)
    if start is None:
        if lines and lines[-1].strip(): lines.append("")
        lines.append("[storage]"); start = len(lines)-1; end = len(lines)
    else:
        end = next((i for i in range(start+1, len(lines)) if lines[i].strip().startswith("[") and lines[i].strip().endswith("]")), len(lines))
    seen: set[str] = set()
    for i in range(start+1, end):
        stripped = lines[i].strip()
        for key, value in values.items():
            if stripped.startswith(key + " ") or stripped.startswith(key + "="):
                lines[i] = f'{key} = "{str(value)}"'; seen.add(key)
    insert_at = end
    for key, value in values.items():
        if key not in seen:
            lines.insert(insert_at, f'{key} = "{str(value)}"'); insert_at += 1
    temp = path.with_suffix(path.suffix + ".new")
    temp.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    os.replace(temp, path)
    try: path.chmod(0o600)
    except OSError: pass
    return backup


def _backup_database(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(source)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("integrity_check failed after database backup")
        dst.commit()
    finally:
        dst.close(); src.close()


def _rewrite_db_paths(db: Path, source_root: Path, target_root: Path) -> None:
    old = str(source_root.resolve())
    new = str(target_root.resolve())
    con = sqlite3.connect(db)
    try:
        for table, column in (("speaker_audio_samples","audio_path"),("session_attachments","storage_path"),("session_audio_archives","audio_path")):
            try:
                con.execute(f"UPDATE {table} SET {column}=replace({column}, ?, ?) WHERE {column} LIKE ?", (old, new, old + "/%"))
            except sqlite3.OperationalError:
                pass
        con.commit()
    finally:
        con.close()


def migrate_storage(cfg: AppConfig, target: Path, *, dry_run: bool = True, remove_source: bool = False, config_path: Path | None = None) -> dict[str, Any]:
    source = cfg.storage.data_root.expanduser().resolve()
    target = target.expanduser().resolve()
    if source == target:
        raise ValueError("storage_target_is_current")
    if source in target.parents or target in source.parents:
        raise ValueError("storage_roots_must_not_be_nested")
    if target.exists() and any(target.iterdir()):
        raise ValueError("storage_target_not_empty")
    db = cfg.storage.database_path.expanduser().resolve()
    if not db.is_file():
        initialize_database(db)
    before = _tree_inventory(source, skip_db=db)
    retention_source = cfg.storage.retained_audio_path.expanduser().resolve()
    retention_external = retention_source.exists() and source not in retention_source.parents and retention_source != source
    event_source = cfg.storage.event_log_path.expanduser().resolve()
    event_external = event_source.exists() and source not in event_source.parents and event_source.parent != source
    external_retention = _tree_inventory(retention_source) if retention_external else {}
    plan = {
        "source": str(source), "target": str(target), "files": len(before),
        "bytes": sum(x[0] for x in before.values()) + sum(x[0] for x in external_retention.values()) + db.stat().st_size + (event_source.stat().st_size if event_external and event_source.is_file() else 0),
        "retained_audio_external": str(retention_source) if retention_external else None,
        "database": str(db), "remove_source": bool(remove_source), "dry_run": bool(dry_run),
    }
    if dry_run:
        return plan

    active: dict[str, bool] = {}
    if shutil.which("systemctl"):
        for service in SERVICES:
            active[service] = _systemctl("is-active", "--quiet", service).returncode == 0
        for service, was_active in active.items():
            if was_active:
                cp = _systemctl("stop", service)
                if cp.returncode != 0:
                    raise RuntimeError(f"Impossible d'arrêter {service}: {cp.stderr.strip()}")
    try:
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Copie tous les fichiers persistants hors SQLite, puis backup SQLite WAL-safe.
        for rel in before:
            src = source / rel; dst = target / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        if retention_external:
            dst_ret = target / "retained-audio"
            for rel in external_retention:
                src = retention_source / rel; dst = dst_ret / rel
                dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src,dst)
        if event_external and event_source.is_file():
            shutil.copy2(event_source, target / "pipewire-events.jsonl")
        target_db = target / "transcriber.sqlite3"
        _backup_database(db, target_db)
        initialize_database(target_db)
        _rewrite_db_paths(target_db, source, target)
        if retention_external:
            _rewrite_db_paths(target_db, retention_source, target / "retained-audio")
        after = _tree_inventory(target, skip_db=target_db)
        expected = dict(before)
        if retention_external:
            expected.update({str(Path("retained-audio")/rel): meta for rel,meta in external_retention.items()})
        if event_external and event_source.is_file():
            expected["pipewire-events.jsonl"] = (event_source.stat().st_size, sha256_file(event_source))
        if expected != after:
            missing = sorted(set(expected) ^ set(after))[:10]
            mismatched = sorted(k for k in set(expected)&set(after) if expected[k] != after[k])[:10]
            raise RuntimeError(f"Vérification copie échouée: missing={missing} mismatched={mismatched}")
        backup = _rewrite_storage_config(config_path or default_config_path(), target)
        if remove_source:
            shutil.rmtree(source)
            if retention_external and retention_source.exists(): shutil.rmtree(retention_source)
            if event_external and event_source.exists(): event_source.unlink()
        plan.update({"dry_run": False, "config_backup": str(backup), "verified": True, "database_path": str(target_db)})
        return plan
    finally:
        if shutil.which("systemctl"):
            _systemctl("daemon-reload")
            for service, was_active in active.items():
                if was_active:
                    _systemctl("start", service)
