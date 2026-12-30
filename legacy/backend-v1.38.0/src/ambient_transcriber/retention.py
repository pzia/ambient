from __future__ import annotations

import os
import shutil
import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import AppConfig
from .storage import (
    connection,
    create_session_audio_archive,
    delete_audio_archive_record,
    get_session_audio_archive,
    ensure_database_ready,
    list_session_audio_archives,
    retained_audio_usage,
    set_session_keep_audio,
    update_session_audio_archive,
    add_session_event,
)
from .util import now_iso


@dataclass
class _Writer:
    archive_id: int
    session_id: int
    stream_id: int
    path: Path
    wav: wave.Wave_write
    started_at: datetime
    frames_bytes: int = 0
    last_at: datetime | None = None


class SessionAudioRetentionManager:
    """Archive PCM continu par stream, distinct du spool STT.

    Les fichiers commencent à la création/adoption de la session. Lorsqu'une session
    est créée par le premier segment VAD, ce premier segment est rétro-écrit afin de
    ne pas perdre son début avant que le coordinator n'ait un session_id.
    """

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.archive_root = cfg.storage.retained_audio_path.expanduser()
        self.staging_root = cfg.storage.retained_audio_staging_path.expanduser()
        self.use_staging = bool(cfg.storage.archive_on_close and self.staging_root.resolve() != self.archive_root.resolve())
        self.root = self.staging_root if self.use_staging else self.archive_root
        self.lock = threading.RLock()
        self.writers: dict[tuple[int, int], _Writer] = {}
        self._last_quota_check = 0.0
        self._quota_bytes = 0
        self._quota_blocked: set[tuple[int,int]] = set()
        ensure_database_ready(cfg.storage.database_path)
        if self.mode != "none":
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.archive_root.mkdir(parents=True, exist_ok=True, mode=0o700)

    @property
    def mode(self) -> str:
        value = str(self.cfg.audio.session_retention.mode or "none").strip().lower()
        return value if value in {"none", "rolling", "flagged-only", "all"} else "none"

    def _session_keep(self, session_id: int) -> bool:
        with connection(self.cfg.storage.database_path) as con:
            row = con.execute("SELECT keep_audio FROM sessions WHERE id=?", (session_id,)).fetchone()
            return bool(row and int(row[0] or 0))

    def should_record(self, session_id: int) -> bool:
        if self.mode == "none":
            return False
        if self.mode == "flagged-only":
            return self._session_keep(session_id)
        return True

    def _open(self, session_id: int, stream_id: int, *, source_kind: str, source_node: str, started_at: datetime) -> _Writer:
        # Un stream ne doit écrire que dans une session à la fois.
        for key in [k for k in self.writers if k[1] == stream_id and k[0] != session_id]:
            self._close_key(key)
        session_dir = self.root / str(session_id)
        session_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        safe_node = "".join(c if c.isalnum() or c in "-_" else "_" for c in (source_node or "source"))[:80]
        path = session_dir / f"stream-{stream_id}-{safe_node}.wav"
        # Un crash précédent peut laisser un fichier; ne jamais l'écraser silencieusement.
        if path.exists():
            path = session_dir / f"stream-{stream_id}-{safe_node}-{int(time.time())}.wav"
        wav = wave.open(str(path), "wb")
        wav.setnchannels(self.cfg.audio.channels)
        wav.setsampwidth(2)
        wav.setframerate(self.cfg.audio.sample_rate)
        archive_id = create_session_audio_archive(
            self.cfg.storage.database_path,
            session_id=session_id,
            stream_id=stream_id,
            source_kind=source_kind,
            source_node=source_node,
            audio_path=str(path),
            started_at=started_at.isoformat(timespec="milliseconds"),
        )
        item = _Writer(archive_id, session_id, stream_id, path, wav, started_at)
        self.writers[(session_id, stream_id)] = item
        return item

    def _actual_bytes(self) -> int:
        total=0
        seen: set[str] = set()
        for root in (self.root, self.archive_root):
            key = str(root.resolve())
            if key in seen or not root.exists():
                continue
            seen.add(key)
            for path in root.rglob("*.wav"):
                try: total += path.stat().st_size
                except FileNotFoundError: pass
        return total

    def _archive_closed_file(self, item: _Writer) -> Path:
        """Déplace un WAV clos du SSD hot vers le volume d'archive.

        En cas d'échec (clé USB retirée, espace insuffisant), le fichier reste sur
        le SSD et la DB continue de pointer vers lui: priorité à l'absence de perte.
        """
        if not self.use_staging or not item.path.exists():
            return item.path
        target_dir = self.archive_root / str(item.session_id)
        target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = target_dir / item.path.name
        if target.exists():
            target = target_dir / f"{item.path.stem}-a{item.archive_id}{item.path.suffix}"
        try:
            moved = Path(shutil.move(str(item.path), str(target)))
            update_session_audio_archive(self.cfg.storage.database_path, item.archive_id, audio_path=str(moved))
            return moved
        except (OSError, shutil.Error):
            return item.path

    def _quota_allows(self, session_id: int, stream_id: int, incoming: int) -> bool:
        max_bytes=max(0,int(self.cfg.audio.session_retention.max_disk_mb))*1024*1024
        if max_bytes <= 0:
            return True
        now=time.monotonic()
        if now-self._last_quota_check >= 2.0:
            self._quota_bytes=self._actual_bytes(); self._last_quota_check=now
        if self._quota_bytes + incoming <= max_bytes:
            self._quota_bytes += incoming
            self._quota_blocked.discard((session_id,stream_id))
            return True
        # Une purge rolling peut libérer des archives closes non protégées.
        if self.mode == "rolling":
            enforce_retention_policy(self.cfg)
            self._quota_bytes=self._actual_bytes(); self._last_quota_check=now
            if self._quota_bytes + incoming <= max_bytes:
                self._quota_bytes += incoming
                self._quota_blocked.discard((session_id,stream_id))
                return True
        self._close_key((session_id,stream_id))
        key=(session_id,stream_id)
        if key not in self._quota_blocked:
            self._quota_blocked.add(key)
            add_session_event(self.cfg.storage.database_path,session_id=session_id,stream_id=stream_id,event_type="audio_retention_quota_reached",detail={"max_disk_mb":int(self.cfg.audio.session_retention.max_disk_mb),"retained_bytes":self._quota_bytes})
        return False

    def append_frame(self, session_id: int | None, stream_id: int, *, source_kind: str, source_node: str, pcm: bytes, timestamp: datetime) -> None:
        with self.lock:
            if session_id is None or not self.should_record(session_id):
                for key in [k for k in self.writers if k[1] == stream_id]:
                    self._close_key(key)
                return
            key = (session_id, stream_id)
            if not self._quota_allows(session_id,stream_id,len(pcm)):
                return
            item = self.writers.get(key) or self._open(session_id, stream_id, source_kind=source_kind, source_node=source_node, started_at=timestamp)
            item.wav.writeframesraw(pcm)
            item.frames_bytes += len(pcm)
            item.last_at = timestamp

    def backfill_first_segment(self, session_id: int, stream_id: int, *, source_kind: str, source_node: str, pcm: bytes, started_at: datetime, ended_at: datetime) -> bool:
        """Écrit le premier segment seulement si aucun archive writer n'existait déjà."""
        with self.lock:
            if not self.should_record(session_id) or (session_id, stream_id) in self.writers:
                return False
            if not self._quota_allows(session_id,stream_id,len(pcm)):
                return False
            item = self._open(session_id, stream_id, source_kind=source_kind, source_node=source_node, started_at=started_at)
            item.wav.writeframesraw(pcm)
            item.frames_bytes += len(pcm)
            item.last_at = ended_at
            return True

    def _close_key(self, key: tuple[int, int]) -> None:
        item = self.writers.pop(key, None)
        if not item:
            return
        try:
            item.wav.close()
            size = item.path.stat().st_size if item.path.exists() else item.frames_bytes + 44
            duration_ms = round(item.frames_bytes / (self.cfg.audio.sample_rate * self.cfg.audio.channels * 2) * 1000)
            ended = item.last_at or datetime.now().astimezone()
            update_session_audio_archive(
                self.cfg.storage.database_path,
                item.archive_id,
                ended_at=ended.isoformat(timespec="milliseconds"),
                duration_ms=duration_ms,
                size_bytes=size,
                state="retained",
            )
            self._archive_closed_file(item)
        except Exception:
            try:
                update_session_audio_archive(self.cfg.storage.database_path, item.archive_id, state="error")
            except Exception:
                pass

    def close_stream(self, stream_id: int) -> None:
        with self.lock:
            for key in [k for k in self.writers if k[1] == stream_id]:
                self._close_key(key)

    def close_all(self) -> None:
        with self.lock:
            for key in list(self.writers):
                self._close_key(key)

    def gc(self) -> dict[str, Any]:
        self.close_finished_sessions()
        return enforce_retention_policy(self.cfg)

    def close_finished_sessions(self) -> None:
        with self.lock, connection(self.cfg.storage.database_path) as con:
            open_ids = {int(r[0]) for r in con.execute("SELECT id FROM sessions WHERE status='open'")}
            for key in list(self.writers):
                if key[0] not in open_ids:
                    self._close_key(key)


