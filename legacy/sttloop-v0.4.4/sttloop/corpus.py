from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from .audio import ensure_clip, sha256_file
from .config import Settings
from .db import db


def _content_path(root: Path, digest: str) -> Path:
    return root / digest[:2] / f"{digest}.wav"


def _install_content(src: Path, root: Path) -> tuple[Path, str]:
    digest = sha256_file(src)
    dest = _content_path(root, digest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        tmp = dest.with_suffix(f".{os.getpid()}.tmp.wav")
        shutil.copy2(src, tmp)
        try:
            tmp.replace(dest)
        except FileExistsError:
            tmp.unlink(missing_ok=True)
    return dest, digest


def archive_segment(settings: Settings, segment_id: int, allow_source: bool = True) -> Path:
    """Ensure a segment owns a durable 16 kHz mono WAV independent from source files.

    Migration order is intentionally conservative: existing durable clip -> legacy cache
    -> recreate from current source. The DB is updated only after the durable file exists.
    """
    settings.corpus_clips.mkdir(parents=True, exist_ok=True)
    with db(settings.db_path) as con:
        row = con.execute(
            """SELECT s.id,s.start,s.duration,s.clip_path,s.clip_sha256,f.path
               FROM segments s JOIN audio_files f ON f.id=s.file_id WHERE s.id=?""",
            (segment_id,),
        ).fetchone()
    if not row:
        raise RuntimeError(f"Segment introuvable: {segment_id}")

    if row["clip_path"]:
        current = Path(row["clip_path"])
        if current.exists() and current.stat().st_size > 44:
            return current

    legacy = settings.clip_cache / f"{segment_id}.wav"
    if legacy.exists() and legacy.stat().st_size > 44:
        dest, digest = _install_content(legacy, settings.corpus_clips)
    else:
        source = Path(row["path"])
        if not allow_source:
            raise FileNotFoundError(f"Aucun clip existant/cache pour le segment {segment_id}; reconstruction source interdite")
        if not source.exists():
            raise FileNotFoundError(
                f"Source absente et aucun clip archivé pour le segment {segment_id}: {source}"
            )
        # Render in the corpus filesystem, hash, then atomically store by content.
        settings.corpus_tmp.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f"seg-{segment_id}-", suffix=".wav", dir=settings.corpus_tmp)
        os.close(fd)
        tmp = Path(tmp_name)
        tmp.unlink(missing_ok=True)  # ffmpeg expects to create the target via ensure_clip.
        try:
            ensure_clip(source, row["start"], row["duration"], tmp)
            dest, digest = _install_content(tmp, settings.corpus_clips)
        finally:
            tmp.unlink(missing_ok=True)

    with db(settings.db_path) as con:
        con.execute(
            """UPDATE segments SET clip_path=?,clip_sha256=?,archived_at=COALESCE(archived_at,CURRENT_TIMESTAMP)
               WHERE id=?""",
            (str(dest), digest, segment_id),
        )
    return dest


def archive_pending(settings: Settings, only_available_sources: bool = True, allow_source: bool = True) -> tuple[int, int]:
    """Promote/make durable all locally selected segments, including 0.1.0 migrations.

    Also repairs DB entries whose durable file was accidentally removed.
    """
    with db(settings.db_path) as con:
        rows = con.execute(
            """SELECT s.id,s.clip_path,f.path FROM segments s JOIN audio_files f ON f.id=s.file_id ORDER BY s.id"""
        ).fetchall()
    ok = failed = 0
    for row in rows:
        if row["clip_path"]:
            p = Path(row["clip_path"])
            if p.exists() and p.stat().st_size > 44:
                continue
        legacy_exists = (settings.clip_cache / f"{row['id']}.wav").exists()
        source_exists = Path(row["path"]).exists()
        if only_available_sources and not legacy_exists and (not allow_source or not source_exists):
            continue
        try:
            archive_segment(settings, row["id"], allow_source=allow_source)
            ok += 1
        except Exception:
            failed += 1
    return ok, failed


def archive_stats(settings: Settings) -> dict[str, int]:
    with db(settings.db_path) as con:
        rows = con.execute("SELECT id,clip_path FROM segments ORDER BY id").fetchall()
    archived = 0
    for row in rows:
        if row["clip_path"]:
            p = Path(row["clip_path"])
            if p.exists() and p.stat().st_size > 44:
                archived += 1
    return {"segments_total": len(rows), "archived": archived, "not_archived": len(rows) - archived}


def archive_file_pending(settings: Settings, file_id: int, allow_source: bool = True) -> tuple[int, int]:
    with db(settings.db_path) as con:
        rows = con.execute(
            "SELECT id,clip_path FROM segments WHERE file_id=? ORDER BY id",
            (file_id,),
        ).fetchall()
    ids = []
    for row in rows:
        if row["clip_path"]:
            p = Path(row["clip_path"])
            if p.exists() and p.stat().st_size > 44:
                continue
        ids.append(row["id"])
    ok = failed = 0
    for sid in ids:
        try:
            archive_segment(settings, sid, allow_source=allow_source)
            ok += 1
        except Exception:
            failed += 1
    return ok, failed