def session_audio_status(cfg: AppConfig, session_id: int) -> dict[str, Any]:
    archives = list_session_audio_archives(cfg.storage.database_path, session_id)
    with connection(cfg.storage.database_path) as con:
        row = con.execute("SELECT keep_audio,status,started_at,ended_at FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise KeyError("session")
    items = []
    for a in archives:
        path = Path(str(a.get("audio_path") or ""))
        item = {k: v for k, v in a.items() if k != "audio_path"}
        kind = str(a.get("source_kind") or "")
        node = str(a.get("source_node") or "")
        if node:
            item["source_key"] = ("input:" if kind == "microphone" else "output:" if kind == "system-monitor" else "source:") + node
        else:
            item["source_key"] = None
        item["available"] = path.is_file()
        items.append(item)
    total_bytes = sum(int(x.get("size_bytes") or 0) for x in archives)
    total_duration_ms = sum(int(x.get("duration_ms") or 0) for x in archives)
    from .storage import active_session_retention_protections
    protections = active_session_retention_protections(cfg.storage.database_path, session_id)
    return {
        "session_id": session_id,
        "mode": cfg.audio.session_retention.mode,
        "keep_audio": bool(row[0]),
        "audio_retained": any(x["available"] for x in items),
        "retention_protected": bool(protections),
        "retention_protection_reasons": sorted({str(x.get("reason") or "") for x in protections if x.get("reason")}),
        "archives": items,
        "total_bytes": total_bytes,
        "total_duration_ms": total_duration_ms,
    }


def set_session_audio_retained(cfg: AppConfig, session_id: int, keep: bool) -> dict[str, Any]:
    set_session_keep_audio(cfg.storage.database_path, session_id, keep)
    result = session_audio_status(cfg, session_id)
    result["keep_audio"] = keep
    return result


def retention_global_status(cfg: AppConfig) -> dict[str, Any]:
    usage = retained_audio_usage(cfg.storage.database_path)
    return {
        "mode": cfg.audio.session_retention.mode,
        "root": str(cfg.storage.retained_audio_path),
        "archive_root": str(cfg.storage.retained_audio_path),
        "staging_root": str(cfg.storage.retained_audio_staging_path),
        "archive_on_close": bool(cfg.storage.archive_on_close),
        "keep_sessions": int(cfg.audio.session_retention.keep_sessions),
        "max_age_days": int(cfg.audio.session_retention.max_age_days),
        "max_disk_mb": int(cfg.audio.session_retention.max_disk_mb),
        **usage,
    }


def enforce_retention_policy(cfg: AppConfig) -> dict[str, Any]:
    mode = str(cfg.audio.session_retention.mode or "none")
    if mode in {"none", "all", "flagged-only"}:
        return {"removed_archives": 0, **retention_global_status(cfg)}
    db = cfg.storage.database_path
    now = datetime.now().astimezone()
    cutoff = now - timedelta(days=max(0, int(cfg.audio.session_retention.max_age_days)))
    keep_sessions = max(0, int(cfg.audio.session_retention.keep_sessions))
    max_bytes = max(0, int(cfg.audio.session_retention.max_disk_mb)) * 1024 * 1024
    from .storage import active_reprocess_archive_ids, active_session_retention_protections
    protected_reprocess = active_reprocess_archive_ids(db)
    protected_sessions = {int(x["session_id"]) for x in active_session_retention_protections(db)}
    with connection(db) as con:
        rows = con.execute("""
            SELECT a.*,s.keep_audio,s.status,s.ended_at AS session_ended_at,s.started_at AS session_started_at
            FROM session_audio_archives a JOIN sessions s ON s.id=a.session_id
            WHERE a.state!='deleted' ORDER BY s.started_at DESC,a.id DESC
        """).fetchall()
    session_order: list[int] = []
    for r in rows:
        sid = int(r["session_id"])
        if sid not in session_order:
            session_order.append(sid)
    recent = set(session_order[:keep_sessions])
    remove: list[dict[str, Any]] = []
    candidates = []
    for r0 in rows:
        r = dict(r0)
        if bool(r.get("keep_audio")) or r.get("status") == "open" or int(r.get("id") or 0) in protected_reprocess or int(r.get("session_id") or 0) in protected_sessions:
            continue
        ended_raw = r.get("session_ended_at") or r.get("ended_at") or r.get("session_started_at")
        old = False
        if ended_raw and int(cfg.audio.session_retention.max_age_days) > 0:
            try:
                old = datetime.fromisoformat(str(ended_raw)).astimezone() < cutoff
            except ValueError:
                old = False
        if int(r["session_id"]) not in recent or old:
            candidates.append(r)
    # D'abord règles âge/nombre.
    remove.extend(candidates)
    removed_ids = {int(x["id"]) for x in remove}
    remaining = [dict(r) for r in rows if int(r["id"]) not in removed_ids]
    remaining_bytes = sum(int(r.get("size_bytes") or 0) for r in remaining)
    if max_bytes and remaining_bytes > max_bytes:
        # Supprime les plus anciens non protégés jusqu'au plafond.
        for r in reversed(remaining):
            if remaining_bytes <= max_bytes:
                break
            if bool(r.get("keep_audio")) or r.get("status") == "open" or int(r.get("id") or 0) in protected_reprocess or int(r.get("session_id") or 0) in protected_sessions:
                continue
            if int(r["id"]) in removed_ids:
                continue
            remove.append(r); removed_ids.add(int(r["id"]))
            remaining_bytes -= int(r.get("size_bytes") or 0)
    removed = 0
    for r in remove:
        # Re-vérifie au dernier moment: l'API peut avoir créé un lease de
        # continuation après la sélection initiale des candidats.
        live_protection = active_session_retention_protections(db, int(r.get("session_id") or 0))
        if live_protection:
            continue
        p = Path(str(r.get("audio_path") or ""))
        try:
            p.unlink(missing_ok=True)
            delete_audio_archive_record(db, int(r["id"]))
            removed += 1
        except OSError:
            continue
    return {"removed_archives": removed, **retention_global_status(cfg)}


def archive_media_path(cfg: AppConfig, archive_id: int) -> Path:
    item = get_session_audio_archive(cfg.storage.database_path, archive_id)
    if not item or item.get("state") == "deleted":
        raise KeyError("archive")
    path = Path(str(item.get("audio_path") or ""))
    if not path.is_file():
        raise FileNotFoundError(path)
    # Path enregistré en DB seulement; ne pas exposer le chemin au contrat API.
    return path
