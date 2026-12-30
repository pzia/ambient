from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .util import ensure_parent, now_iso

from .persistence.db import _connect, connection, read_connection as _read_connection
from .persistence.batch_progress import (
    initialize as _initialize_batch_progress,
    list_checkpoints as _list_batch_chunk_checkpoints,
    save_checkpoint as _save_batch_chunk_checkpoint,
)
from .persistence.batch_cleanup import (
    claim as _claim_batch_cleanup,
    save_progress as _save_batch_cleanup_progress,
    defer as _defer_batch_cleanup,
    complete as _complete_batch_cleanup,
)
from .persistence.schema import (
    SCHEMA_VERSION, BASE_SCHEMA, NEW_COLUMNS,
    _parse_timestamp_utc, _timestamp_due, _timestamp_future,
    _migrate_database as _schema_migrate_database,
    _migrate_constrained_tables_v19,
)

# Compatibility indirection: tests/tools historically patch storage._migrate_database.
def _migrate_database(path: Path) -> None:
    _schema_migrate_database(path)

@contextmanager
def read_connection(path: Path) -> Iterator[sqlite3.Connection]:
    ensure_database_ready(path)
    with _read_connection(path) as con:
        yield con

_DB_INIT_LOCK = threading.RLock()
_DB_READY_CACHE: dict[str, dict[str, Any]] = {}

def _database_cache_key(path: Path) -> str:
    return str(path.expanduser().resolve())

def ensure_database_ready(path: Path) -> dict[str, Any]:
    """Crée/migre la base au plus une fois par processus, sans scan d'intégrité.

    C'est la primitive utilisée par les chemins runtime et API. Elle est conçue
    pour être quasi gratuite après le démarrage du processus.
    """
    key = _database_cache_key(path)
    cached = _DB_READY_CACHE.get(key)
    if cached is not None and path.is_file():
        return dict(cached)
    with _DB_INIT_LOCK:
        cached = _DB_READY_CACHE.get(key)
        if cached is not None and path.is_file():
            return dict(cached)
        _migrate_database(path)
        result = {"ok": True, "path": str(path), "schema_version": SCHEMA_VERSION}
        _DB_READY_CACHE[key] = dict(result)
        return result

def initialize_database(path: Path, *, force_verify: bool = True) -> dict[str, Any]:
    """Initialise puis vérifie explicitement SQLite.

    V1.19 sépare cette opération de diagnostic, potentiellement coûteuse, de
    ``ensure_database_ready`` utilisé par l'API et le daemon.
    """
    ensure_database_ready(path)
    con = _connect(path)
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        fts_count = con.execute("SELECT count(*) FROM segments_fts").fetchone()[0]
    finally:
        con.close()
    return {"ok": integrity == "ok", "path": str(path), "integrity": integrity, "fts_rows": fts_count, "schema_version": SCHEMA_VERSION}

def referenced_job_audio_paths(path: Path) -> set[str]:
    """Chemins audio encore possédés par un job non terminal."""
    ensure_database_ready(path)
    out: set[str] = set()
    with connection(path) as con:
        rows = con.execute("SELECT payload_json FROM processing_jobs WHERE state IN ('pending','running')").fetchall()
        for row in rows:
            try:
                payload = json.loads(row[0] or "{}")
            except Exception:
                continue
            value = payload.get("audio_path")
            if value:
                out.add(str(value))
    return out

def fail_job_missing_audio(path: Path, job_id: int, audio_path: str) -> None:
    with connection(path) as con:
        con.execute(
            "UPDATE processing_jobs SET state='failed',updated_at=?,last_error=?,next_attempt_at=NULL WHERE id=?",
            (now_iso(), f"audio temporaire absent: {audio_path}"[:2000], job_id),
        )

def create_speaker_audio_sample(path: Path, *, session_id: int, segment_id: int, raw_speaker: str | None,
                                speaker_cluster: str | None, audio_path: str, duration_ms: int,
                                quality: float | None, source_kind: str | None,
                                keep_per_cluster: int = 3) -> tuple[int, list[str]]:
    ensure_database_ready(path)
    removed_paths: list[str] = []
    with connection(path) as con:
        cur = con.execute(
            """INSERT INTO speaker_audio_samples(session_id,segment_id,raw_speaker,speaker_cluster,audio_path,duration_ms,quality,source_kind,created_at,learning_generation)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (session_id, segment_id, raw_speaker, speaker_cluster, audio_path, duration_ms, quality, source_kind, now_iso(), _speaker_learning_generation_con(con)),
        )
        sample_id = int(cur.lastrowid)
        if keep_per_cluster > 0 and speaker_cluster:
            generation = _speaker_learning_generation_con(con)
            extras = con.execute(
                """SELECT id,audio_path FROM speaker_audio_samples WHERE session_id=? AND speaker_cluster=? AND COALESCE(learning_generation,0)=?
                   ORDER BY COALESCE(quality,0) DESC,created_at DESC LIMIT -1 OFFSET ?""",
                (session_id, speaker_cluster, generation, keep_per_cluster),
            ).fetchall()
            for row in extras:
                removed_paths.append(str(row[1]))
                con.execute("DELETE FROM speaker_audio_samples WHERE id=?", (row[0],))
    return sample_id, removed_paths

def session_speaker_audio_samples(path: Path, session_id: int, speaker_cluster: str) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with connection(path) as con:
        rows = con.execute(
            """SELECT id,session_id,segment_id,raw_speaker,speaker_cluster,duration_ms,quality,source_kind,created_at
               FROM speaker_audio_samples WHERE session_id=? AND speaker_cluster=?
               ORDER BY COALESCE(quality,0) DESC,created_at DESC""",
            (session_id, speaker_cluster),
        ).fetchall()
        return [dict(r) for r in rows]

def get_speaker_audio_sample(path: Path, sample_id: int) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute("SELECT * FROM speaker_audio_samples WHERE id=?", (sample_id,)).fetchone()
        return dict(row) if row else None

def create_capture_exclusion_lease(path: Path, *, lease_id: str, session_id: int, sample_id: int | None = None,
                                   pre_margin_ms: int, post_margin_ms: int, expires_at: str,
                                   reason: str = "speaker-preview", audio_archive_id: int | None = None) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        now = now_iso()
        candidates = con.execute(
            """SELECT id,expires_at FROM capture_exclusion_leases
               WHERE state IN ('requested','active','releasing')"""
        ).fetchall()
        now_utc = datetime.now(timezone.utc)
        # Invalid timestamps are treated conservatively as active: an
        # overlapping preview is worse than requiring stale-lease cleanup.
        if any(_parse_timestamp_utc(row["expires_at"]) is None or _timestamp_future(row["expires_at"], now_utc=now_utc) for row in candidates):
            raise RuntimeError("preview_conflict")
        con.execute(
            """INSERT INTO capture_exclusion_leases(id,reason,session_id,sample_id,audio_archive_id,state,pre_margin_ms,post_margin_ms,created_at,expires_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (lease_id, reason, session_id, sample_id, audio_archive_id, 'requested', pre_margin_ms, post_margin_ms, now, expires_at),
        )
    return get_capture_exclusion_lease(path, lease_id) or {}

def get_capture_exclusion_lease(path: Path, lease_id: str) -> dict[str, Any] | None:
    with connection(path) as con:
        row = con.execute("SELECT * FROM capture_exclusion_leases WHERE id=?", (lease_id,)).fetchone()
        return dict(row) if row else None

def requested_capture_exclusion_leases(path: Path) -> list[dict[str, Any]]:
    now_utc = datetime.now(timezone.utc)
    with connection(path) as con:
        rows = con.execute("SELECT * FROM capture_exclusion_leases WHERE state='requested' ORDER BY created_at").fetchall()
        return [dict(r) for r in rows if _parse_timestamp_utc(r["expires_at"]) is None or _timestamp_future(r["expires_at"], now_utc=now_utc)]

def activate_capture_exclusion_lease(path: Path, lease_id: str) -> None:
    with connection(path) as con:
        con.execute("UPDATE capture_exclusion_leases SET state='active',activated_at=?,last_error=NULL WHERE id=? AND state='requested'", (now_iso(), lease_id))

def request_release_capture_exclusion(path: Path, lease_id: str) -> dict[str, Any] | None:
    from datetime import timedelta
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute("SELECT * FROM capture_exclusion_leases WHERE id=?", (lease_id,)).fetchone()
        if not row:
            return None
        if row['state'] in {'releasing','released','expired','failed'}:
            return dict(row)
        release_after = (datetime.now().astimezone() + timedelta(milliseconds=max(0,int(row['post_margin_ms'])))).isoformat(timespec='milliseconds')
        con.execute("UPDATE capture_exclusion_leases SET state='releasing',release_after=? WHERE id=?", (release_after, lease_id))
    return get_capture_exclusion_lease(path, lease_id)

def fail_capture_exclusion_lease(path: Path, lease_id: str, error: str) -> None:
    with connection(path) as con:
        con.execute("UPDATE capture_exclusion_leases SET state='failed',released_at=?,last_error=? WHERE id=?",
                    (now_iso(), error[:1000], lease_id))

def maintain_capture_exclusion_leases(path: Path) -> bool:
    """Expire/release leases et indique si la capture doit rester exclue.

    Hot path du daemon : lecture seule tant qu'aucune transition n'est due, afin
    de ne pas générer d'écritures SQLite quatre fois par seconde.
    """
    now = now_iso()
    now_utc = datetime.now(timezone.utc)
    with connection(path) as con:
        rows = con.execute(
            "SELECT id,state,expires_at,release_after FROM capture_exclusion_leases WHERE state IN ('requested','active','releasing')"
        ).fetchall()
        active = False
        for row in rows:
            state = str(row['state'])
            if state in {'requested','active'} and _timestamp_due(row['expires_at'], now_utc=now_utc):
                con.execute("UPDATE capture_exclusion_leases SET state='expired',released_at=? WHERE id=?", (now,row['id']))
                continue
            if state == 'releasing' and row['release_after'] is not None and _timestamp_due(row['release_after'], now_utc=now_utc):
                con.execute("UPDATE capture_exclusion_leases SET state='released',released_at=? WHERE id=?", (now,row['id']))
                continue
            active = True
        return active

def capture_source_preferences(path: Path) -> dict[str, bool]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        rows = con.execute("SELECT source_key,enabled FROM capture_source_preferences ORDER BY source_key").fetchall()
        return {str(r[0]): bool(r[1]) for r in rows}

def set_capture_source_preferences(path: Path, preferences: list[dict[str, Any]]) -> dict[str, bool]:
    ensure_database_ready(path)
    normalized: list[tuple[str, int, str]] = []
    now = now_iso()
    for item in preferences:
        key = str(item.get("key") or item.get("source_key") or "").strip()
        if not key:
            raise ValueError("invalid_capture_source_key")
        enabled = item.get("enabled")
        if not isinstance(enabled, bool):
            raise ValueError("invalid_capture_source_enabled")
        normalized.append((key, 1 if enabled else 0, now))
    with connection(path) as con:
        for key, enabled, updated in normalized:
            con.execute(
                "INSERT INTO capture_source_preferences(source_key,enabled,updated_at) VALUES (?,?,?) "
                "ON CONFLICT(source_key) DO UPDATE SET enabled=excluded.enabled,updated_at=excluded.updated_at",
                (key, enabled, updated),
            )
    return capture_source_preferences(path)

def speech_backlog_status(path: Path) -> dict[str, Any]:
    """Pression de travail speech légère pour routage hybride et UI.

    Les jobs ``running`` sont comptés séparément et dans ``work_audio_seconds``.
    C'est important quand plusieurs workers ont déjà claim des jobs: un worker
    bloqué derrière l'inférence locale ne doit pas rendre artificiellement la
    file ``pending`` vide et empêcher le délestage provider.
    """
    ensure_database_ready(path)
    now = datetime.now(timezone.utc)
    pending_seconds = 0.0
    running_seconds = 0.0
    oldest: datetime | None = None
    pending_count = 0
    running_count = 0
    with read_connection(path) as con:
        rows = con.execute(
            "SELECT state,payload_json,created_at FROM processing_jobs WHERE state IN ('pending','running') AND job_type='speech_transcribe' ORDER BY id"
        ).fetchall()
    for row in rows:
        state = str(row[0] or "")
        try:
            payload = json.loads(row[1] or "{}")
        except Exception:
            payload = {}
        seconds = float(payload.get("asr_fresh_duration_ms") or payload.get("asr_input_duration_ms") or 0) / 1000.0
        if state == "running":
            running_count += 1
            running_seconds += seconds
            continue
        pending_count += 1
        pending_seconds += seconds
        dt = _parse_timestamp_utc(row[2])
        if dt is not None and (oldest is None or dt < oldest):
            oldest = dt
    oldest_age = max(0.0, (now - oldest).total_seconds()) if oldest else 0.0
    return {
        "pending_chunks": pending_count,
        "pending_audio_seconds": round(pending_seconds, 3),
        "running_chunks": running_count,
        "running_audio_seconds": round(running_seconds, 3),
        "work_audio_seconds": round(pending_seconds + running_seconds, 3),
        "oldest_pending_age_seconds": round(oldest_age, 3),
        "oldest_pending_at": oldest.isoformat() if oldest else None,
    }

def create_session(path: Path, *, origin: str, started_at: str, title: str | None = None, metadata: dict[str, Any] | None = None) -> int:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute(
            "INSERT INTO sessions(origin,title,started_at,status,source_metadata_json) VALUES (?,?,?,?,?)",
            (origin, title, started_at, "open", json.dumps(metadata or {}, ensure_ascii=False)),
        )
        return int(cur.lastrowid)

def close_session(path: Path, session_id: int, *, ended_at: str | None = None) -> None:
    with connection(path) as con:
        con.execute("UPDATE sessions SET ended_at=?, status='closed' WHERE id=?", (ended_at or now_iso(), session_id))

def rename_session(path: Path, session_id: int, title: str) -> None:
    with connection(path) as con:
        con.execute("UPDATE sessions SET title=? WHERE id=?", (title, session_id))

def enqueue_audio_job(path: Path, *, session_id: int, payload: dict[str, Any], expires_at: str | None = None) -> int:
    now = now_iso()
    with connection(path) as con:
        cur = con.execute(
            "INSERT INTO processing_jobs(session_id,job_type,state,attempts,created_at,updated_at,expires_at,payload_json) VALUES (?,?,?,?,?,?,?,?)",
            (session_id, "speech_transcribe", "pending", 0, now, now, expires_at, json.dumps(payload, ensure_ascii=False)),
        )
        return int(cur.lastrowid)

def claim_job(path: Path) -> dict[str, Any] | None:
    con = _connect(path)
    try:
        con.execute("BEGIN IMMEDIATE")
        now = now_iso()
        now_utc = datetime.now(timezone.utc)
        candidates = con.execute(
            "SELECT * FROM processing_jobs WHERE state='pending' ORDER BY id"
        ).fetchall()
        row = None
        for candidate in candidates:
            if candidate["next_attempt_at"] is not None and _timestamp_future(candidate["next_attempt_at"], now_utc=now_utc):
                continue
            if candidate["expires_at"] is not None and _timestamp_due(candidate["expires_at"], now_utc=now_utc):
                continue
            row = candidate
            break
        if not row:
            con.rollback()
            return None
        con.execute(
            "UPDATE processing_jobs SET state='running', attempts=attempts+1, updated_at=?, next_attempt_at=NULL WHERE id=? AND state='pending'",
            (now, row["id"]),
        )
        con.commit()
        fresh = con.execute("SELECT * FROM processing_jobs WHERE id=?", (row["id"],)).fetchone()
        out = dict(fresh)
        out["payload"] = json.loads(out.pop("payload_json") or "{}")
        return out
    finally:
        con.close()

def finish_job(path: Path, job_id: int) -> None:
    with connection(path) as con:
        con.execute("UPDATE processing_jobs SET state='done', updated_at=?, last_error=NULL, next_attempt_at=NULL WHERE id=?", (now_iso(), job_id))

def defer_job(path: Path, job_id: int, error: str, *, delay_seconds: float, preserve_attempt: bool = True) -> str:
    from datetime import timedelta
    now_dt = datetime.now().astimezone()
    next_at = (now_dt + timedelta(seconds=max(1.0, delay_seconds))).isoformat(timespec="seconds")
    with connection(path) as con:
        if preserve_attempt:
            con.execute(
                "UPDATE processing_jobs SET state='pending', attempts=max(0,attempts-1), updated_at=?, last_error=?, next_attempt_at=? WHERE id=?",
                (now_iso(), error[:2000], next_at, job_id),
            )
        else:
            con.execute(
                "UPDATE processing_jobs SET state='pending', updated_at=?, last_error=?, next_attempt_at=? WHERE id=?",
                (now_iso(), error[:2000], next_at, job_id),
            )
    return "pending"

def expire_jobs(path: Path) -> list[str]:
    """Expire les jobs en attente dont la rétention audio est dépassée et retourne leurs chemins audio."""
    now = now_iso()
    now_utc = datetime.now(timezone.utc)
    expired_paths: list[str] = []
    with connection(path) as con:
        rows = con.execute(
            "SELECT id,expires_at,payload_json FROM processing_jobs WHERE state='pending' AND expires_at IS NOT NULL"
        ).fetchall()
        for row in rows:
            if not _timestamp_due(row["expires_at"], now_utc=now_utc):
                continue
            try:
                payload = json.loads(row["payload_json"] or "{}")
                audio_path = payload.get("audio_path")
                if audio_path:
                    expired_paths.append(str(audio_path))
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            con.execute(
                "UPDATE processing_jobs SET state='expired', updated_at=?, last_error='audio retention expired' WHERE id=?",
                (now, row["id"]),
            )
    return expired_paths

def expire_jobs_detailed(path: Path) -> list[dict[str, Any]]:
    """Expire les jobs et retourne le contexte nécessaire à un événement de gap."""
    now = now_iso()
    now_utc = datetime.now(timezone.utc)
    expired: list[dict[str, Any]] = []
    with connection(path) as con:
        rows = con.execute(
            "SELECT id,session_id,expires_at,payload_json FROM processing_jobs WHERE state='pending' AND expires_at IS NOT NULL"
        ).fetchall()
        for row in rows:
            if not _timestamp_due(row["expires_at"], now_utc=now_utc):
                continue
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                payload = {}
            expired.append({
                "job_id": int(row["id"]),
                "session_id": row["session_id"],
                "stream_id": payload.get("stream_id"),
                "audio_path": payload.get("audio_path"),
            })
            con.execute(
                "UPDATE processing_jobs SET state='expired', updated_at=?, last_error='audio retention expired' WHERE id=?",
                (now, row["id"]),
            )
    return expired

def fail_job(path: Path, job_id: int, error: str, *, max_attempts: int) -> str:
    with connection(path) as con:
        row = con.execute("SELECT attempts FROM processing_jobs WHERE id=?", (job_id,)).fetchone()
        attempts = int(row[0]) if row else max_attempts
        state = "failed" if attempts >= max_attempts else "pending"
        con.execute("UPDATE processing_jobs SET state=?, updated_at=?, last_error=? WHERE id=?", (state, now_iso(), error[:2000], job_id))
        return state

def _session_start_epoch(con: sqlite3.Connection, session_id: int) -> float:
    value = con.execute("SELECT started_at FROM sessions WHERE id=?", (session_id,)).fetchone()
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(str(value[0])).timestamp()
    except ValueError:
        return 0.0

def insert_transcription(path: Path, *, session_id: int, source_kind: str, source_node: str, capture_started_at: str, payload: dict[str, Any], stt_engine: str, speaker_namespace: str | None = None) -> list[int]:
    capture_epoch = datetime.fromisoformat(capture_started_at).timestamp()
    with connection(path) as con:
        session_epoch = _session_start_epoch(con, session_id)
        offset_ms = max(0, round((capture_epoch - session_epoch) * 1000))
        api_segments = payload.get("segments") if isinstance(payload, dict) else None
        if not isinstance(api_segments, list) or not api_segments:
            text = str(payload.get("text", "") if isinstance(payload, dict) else payload).strip()
            api_segments = [{"text": text, "start": 0, "end": 0, "speaker": None}] if text else []
        ids: list[int] = []
        for segment in api_segments:
            text = str(segment.get("text") or "").strip()
            if not text:
                continue
            start_ms = offset_ms + round(float(segment.get("start") or 0) * 1000)
            end_ms = offset_ms + round(float(segment.get("end") or segment.get("start") or 0) * 1000)
            cur = con.execute(
                """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,stt_engine,session_speaker,revision,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (session_id, start_ms, max(end_ms, start_ms), source_kind, source_node, text, text, stt_engine, (f"{speaker_namespace}:{segment.get('speaker')}" if speaker_namespace and segment.get("speaker") else segment.get("speaker")), 1, now_iso()),
            )
            ids.append(int(cur.lastrowid))
        return ids

def mark_duplicate(path: Path, segment_id: int, duplicate_of: int) -> None:
    with connection(path) as con:
        con.execute("UPDATE segments SET is_duplicate=1, duplicate_of_segment_id=? WHERE id=?", (duplicate_of, segment_id))

def _speaker_namespace(raw_speaker: str) -> str:
    """Namespace de diarisation fourni à un appel STT (ex. chunk_123)."""
    return raw_speaker.rsplit(":", 1)[0] if ":" in raw_speaker else raw_speaker

def _next_speaker_cluster_label(con: sqlite3.Connection, session_id: int) -> str:
    labels = [str(row[0]) for row in con.execute("SELECT label FROM session_speaker_clusters WHERE session_id=?", (session_id,))]
    highest = 0
    for label in labels:
        if label.startswith("S") and label[1:].isdigit():
            highest = max(highest, int(label[1:]))
    return f"S{highest + 1}"

def _ensure_speaker_member(con: sqlite3.Connection, session_id: int, raw_speaker: str) -> tuple[int, str]:
    row = con.execute(
        """SELECT c.id,c.label FROM session_speaker_members m
           JOIN session_speaker_clusters c ON c.id=m.cluster_id
           WHERE m.session_id=? AND m.raw_speaker=?""",
        (session_id, raw_speaker),
    ).fetchone()
    if row:
        return int(row[0]), str(row[1])
    label = _next_speaker_cluster_label(con, session_id)
    cur = con.execute(
        "INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",
        (session_id, label, now_iso()),
    )
    cluster_id = int(cur.lastrowid)
    evidence = json.dumps([{"reason": "provider-local-label", "confidence": 0.35}], ensure_ascii=False)
    con.execute(
        """INSERT INTO session_speaker_members(session_id,raw_speaker,cluster_id,confidence,evidence_json,updated_at)
           VALUES (?,?,?,?,?,?)""",
        (session_id, raw_speaker, cluster_id, 0.35, evidence, now_iso()),
    )
    return cluster_id, label

def _cluster_raw_speakers(con: sqlite3.Connection, session_id: int, cluster_id: int) -> list[str]:
    return [str(row[0]) for row in con.execute(
        "SELECT raw_speaker FROM session_speaker_members WHERE session_id=? AND cluster_id=?",
        (session_id, cluster_id),
    )]

def _append_member_evidence(raw_json: str | None, evidence: dict[str, Any]) -> str:
    try:
        items = json.loads(raw_json or "[]")
        if not isinstance(items, list):
            items = []
    except (TypeError, ValueError, json.JSONDecodeError):
        items = []
    if evidence not in items:
        items.append(evidence)
    return json.dumps(items[-20:], ensure_ascii=False)

def _merge_speaker_clusters(
    con: sqlite3.Connection,
    *,
    session_id: int,
    left_raw: str,
    right_raw: str,
    confidence: float,
    reason: str,
    segment_ids: tuple[int, int],
) -> bool:
    left_id, left_label = _ensure_speaker_member(con, session_id, left_raw)
    right_id, right_label = _ensure_speaker_member(con, session_id, right_raw)
    if left_id == right_id:
        return False

    left_members = _cluster_raw_speakers(con, session_id, left_id)
    right_members = _cluster_raw_speakers(con, session_id, right_id)
    # Deux labels différents produits par le même appel STT sont une preuve forte
    # de locuteurs distincts. Une chaîne de doublons ne doit jamais les fusionner.
    for lraw in left_members:
        for rraw in right_members:
            if _speaker_namespace(lraw) == _speaker_namespace(rraw) and lraw != rraw:
                return False

    aliases = {str(row[0]): str(row[1]) for row in con.execute(
        "SELECT session_speaker,display_name FROM session_speaker_aliases WHERE session_id=? AND session_speaker IN (?,?)",
        (session_id, left_label, right_label),
    )}
    if left_label in aliases and right_label in aliases and aliases[left_label] != aliases[right_label]:
        # Deux noms explicitement confirmés par l'utilisateur gagnent sur l'heuristique.
        return False

    keep_id, keep_label, drop_id, drop_label = (
        (left_id, left_label, right_id, right_label)
        if left_id < right_id else
        (right_id, right_label, left_id, left_label)
    )
    evidence = {"reason": reason, "confidence": round(float(confidence), 4), "segments": list(segment_ids)}
    rows = con.execute(
        "SELECT raw_speaker,confidence,evidence_json FROM session_speaker_members WHERE session_id=? AND cluster_id=?",
        (session_id, drop_id),
    ).fetchall()
    for row in rows:
        member_conf = min(float(row[1] if row[1] is not None else 1.0), float(confidence))
        con.execute(
            """UPDATE session_speaker_members SET cluster_id=?,confidence=?,evidence_json=?,updated_at=?
               WHERE session_id=? AND raw_speaker=?""",
            (keep_id, member_conf, _append_member_evidence(row[2], evidence), now_iso(), session_id, row[0]),
        )

    if drop_label in aliases and keep_label not in aliases:
        con.execute(
            """INSERT INTO session_speaker_aliases(session_id,session_speaker,display_name,updated_at)
               VALUES (?,?,?,?) ON CONFLICT(session_id,session_speaker) DO UPDATE SET
               display_name=excluded.display_name,updated_at=excluded.updated_at""",
            (session_id, keep_label, aliases[drop_label], now_iso()),
        )
    con.execute("DELETE FROM session_speaker_aliases WHERE session_id=? AND session_speaker=?", (session_id, drop_label))
    con.execute("DELETE FROM session_speaker_clusters WHERE id=?", (drop_id,))
    return True

def reconcile_session_speakers(path: Path, session_id: int) -> dict[str, Any]:
    """Construit des labels S1/S2/... cohérents sans inventer d'identité vocale.

    Les labels de deux chunks sont fusionnés uniquement lorsque la déduplication
    audio/texte a déjà établi qu'ils représentent la même parole. Cela exploite
    l'overlap STT et les captures simultanées multi-mic, tout en conservant comme
    contrainte dure les speakers distincts observés dans un même appel diarized_json.
    """
    ensure_database_ready(path)
    con = _connect(path)
    merges = 0
    blocked = 0
    try:
        con.execute("BEGIN IMMEDIATE")
        raw_rows = con.execute(
            "SELECT DISTINCT session_speaker FROM segments WHERE session_id=? AND session_speaker IS NOT NULL AND session_speaker<>''",
            (session_id,),
        ).fetchall()
        for row in raw_rows:
            _ensure_speaker_member(con, session_id, str(row[0]))

        duplicate_rows = con.execute(
            """SELECT d.id,d.session_speaker,o.id,o.session_speaker
               FROM segments d JOIN segments o ON o.id=d.duplicate_of_segment_id
               WHERE d.session_id=? AND d.session_speaker IS NOT NULL AND o.session_speaker IS NOT NULL""",
            (session_id,),
        ).fetchall()
        for row in duplicate_rows:
            left_raw, right_raw = str(row[1]), str(row[3])
            if left_raw == right_raw:
                continue
            if _merge_speaker_clusters(
                con, session_id=session_id, left_raw=left_raw, right_raw=right_raw,
                confidence=0.99, reason="duplicate-audio", segment_ids=(int(row[0]), int(row[2])),
            ):
                merges += 1
            else:
                left = con.execute("SELECT cluster_id FROM session_speaker_members WHERE session_id=? AND raw_speaker=?", (session_id, left_raw)).fetchone()
                right = con.execute("SELECT cluster_id FROM session_speaker_members WHERE session_id=? AND raw_speaker=?", (session_id, right_raw)).fetchone()
                if left and right and int(left[0]) != int(right[0]):
                    blocked += 1

        # Matérialise le cluster sur les segments pour les recherches/API et garde
        # session_speaker comme label brut de provenance (chunk_N:SPEAKER_XX).
        rows = con.execute(
            """SELECT m.raw_speaker,c.label,m.confidence,m.evidence_json
               FROM session_speaker_members m JOIN session_speaker_clusters c ON c.id=m.cluster_id
               WHERE m.session_id=?""",
            (session_id,),
        ).fetchall()
        for row in rows:
            try:
                evidence = json.loads(row[3] or "[]")
                reason = str(evidence[-1].get("reason")) if evidence else "provider-local-label"
            except Exception:
                reason = "provider-local-label"
            con.execute(
                """UPDATE segments SET speaker_cluster=?,speaker_cluster_confidence=?,speaker_cluster_reason=?
                   WHERE session_id=? AND session_speaker=?
                   AND (speaker_cluster IS NULL OR speaker_cluster_reason IS NULL
                        OR speaker_cluster_reason IN ('provider-local-label','duplicate-audio','retained-audio-reprocess'))
                   AND (speaker_cluster IS NOT ? OR speaker_cluster_confidence IS NOT ? OR speaker_cluster_reason IS NOT ?)""",
                (row[1], row[2], reason, session_id, row[0], row[1], row[2], reason),
            )
        con.commit()
        cluster_count = int(con.execute("SELECT count(*) FROM session_speaker_clusters WHERE session_id=?", (session_id,)).fetchone()[0])
        member_count = int(con.execute("SELECT count(*) FROM session_speaker_members WHERE session_id=?", (session_id,)).fetchone()[0])
        return {"session_id": session_id, "clusters": cluster_count, "raw_labels": member_count, "merges": merges, "blocked_merges": blocked}
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def speaker_clusters(path: Path, session_id: int) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with connection(path) as con:
        alias_rows = con.execute("SELECT session_speaker,display_name FROM session_speaker_aliases WHERE session_id=?", (session_id,)).fetchall()
        aliases = {str(row[0]): str(row[1]) for row in alias_rows}
        clusters = []
        for row in con.execute(
            """SELECT c.id,c.label,c.created_at,count(m.raw_speaker) AS raw_label_count,
                      min(m.confidence) AS min_confidence,max(m.confidence) AS max_confidence
               FROM session_speaker_clusters c LEFT JOIN session_speaker_members m ON m.cluster_id=c.id
               WHERE c.session_id=? GROUP BY c.id ORDER BY c.id""",
            (session_id,),
        ):
            item = dict(row)
            item["display_name"] = aliases.get(str(item["label"]))
            item["members"] = [dict(m) for m in con.execute(
                "SELECT raw_speaker,confidence,evidence_json,updated_at FROM session_speaker_members WHERE session_id=? AND cluster_id=? ORDER BY raw_speaker",
                (session_id, item["id"]),
            )]
            clusters.append(item)
        return clusters

def recent_cross_source_segments(path: Path, *, session_id: int, source_node: str, around_ms: int, window_ms: int = 5000) -> list[dict[str, Any]]:
    with connection(path) as con:
        rows = con.execute(
            """SELECT id,started_at_ms,ended_at_ms,source_kind,source_node,COALESCE(refined_text,final_text,raw_text,'') AS text
               FROM segments WHERE session_id=? AND COALESCE(source_node,'')<>? AND is_duplicate=0
               AND ended_at_ms>=? AND started_at_ms<=? ORDER BY id DESC LIMIT 30""",
            (session_id, source_node, around_ms-window_ms, around_ms+window_ms),
        ).fetchall()
        return [dict(row) for row in rows]

def recent_same_source_segments(
    path: Path,
    *,
    session_id: int,
    source_node: str,
    started_at_ms: int,
    ended_at_ms: int,
    exclude_ids: list[int] | None = None,
    margin_ms: int = 2500,
) -> list[dict[str, Any]]:
    """Segments visibles du même node autour d'une frontière de chunks overlappés."""
    exclude_ids = exclude_ids or []
    with connection(path) as con:
        params: list[Any] = [session_id, source_node, started_at_ms - margin_ms, ended_at_ms + margin_ms]
        clause = ""
        if exclude_ids:
            placeholders = ",".join("?" for _ in exclude_ids)
            clause = f" AND id NOT IN ({placeholders})"
            params.extend(exclude_ids)
        rows = con.execute(
            f"""SELECT id,started_at_ms,ended_at_ms,source_kind,source_node,COALESCE(refined_text,final_text,raw_text,'') AS text
                FROM segments WHERE session_id=? AND COALESCE(source_node,'')=? AND is_duplicate=0
                AND ended_at_ms>=? AND started_at_ms<=?{clause}
                ORDER BY id DESC LIMIT 40""",
            params,
        ).fetchall()
        return [dict(row) for row in rows]

def queue_stats(path: Path) -> dict[str, int]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        rows = con.execute("SELECT state,count(*) n FROM processing_jobs GROUP BY state").fetchall()
        return {str(row[0]): int(row[1]) for row in rows}

def asr_stats(path: Path, *, session_id: int | None = None) -> dict[str, Any]:
    """Agrège les métriques ASR persistées dans les session_events V1.7+."""
    ensure_database_ready(path)
    with connection(path) as con:
        if session_id is None:
            rows = con.execute(
                "SELECT event_type,detail_json,occurred_at,session_id FROM session_events "
                "WHERE event_type IN ('asr_chunk_enqueued','asr_chunk_transcribed') ORDER BY id"
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT event_type,detail_json,occurred_at,session_id FROM session_events "
                "WHERE session_id=? AND event_type IN ('asr_chunk_enqueued','asr_chunk_transcribed') ORDER BY id",
                (session_id,),
            ).fetchall()
    enqueued: list[dict[str, Any]] = []
    completed: list[dict[str, Any]] = []
    reasons: dict[str, int] = {}
    for row in rows:
        try:
            detail = json.loads(row["detail_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            detail = {}
        detail["occurred_at"] = row["occurred_at"]
        detail["session_id"] = row["session_id"]
        if row["event_type"] == "asr_chunk_enqueued":
            enqueued.append(detail)
            reason = str(detail.get("flush_reason") or "unknown")
            reasons[reason] = reasons.get(reason, 0) + 1
        else:
            completed.append(detail)

    def avg(items: list[dict[str, Any]], key: str) -> float | None:
        values = [float(item[key]) for item in items if item.get(key) is not None]
        return round(sum(values) / len(values), 3) if values else None

    return {
        "session_id": session_id,
        "enqueued_chunks": len(enqueued),
        "completed_chunks": len(completed),
        "avg_fresh_duration_seconds": None if not enqueued else round((avg(enqueued, "fresh_duration_ms") or 0.0) / 1000.0, 3),
        "avg_input_duration_seconds": None if not enqueued else round((avg(enqueued, "input_duration_ms") or 0.0) / 1000.0, 3),
        "avg_vad_regions_per_chunk": avg(enqueued, "vad_region_count"),
        "avg_leading_overlap_ms": avg(enqueued, "leading_overlap_ms"),
        "avg_buffer_wait_ms": avg(enqueued, "buffer_wait_ms"),
        "avg_provider_latency_ms": avg(completed, "provider_latency_ms"),
        "avg_realtime_factor": avg(completed, "realtime_factor"),
        "flush_reasons": reasons,
        "last_enqueued": enqueued[-1] if enqueued else None,
        "last_completed": completed[-1] if completed else None,
    }

def stt_routing_stats(path: Path, *, session_id: int | None = None, limit: int = 20) -> dict[str, Any]:
    """Agrège la part de charge STT traitée localement ou en overflow provider.

    Les durées sont rétrocompatibles avec les événements CCR-026 (API 1.14+).
    Les compteurs mots/caractères sont exacts pour les événements produits à
    partir du backend 1.24; les événements plus anciens restent visibles mais
    réduisent explicitement ``text_metrics.coverage_percent``.
    """
    ensure_database_ready(path)
    params: list[Any] = []
    where = "event_type='asr_chunk_transcribed'"
    if session_id is not None:
        where += " AND session_id=?"
        params.append(int(session_id))
    with read_connection(path) as con:
        rows = con.execute(
            f"SELECT id,session_id,stream_id,occurred_at,detail_json FROM session_events WHERE {where} ORDER BY id",
            params,
        ).fetchall()

    def bucket() -> dict[str, Any]:
        return {
            "chunks": 0,
            "audio_seconds": 0.0,
            "input_audio_seconds": 0.0,
            "words": 0,
            "chars": 0,
            "text_metric_chunks": 0,
            "latency_ms": 0,
            "avg_latency_ms": None,
            "realtime_factor": None,
        }

    local = bucket()
    overflow = bucket()
    other = bucket()
    reasons: dict[str, int] = {}
    overflow_reasons: dict[str, int] = {}
    recent: list[dict[str, Any]] = []
    route_sequence: list[str] = []

    for row in rows:
        try:
            detail = json.loads(row["detail_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            detail = {}
        route = str(detail.get("stt_route") or "unknown")
        reason = str(detail.get("stt_route_reason") or "unknown")
        reasons[reason] = reasons.get(reason, 0) + 1
        if route == "overflow-provider":
            target = overflow
            overflow_reasons[reason] = overflow_reasons.get(reason, 0) + 1
        elif route == "local":
            target = local
        else:
            target = other

        fresh_ms = int(detail.get("fresh_duration_ms") or detail.get("input_duration_ms") or 0)
        input_ms = int(detail.get("input_duration_ms") or 0)
        latency_ms = int(detail.get("provider_latency_ms") or 0)
        target["chunks"] += 1
        target["audio_seconds"] += fresh_ms / 1000.0
        target["input_audio_seconds"] += input_ms / 1000.0
        target["latency_ms"] += latency_ms

        word_count = detail.get("output_word_count")
        char_count = detail.get("output_char_count")
        if word_count is not None and char_count is not None:
            target["words"] += max(0, int(word_count))
            target["chars"] += max(0, int(char_count))
            target["text_metric_chunks"] += 1

        if route in {"local", "overflow-provider"}:
            route_sequence.append(route)
        recent.append({
            "id": int(row["id"]),
            "session_id": row["session_id"],
            "stream_id": row["stream_id"],
            "occurred_at": row["occurred_at"],
            "job_id": detail.get("job_id"),
            "route": route,
            "reason": reason,
            "engine": detail.get("stt_engine"),
            "audio_seconds": round(fresh_ms / 1000.0, 3),
            "input_audio_seconds": round(input_ms / 1000.0, 3),
            "words": int(word_count) if word_count is not None else None,
            "chars": int(char_count) if char_count is not None else None,
            "latency_ms": latency_ms,
            "realtime_factor": detail.get("realtime_factor"),
        })

    for target in (local, overflow, other):
        target["audio_seconds"] = round(float(target["audio_seconds"]), 3)
        target["input_audio_seconds"] = round(float(target["input_audio_seconds"]), 3)
        if target["chunks"]:
            target["avg_latency_ms"] = round(float(target["latency_ms"]) / int(target["chunks"]), 1)
        if target["input_audio_seconds"] > 0:
            target["realtime_factor"] = round((float(target["latency_ms"]) / 1000.0) / float(target["input_audio_seconds"]), 3)

    def total_of(key: str) -> float | int:
        return local[key] + overflow[key] + other[key]

    total_chunks = int(total_of("chunks"))
    total_audio = float(total_of("audio_seconds"))
    total_input = float(total_of("input_audio_seconds"))
    total_words = int(total_of("words"))
    total_chars = int(total_of("chars"))
    metric_chunks = int(total_of("text_metric_chunks"))
    routed_chunks = int(local["chunks"] + overflow["chunks"])
    routed_audio = float(local["audio_seconds"] + overflow["audio_seconds"])
    routed_words = int(local["words"] + overflow["words"])
    routed_chars = int(local["chars"] + overflow["chars"])

    def pct(num: float | int, den: float | int) -> float | None:
        return round((float(num) / float(den)) * 100.0, 3) if den else None

    to_overflow = 0
    to_local = 0
    previous: str | None = None
    for route in route_sequence:
        if previous == "local" and route == "overflow-provider":
            to_overflow += 1
        elif previous == "overflow-provider" and route == "local":
            to_local += 1
        previous = route

    return {
        "session_id": session_id,
        "total": {
            "chunks": total_chunks,
            "audio_seconds": round(total_audio, 3),
            "input_audio_seconds": round(total_input, 3),
            "words": total_words,
            "chars": total_chars,
            "text_metric_chunks": metric_chunks,
        },
        "local": local,
        "overflow": overflow,
        "other": other,
        "percentages": {
            "overflow_chunks": pct(overflow["chunks"], routed_chunks),
            "overflow_audio": pct(overflow["audio_seconds"], routed_audio),
            "overflow_words": pct(overflow["words"], routed_words),
            "overflow_chars": pct(overflow["chars"], routed_chars),
        },
        "text_metrics": {
            "complete": metric_chunks == total_chunks,
            "coverage_chunks": metric_chunks,
            "missing_chunks": max(0, total_chunks - metric_chunks),
            "coverage_percent": pct(metric_chunks, total_chunks),
        },
        "route_reasons": reasons,
        "overflow_reasons": overflow_reasons,
        "transitions": {
            "to_overflow": to_overflow,
            "to_local": to_local,
        },
        "recent": list(reversed(recent[-max(0, int(limit)):])),
    }

def hallucination_guard_stats(path: Path, *, session_id: int | None = None, limit: int = 20) -> dict[str, Any]:
    """Observabilité persistante des segments STT écartés par le garde Whisper."""
    ensure_database_ready(path)
    params: list[Any] = []
    where = "event_type='stt_segment_discarded'"
    if session_id is not None:
        where += " AND session_id=?"
        params.append(int(session_id))
    with read_connection(path) as con:
        rows = con.execute(
            f"SELECT id,session_id,stream_id,occurred_at,detail_json FROM session_events WHERE {where} ORDER BY id DESC",
            params,
        ).fetchall()
    by_reason: dict[str, int] = {}
    by_pattern: dict[str, int] = {}
    job_ids: set[str] = set()
    recent: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        try:
            detail = json.loads(row["detail_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            detail = {}
        reason = str(detail.get("discarded_reason") or "unknown")
        pattern = str(detail.get("pattern_id") or "")
        by_reason[reason] = by_reason.get(reason, 0) + 1
        if pattern:
            by_pattern[pattern] = by_pattern.get(pattern, 0) + 1
        if detail.get("job_id") is not None:
            job_ids.add(str(detail["job_id"]))
        if idx < max(0, int(limit)):
            recent.append({
                "id": int(row["id"]),
                "session_id": row["session_id"],
                "stream_id": row["stream_id"],
                "occurred_at": row["occurred_at"],
                **detail,
            })
    return {
        "session_id": session_id,
        "suppressed_segments": len(rows),
        "suppressed_chunks": len(job_ids),
        "by_reason": by_reason,
        "by_pattern": by_pattern,
        "recent": recent,
    }

def list_sessions(path: Path, *, limit: int = 50) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        rows = con.execute(
            """WITH page AS (
                    SELECT * FROM sessions ORDER BY started_at DESC LIMIT ?
               )
               SELECT p.*, count(seg.id) AS segment_count,
                      COALESCE(sum(CASE WHEN seg.is_duplicate=0 AND COALESCE(seg.is_superseded,0)=0 THEN 1 ELSE 0 END),0) AS visible_segment_count
               FROM page p LEFT JOIN segments seg ON seg.session_id=p.id
               GROUP BY p.id ORDER BY p.started_at DESC""", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

def get_session(path: Path, session_id: int) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        session = con.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not session:
            return None
        aliases = {str(row[0]): str(row[1]) for row in con.execute("SELECT session_speaker,display_name FROM session_speaker_aliases WHERE session_id=?", (session_id,))}
        profiles = {int(row[0]): dict(row) for row in con.execute("SELECT id,display_name,status FROM speaker_profiles")}
        segments = []
        for row in con.execute("SELECT * FROM segments WHERE session_id=? ORDER BY started_at_ms,id", (session_id,)):
            item = dict(row)
            cluster = item.get("speaker_cluster")
            raw = item.get("session_speaker")
            profile = profiles.get(int(item["speaker_profile_id"])) if item.get("speaker_profile_id") is not None else None
            if profile and profile.get("display_name"):
                item["speaker_display"] = profile["display_name"]
            elif profile:
                item["speaker_display"] = f"Unknown-{profile['id']}"
            elif cluster:
                item["speaker_display"] = aliases.get(str(cluster)) or aliases.get(str(raw)) or str(cluster)
            elif raw in aliases:
                item["speaker_display"] = aliases[str(raw)]
            segments.append(item)
        result = dict(session)
        result["segments"] = segments
        result["speaker_aliases"] = aliases
        cluster_rows = con.execute(
            """SELECT c.id,c.label,c.created_at,count(m.raw_speaker) AS raw_label_count,min(m.confidence) AS min_confidence
               FROM session_speaker_clusters c LEFT JOIN session_speaker_members m ON m.cluster_id=c.id
               WHERE c.session_id=? GROUP BY c.id ORDER BY c.id""",
            (session_id,),
        ).fetchall()
        result["speaker_clusters"] = [dict(row) | {"display_name": aliases.get(str(row["label"]))} for row in cluster_rows]
        stream_rows = con.execute(
            """SELECT ss.*,st.stream_key,st.opened_at,st.closed_at,ep.direction,ep.kind,ep.node_name,d.device_key,d.label AS device_label
               FROM session_streams ss JOIN audio_streams st ON st.id=ss.stream_id
               LEFT JOIN audio_endpoints ep ON ep.id=st.endpoint_id
               LEFT JOIN audio_devices d ON d.id=ep.device_id
               WHERE ss.session_id=? ORDER BY ss.attached_at""", (session_id,)
        ).fetchall()
        event_rows = con.execute("SELECT * FROM session_events WHERE session_id=? ORDER BY occurred_at,id", (session_id,)).fetchall()
        result["streams"] = [dict(row) for row in stream_rows]
        result["events"] = [dict(row) for row in event_rows]
        return result

def search_segments(
    path: Path,
    query: str,
    *,
    limit: int = 50,
    offset: int = 0,
    with_page: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_limit = max(1, int(limit))
    page_offset = max(0, int(offset))
    with read_connection(path) as con:
        total = int(con.execute(
            """SELECT count(*)
               FROM segments_fts JOIN segments seg ON seg.id=segments_fts.rowid
               WHERE segments_fts MATCH ? AND seg.is_duplicate=0 AND COALESCE(seg.is_superseded,0)=0""",
            (query,),
        ).fetchone()[0]) if with_page else 0
        rows = con.execute(
            """SELECT seg.id,seg.session_id,seg.started_at_ms,seg.ended_at_ms,seg.source_kind,seg.session_speaker,seg.speaker_cluster,
                      COALESCE(seg.refined_text,seg.final_text,seg.raw_text,'') AS text,
                      snippet(segments_fts,1,'[',']','…',16) AS snippet,
                      s.started_at,s.title
               FROM segments_fts JOIN segments seg ON seg.id=segments_fts.rowid
               JOIN sessions s ON s.id=seg.session_id
               WHERE segments_fts MATCH ? AND seg.is_duplicate=0 AND COALESCE(seg.is_superseded,0)=0
               ORDER BY rank,seg.id LIMIT ? OFFSET ?""", (query, page_limit, page_offset)
        ).fetchall()
        items = [dict(row) for row in rows]
    if with_page:
        return {"items": items, "page": {"limit": page_limit, "offset": page_offset, "total": total}}
    return items

def set_speaker_alias(path: Path, session_id: int, session_speaker: str, display_name: str) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        # Compatibilité 1.2 : si l'utilisateur fournit chunk_N:SPEAKER_XX,
        # nommer le cluster de session correspondant lorsqu'il existe.
        row = con.execute(
            """SELECT c.label FROM session_speaker_members m JOIN session_speaker_clusters c ON c.id=m.cluster_id
               WHERE m.session_id=? AND m.raw_speaker=?""",
            (session_id, session_speaker),
        ).fetchone()
        target = str(row[0]) if row else session_speaker
        con.execute(
            "INSERT INTO session_speaker_aliases(session_id,session_speaker,display_name,updated_at) VALUES (?,?,?,?) ON CONFLICT(session_id,session_speaker) DO UPDATE SET display_name=excluded.display_name,updated_at=excluded.updated_at",
            (session_id, target, display_name, now_iso()),
        )

def set_refined_text(path: Path, segment_id: int, text: str, *, refinement_hash: str | None = None, model: str | None = None, prompt_version: str | None = None) -> None:
    with connection(path) as con:
        con.execute(
            "UPDATE segments SET refined_text=?, refinement_hash=?, refinement_model=?, refinement_prompt_version=?, revision=revision+1 WHERE id=?",
            (text, refinement_hash, model, prompt_version, segment_id),
        )

def get_meta(path: Path, key: str) -> str | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT value FROM schema_meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row else None

def set_meta(path: Path, key: str, value: str) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("INSERT INTO schema_meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

def create_speaker_profile(path: Path, *, display_name: str | None = None, status: str = "unknown") -> int:
    ensure_database_ready(path)
    now = now_iso()
    with connection(path) as con:
        cur = con.execute(
            "INSERT INTO speaker_profiles(display_name,status,consent_status,created_at,updated_at) VALUES (?,?,?,?,?)",
            (display_name, status, "unset", now, now),
        )
        return int(cur.lastrowid)

def list_speaker_profiles(path: Path) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        rows = con.execute(
            "SELECT p.*,count(e.id) AS embedding_count,max(e.created_at) AS last_embedding_at FROM speaker_profiles p LEFT JOIN speaker_embeddings e ON e.speaker_profile_id=p.id WHERE p.status!='reset' GROUP BY p.id ORDER BY p.id"
        ).fetchall()
        return [dict(r) for r in rows]

def get_speaker_profile(path: Path, profile_id: int) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT * FROM speaker_profiles WHERE id=?", (profile_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["embeddings"] = [dict(e) for e in con.execute(
            "SELECT id,model,audio_quality,source_kind,source_node,segment_id,session_id,raw_speaker,duration_seconds,matching_eligible,created_at FROM speaker_embeddings WHERE speaker_profile_id=? ORDER BY id",
            (profile_id,),
        )]
        return item

def rename_speaker_profile(path: Path, profile_id: int, display_name: str) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("UPDATE speaker_profiles SET display_name=?,status='confirmed',updated_at=? WHERE id=?", (display_name, now_iso(), profile_id))

def add_speaker_embedding(path: Path, *, profile_id: int, embedding: bytes, model: str, quality: float, source_kind: str | None, segment_id: int | None, session_id: int | None, raw_speaker: str | None, duration_seconds: float | None, source_node: str | None = None, matching_eligible: bool = True) -> int:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute(
            "INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,segment_id,session_id,raw_speaker,duration_seconds,source_node,matching_eligible,learning_generation) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (profile_id, embedding, model, quality, source_kind, now_iso(), segment_id, session_id, raw_speaker, duration_seconds, source_node, 1 if matching_eligible else 0, _speaker_learning_generation_con(con)),
        )
        con.execute("UPDATE speaker_profiles SET updated_at=? WHERE id=?", (now_iso(), profile_id))
        return int(cur.lastrowid)

def speaker_embedding_candidates(path: Path, *, model: str, min_quality: float = 0.0) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with connection(path) as con:
        generation = _speaker_learning_generation_con(con)
        rows = con.execute(
            "SELECT e.id,e.speaker_profile_id,e.embedding,e.audio_quality,e.source_kind,e.source_node,e.segment_id,e.session_id,e.raw_speaker,e.duration_seconds,p.display_name,p.status FROM speaker_embeddings e JOIN speaker_profiles p ON p.id=e.speaker_profile_id WHERE e.model=? AND COALESCE(e.audio_quality,0)>=? AND COALESCE(e.matching_eligible,1)=1 AND COALESCE(e.learning_generation,0)>=? AND COALESCE(p.status,'unknown') NOT IN ('merged','reset') ORDER BY e.id DESC",
            (model, min_quality, generation),
        ).fetchall()
        return [dict(r) for r in rows]

def rejected_profiles_for_cluster(path: Path, session_id: int, speaker_cluster: str) -> set[int]:
    """Profils explicitement rejetés par l'utilisateur pour ce speaker de session."""
    ensure_database_ready(path)
    with connection(path) as con:
        rows = con.execute(
            "SELECT speaker_profile_id FROM speaker_match_rejections WHERE session_id=? AND speaker_cluster=?",
            (session_id, speaker_cluster),
        ).fetchall()
        return {int(row[0]) for row in rows}

def cluster_for_raw_speaker(path: Path, session_id: int, raw_speaker: str) -> str | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute(
            """SELECT c.label FROM session_speaker_members m
               JOIN session_speaker_clusters c ON c.id=m.cluster_id
               WHERE m.session_id=? AND m.raw_speaker=?""",
            (session_id, raw_speaker),
        ).fetchone()
        return str(row[0]) if row else None

def speaker_rejection_embedding_candidates(
    path: Path,
    *,
    session_id: int,
    model: str,
    min_quality: float = 0.0,
) -> list[dict[str, Any]]:
    """Références acoustiques négatives issues de corrections humaines de la session."""
    ensure_database_ready(path)
    with connection(path) as con:
        generation = _speaker_learning_generation_con(con)
        rows = con.execute(
            """SELECT DISTINCT r.speaker_profile_id AS rejected_profile_id,e.embedding,e.audio_quality,
                              r.speaker_cluster,r.reason,r.updated_at
               FROM speaker_match_rejections r
               JOIN segments s ON s.session_id=r.session_id AND s.speaker_cluster=r.speaker_cluster
               JOIN speaker_embeddings e ON e.segment_id=s.id
               WHERE r.session_id=? AND e.model=? AND COALESCE(e.audio_quality,0)>=?
                 AND COALESCE(e.learning_generation,0)>=?
               ORDER BY r.updated_at DESC,e.id DESC""",
            (session_id, model, min_quality, generation),
        ).fetchall()
        return [dict(row) for row in rows]

def assign_segment_speaker_profile(path: Path, segment_id: int, profile_id: int, confidence: float, method: str) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("UPDATE segments SET speaker_profile_id=?,speaker_confidence=?,speaker_match_method=? WHERE id=?", (profile_id, confidence, method, segment_id))

def _speaker_learning_generation_con(con: sqlite3.Connection) -> int:
    row = con.execute("SELECT value_json FROM runtime_settings WHERE key='speaker_learning_generation'").fetchone()
    if not row:
        return 0
    try:
        return max(0, int(json.loads(str(row[0]))))
    except Exception:
        return 0

def speaker_learning_generation(path: Path) -> int:
    ensure_database_ready(path)
    with read_connection(path) as con:
        return _speaker_learning_generation_con(con)

def set_runtime_setting(path: Path, key: str, value: Any) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute(
            "INSERT INTO runtime_settings(key,value_json,updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), now_iso()),
        )

def get_runtime_setting(path: Path, key: str, default: Any = None) -> Any:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT value_json FROM runtime_settings WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except Exception:
        return default

def set_stt_mode(path: Path, mode: str) -> dict[str, Any]:
    if mode not in {"active", "record-only"}:
        raise ValueError("stt_mode_invalid")
    set_runtime_setting(path, "stt_mode", mode)
    if mode == "record-only":
        protect_pending_speech_jobs(path, reason="record-only")
    return {"stt_mode": mode, "updated_at": now_iso()}

def get_stt_mode(path: Path) -> str:
    value = str(get_runtime_setting(path, "stt_mode", "active") or "active")
    return value if value in {"active", "record-only"} else "active"

def set_provider_block(path: Path, provider_name: str, *, kind: str, reason: str,
                       blocked_until: str | None = None, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    ensure_database_ready(path)
    now = now_iso()
    with connection(path) as con:
        con.execute(
            "INSERT INTO provider_blocks(provider_name,kind,reason,blocked_until,detail_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(provider_name) DO UPDATE SET kind=excluded.kind,reason=excluded.reason,blocked_until=excluded.blocked_until,detail_json=excluded.detail_json,updated_at=excluded.updated_at",
            (provider_name, kind, reason[:2000], blocked_until, json.dumps(detail or {}, ensure_ascii=False), now, now),
        )
    protect_pending_speech_jobs(path, reason=kind, next_attempt_at=blocked_until)
    return get_provider_block(path, provider_name) or {}

def get_provider_block(path: Path, provider_name: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute("SELECT * FROM provider_blocks WHERE provider_name=?", (provider_name,)).fetchone()
    if not row:
        return None
    item = dict(row)
    try: item["detail"] = json.loads(item.pop("detail_json") or "{}")
    except Exception: item["detail"] = {}
    if item.get("blocked_until") and _timestamp_due(item["blocked_until"]):
        clear_provider_block(path, provider_name)
        return None
    return item

def clear_provider_block(path: Path, provider_name: str) -> bool:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute("DELETE FROM provider_blocks WHERE provider_name=?", (provider_name,))
        return bool(cur.rowcount)

def protect_pending_speech_jobs(path: Path, *, reason: str, next_attempt_at: str | None = None) -> int:
    """Protège le backlog voulu: pas d'expiration audio pendant record-only/quota dur."""
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute(
            "UPDATE processing_jobs SET expires_at=NULL,next_attempt_at=COALESCE(?,next_attempt_at),updated_at=?,last_error=COALESCE(last_error,?) "
            "WHERE job_type='speech_transcribe' AND state='pending'",
            (next_attempt_at, now_iso(), reason),
        )
        return int(cur.rowcount)

def session_has_nonterminal_jobs(path: Path, session_id: int) -> bool:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT 1 FROM processing_jobs WHERE session_id=? AND state IN ('pending','running') LIMIT 1", (session_id,)).fetchone()
        return bool(row)

def prune_ghost_sessions(path: Path) -> int:
    """Supprime seulement les sessions live fermées sans transcript ni backlog utile."""
    ensure_database_ready(path)
    with connection(path) as con:
        rows = con.execute(
            """SELECT s.id FROM sessions s
               WHERE s.origin='live_capture' AND s.status='closed'
                 AND NOT EXISTS(SELECT 1 FROM segments x WHERE x.session_id=s.id)
                 AND NOT EXISTS(SELECT 1 FROM processing_jobs j WHERE j.session_id=s.id AND j.state IN ('pending','running'))
                 AND NOT EXISTS(SELECT 1 FROM speaker_audio_samples a WHERE a.session_id=s.id)"""
        ).fetchall()
        ids=[int(r[0]) for r in rows]
        if ids:
            con.executemany("DELETE FROM sessions WHERE id=?", [(i,) for i in ids])
        return len(ids)

def global_metrics(path: Path, *, temp_root: Path | None = None, hours: float | None = None) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        sessions_total=int(con.execute("SELECT count(*) FROM sessions").fetchone()[0])
        segments_total=int(con.execute("SELECT count(*) FROM segments WHERE COALESCE(is_duplicate,0)=0").fetchone()[0])
        speakers_total=int(con.execute("SELECT count(*) FROM speaker_profiles WHERE COALESCE(status,'')!='merged'").fetchone()[0])
        unresolved_clusters=int(con.execute("SELECT count(DISTINCT session_id||':'||COALESCE(speaker_cluster,session_speaker,'')) FROM segments WHERE speaker_profile_id IS NULL AND COALESCE(is_duplicate,0)=0 AND COALESCE(speaker_cluster,session_speaker) IS NOT NULL").fetchone()[0])
        jobs={str(r[0]):int(r[1]) for r in con.execute("SELECT state,count(*) FROM processing_jobs GROUP BY state")}
        ghost_candidates=int(con.execute("""SELECT count(*) FROM sessions s WHERE s.origin='live_capture' AND s.status='closed'
            AND NOT EXISTS(SELECT 1 FROM segments x WHERE x.session_id=s.id)
            AND NOT EXISTS(SELECT 1 FROM processing_jobs j WHERE j.session_id=s.id AND j.state IN ('pending','running'))""").fetchone()[0])
        backlog = con.execute("SELECT payload_json,created_at FROM processing_jobs WHERE state='pending' AND job_type='speech_transcribe' ORDER BY id").fetchall()
        backlog_seconds=0.0
        oldest=None
        for r in backlog:
            try: payload=json.loads(r[0] or '{}')
            except Exception: payload={}
            backlog_seconds += float(payload.get('asr_fresh_duration_ms') or payload.get('asr_input_duration_ms') or 0)/1000.0
            oldest = oldest or r[1]
        blocks=[]
        for r in con.execute("SELECT * FROM provider_blocks ORDER BY provider_name"):
            item=dict(r); item.pop('detail_json',None); blocks.append(item)
        ops={str(r[0]):int(r[1]) for r in con.execute("SELECT status,count(*) FROM speaker_operations GROUP BY status")}
        events={}
        if hours is not None:
            cutoff=(datetime.now(timezone.utc).timestamp()-max(0.0,float(hours))*3600)
            for r in con.execute("SELECT event_type,occurred_at FROM session_events"):
                dt=_parse_timestamp_utc(r[1])
                if dt and dt.timestamp()>=cutoff: events[str(r[0])]=events.get(str(r[0]),0)+1
    spool_files=spool_bytes=0
    if temp_root is not None:
        spool=temp_root/'spool'
        if spool.is_dir():
            for f in spool.glob('*.wav'):
                try: spool_bytes += f.stat().st_size; spool_files += 1
                except OSError: pass
    return {"sessions_total":sessions_total,"segments_total":segments_total,"speaker_profiles_active":speakers_total,"unresolved_speaker_clusters":unresolved_clusters,
            "ghost_session_candidates":ghost_candidates,"jobs":jobs,"backlog_chunks":len(backlog),
            "backlog_audio_seconds":round(backlog_seconds,3),"oldest_pending_at":oldest,
            "spool_files":spool_files,"spool_bytes":spool_bytes,"provider_blocks":blocks,
            "speaker_operations":ops,"window_hours":hours,"events":events}

def _new_speaker_operation_id() -> str:
    import uuid
    return uuid.uuid4().hex

def merge_speaker_profiles(path: Path, source_profile_id: int, target_profile_id: int) -> dict[str, Any]:
    ensure_database_ready(path)
    if source_profile_id == target_profile_id:
        raise ValueError("same_profile")
    op_id=_new_speaker_operation_id(); now=now_iso()
    with connection(path) as con:
        src=con.execute("SELECT * FROM speaker_profiles WHERE id=?",(source_profile_id,)).fetchone()
        tgt=con.execute("SELECT * FROM speaker_profiles WHERE id=?",(target_profile_id,)).fetchone()
        if not src: raise KeyError("source_profile")
        if not tgt: raise KeyError("target_profile")
        if str(src['status'])=='merged' or src['merged_into_profile_id'] is not None: raise ValueError("source_already_merged")
        seg_ids=[int(r[0]) for r in con.execute("SELECT id FROM segments WHERE speaker_profile_id=?",(source_profile_id,))]
        emb_ids=[int(r[0]) for r in con.execute("SELECT id FROM speaker_embeddings WHERE speaker_profile_id=?",(source_profile_id,))]
        rejs=[dict(r) for r in con.execute("SELECT session_id,speaker_cluster,reason,source_method,created_at,updated_at FROM speaker_match_rejections WHERE speaker_profile_id=?",(source_profile_id,))]
        inserted=[]
        for r in rejs:
            exists=con.execute("SELECT 1 FROM speaker_match_rejections WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id=?",(r['session_id'],r['speaker_cluster'],target_profile_id)).fetchone()
            if not exists:
                con.execute("INSERT INTO speaker_match_rejections(session_id,speaker_cluster,speaker_profile_id,reason,source_method,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                            (r['session_id'],r['speaker_cluster'],target_profile_id,r['reason'],r['source_method'],r['created_at'],r['updated_at']))
                inserted.append([r['session_id'],r['speaker_cluster']])
        con.execute("DELETE FROM speaker_match_rejections WHERE speaker_profile_id=?",(source_profile_id,))
        con.execute("UPDATE segments SET speaker_profile_id=? WHERE speaker_profile_id=?",(target_profile_id,source_profile_id))
        con.execute("UPDATE speaker_embeddings SET speaker_profile_id=? WHERE speaker_profile_id=?",(target_profile_id,source_profile_id))
        con.execute("UPDATE speaker_profiles SET status='merged',merged_into_profile_id=?,updated_at=? WHERE id=?",(target_profile_id,now,source_profile_id))
        undo={"segment_ids":seg_ids,"embedding_ids":emb_ids,"rejections":rejs,"inserted_target_rejections":inserted,"source_status":src['status'],"source_display_name":src['display_name']}
        payload={"moved_segments":len(seg_ids),"moved_embeddings":len(emb_ids),"moved_rejections":len(rejs)}
        con.execute("INSERT INTO speaker_operations(id,operation_type,source_profile_id,target_profile_id,status,payload_json,undo_payload_json,created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (op_id,'merge',source_profile_id,target_profile_id,'active',json.dumps(payload),json.dumps(undo),now))
    return {"operation_id":op_id,"operation":"merge","source_profile_id":source_profile_id,"target_profile_id":target_profile_id,**payload,"undo_available":True}

def split_speaker_profile(path: Path, profile_id: int, session_id: int, speaker_cluster: str, *, display_name: str | None = None) -> dict[str, Any]:
    ensure_database_ready(path); op_id=_new_speaker_operation_id(); now=now_iso()
    with connection(path) as con:
        src=con.execute("SELECT * FROM speaker_profiles WHERE id=?",(profile_id,)).fetchone()
        if not src: raise KeyError("profile")
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError("session")
        rows=con.execute("SELECT id FROM segments WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id=? ORDER BY id",(session_id,speaker_cluster,profile_id)).fetchall()
        seg_ids=[int(r[0]) for r in rows]
        if not seg_ids: raise KeyError("speaker_cluster")
        cur=con.execute("INSERT INTO speaker_profiles(display_name,status,consent_status,created_at,updated_at) VALUES (?,?,?,?,?)",(display_name,'confirmed' if display_name else 'unknown','unset',now,now))
        new_id=int(cur.lastrowid)
        ph=','.join('?' for _ in seg_ids)
        emb_ids=[int(r[0]) for r in con.execute(f"SELECT id FROM speaker_embeddings WHERE segment_id IN ({ph}) AND speaker_profile_id=?",[*seg_ids,profile_id])]
        con.execute(f"UPDATE segments SET speaker_profile_id=?,speaker_confidence=1.0,speaker_match_method='user-split' WHERE id IN ({ph})",[new_id,*seg_ids])
        if emb_ids:
            eph=','.join('?' for _ in emb_ids); con.execute(f"UPDATE speaker_embeddings SET speaker_profile_id=? WHERE id IN ({eph})",[new_id,*emb_ids])
        payload={"session_id":session_id,"speaker_cluster":speaker_cluster,"moved_segments":len(seg_ids),"moved_embeddings":len(emb_ids)}
        undo={"segment_ids":seg_ids,"embedding_ids":emb_ids}
        con.execute("INSERT INTO speaker_operations(id,operation_type,source_profile_id,created_profile_id,status,payload_json,undo_payload_json,created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (op_id,'split',profile_id,new_id,'active',json.dumps(payload),json.dumps(undo),now))
    return {"operation_id":op_id,"operation":"split","source_profile_id":profile_id,"new_profile_id":new_id,**payload,"undo_available":True}

def list_speaker_operations(
    path: Path,
    *,
    profile_id: int | None = None,
    limit: int = 100,
    offset: int = 0,
    with_page: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_limit=max(1,int(limit)); page_offset=max(0,int(offset))
    with read_connection(path) as con:
        if profile_id is None:
            total=int(con.execute("SELECT count(*) FROM speaker_operations").fetchone()[0]) if with_page else 0
            rows=con.execute("SELECT * FROM speaker_operations ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",(page_limit,page_offset)).fetchall()
        else:
            params=(profile_id,profile_id,profile_id)
            total=int(con.execute("SELECT count(*) FROM speaker_operations WHERE source_profile_id=? OR target_profile_id=? OR created_profile_id=?",params).fetchone()[0]) if with_page else 0
            rows=con.execute("SELECT * FROM speaker_operations WHERE source_profile_id=? OR target_profile_id=? OR created_profile_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",(*params,page_limit,page_offset)).fetchall()
    out=[]
    for r in rows:
        d=dict(r)
        for k in ('payload_json','undo_payload_json'):
            try: d[k[:-5]]=json.loads(d.pop(k) or '{}')
            except Exception: d[k[:-5]]={}
        d['undo_available']=d.get('status')=='active'
        out.append(d)
    if with_page:
        return {"items":out,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return out

def undo_speaker_operation(path: Path, operation_id: str) -> dict[str, Any]:
    ensure_database_ready(path); now=now_iso()
    with connection(path) as con:
        op=con.execute("SELECT * FROM speaker_operations WHERE id=?",(operation_id,)).fetchone()
        if not op: raise KeyError("operation")
        if op['status']=='undone': return {"operation_id":operation_id,"status":"undone","already_undone":True}
        if op['invalidated_reason']: raise ValueError('operation_invalidated')
        undo=json.loads(op['undo_payload_json'] or '{}')
        if op['operation_type']=='merge':
            src=int(op['source_profile_id']); tgt=int(op['target_profile_id'])
            seg_ids=[int(x) for x in undo.get('segment_ids',[])]; emb_ids=[int(x) for x in undo.get('embedding_ids',[])]
            if seg_ids:
                ph=','.join('?' for _ in seg_ids)
                bad=con.execute(f"SELECT count(*) FROM segments WHERE id IN ({ph}) AND speaker_profile_id!=?",[*seg_ids,tgt]).fetchone()[0]
                if bad: raise ValueError('operation_conflict')
                con.execute(f"UPDATE segments SET speaker_profile_id=? WHERE id IN ({ph})",[src,*seg_ids])
            if emb_ids:
                ph=','.join('?' for _ in emb_ids)
                bad=con.execute(f"SELECT count(*) FROM speaker_embeddings WHERE id IN ({ph}) AND speaker_profile_id!=?",[*emb_ids,tgt]).fetchone()[0]
                if bad: raise ValueError('operation_conflict')
                con.execute(f"UPDATE speaker_embeddings SET speaker_profile_id=? WHERE id IN ({ph})",[src,*emb_ids])
            for sid,cluster in undo.get('inserted_target_rejections',[]):
                con.execute("DELETE FROM speaker_match_rejections WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id=?",(sid,cluster,tgt))
            for r in undo.get('rejections',[]):
                con.execute("INSERT OR IGNORE INTO speaker_match_rejections(session_id,speaker_cluster,speaker_profile_id,reason,source_method,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
                            (r['session_id'],r['speaker_cluster'],src,r['reason'],r.get('source_method'),r['created_at'],r['updated_at']))
            con.execute("UPDATE speaker_profiles SET status=?,merged_into_profile_id=NULL,updated_at=? WHERE id=?",(undo.get('source_status','unknown'),now,src))
        elif op['operation_type']=='split':
            src=int(op['source_profile_id']); new=int(op['created_profile_id'])
            seg_ids=[int(x) for x in undo.get('segment_ids',[])]; emb_ids=[int(x) for x in undo.get('embedding_ids',[])]
            if seg_ids:
                ph=','.join('?' for _ in seg_ids)
                bad=con.execute(f"SELECT count(*) FROM segments WHERE id IN ({ph}) AND speaker_profile_id!=?",[*seg_ids,new]).fetchone()[0]
                if bad: raise ValueError('operation_conflict')
                con.execute(f"UPDATE segments SET speaker_profile_id=?,speaker_match_method='user-undo-split' WHERE id IN ({ph})",[src,*seg_ids])
            if emb_ids:
                ph=','.join('?' for _ in emb_ids)
                con.execute(f"UPDATE speaker_embeddings SET speaker_profile_id=? WHERE id IN ({ph})",[src,*emb_ids])
            extra=con.execute("SELECT (SELECT count(*) FROM segments WHERE speaker_profile_id=?)+(SELECT count(*) FROM speaker_embeddings WHERE speaker_profile_id=?)",(new,new)).fetchone()[0]
            if extra: raise ValueError('operation_conflict')
            con.execute("DELETE FROM speaker_profiles WHERE id=?",(new,))
        con.execute("UPDATE speaker_operations SET status='undone',undone_at=? WHERE id=?",(now,operation_id))
    return {"operation_id":operation_id,"status":"undone","already_undone":False}

def register_import(path: Path, *, session_id: int, original_filename: str, media_type: str, duration_ms: int | None, channel_count: int | None, recorded_at: str | None, source_hash: str, state: str = "done") -> int:
    with connection(path) as con:
        cur = con.execute(
            "INSERT INTO imports(session_id,original_filename,media_type,duration_ms,channel_count,recorded_at,imported_at,source_hash,processing_state,temporary_audio_deleted_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (session_id, original_filename, media_type, duration_ms, channel_count, recorded_at, now_iso(), source_hash, state, now_iso()),
        )
        return int(cur.lastrowid)

def find_import_by_hash(path: Path, source_hash: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute("SELECT * FROM imports WHERE source_hash=?", (source_hash,)).fetchone()
        return dict(row) if row else None

def recover_incomplete_jobs(path: Path) -> int:
    """Remet en attente les jobs laissés running par un arrêt brutal du processus.

    Les tables métier qui reflètent l'état d'un processing_job sont resynchronisées
    dans la même transaction pour éviter qu'une UI affiche durablement ``running``
    après un redémarrage.
    """
    ensure_database_ready(path)
    with connection(path) as con:
        now = now_iso()
        # Une annulation déjà demandée est sûre à terminer après un crash:
        # aucune transaction SQLite incomplète ne survit au processus.
        cancelling = con.execute(
            "SELECT * FROM audio_reprocess_jobs WHERE state='cancelling'"
        ).fetchall()
        for row in cancelling:
            try:
                existing_result = json.loads(row["result_json"] or "{}")
            except Exception:
                existing_result = {}
            result = _normalized_audio_reprocess_cancel_result(row, str(row["id"]), existing_result)
            con.execute(
                """UPDATE audio_reprocess_jobs SET state='cancelled',cancelled_at=?,completed_at=?,updated_at=?,result_json=?
                   WHERE id=?""",
                (now, now, now, json.dumps(result, ensure_ascii=False), row["id"]),
            )
            if row["processing_job_id"] is not None:
                con.execute(
                    "UPDATE processing_jobs SET state='cancelled',updated_at=?,last_error='cancelled by user' WHERE id=?",
                    (now, row["processing_job_id"]),
                )

        # Les reprocess réellement running mais sans demande d'annulation repartent
        # de zéro; leurs mutations métier sont transactionnelles.
        con.execute(
            """UPDATE audio_reprocess_jobs SET state='pending',updated_at=?,
               last_error=COALESCE(last_error,'recovered after restart')
               WHERE state='running'""",
            (now,),
        )
        cur = con.execute(
            """UPDATE processing_jobs SET state='pending', updated_at=?,
               last_error=COALESCE(last_error,'recovered after restart')
               WHERE state='running'""",
            (now,),
        )
        con.execute(
            "UPDATE stt_comparison_jobs SET state='pending', updated_at=?, last_error=COALESCE(last_error,'recovered after restart') WHERE state='running'",
            (now,),
        )
        con.execute(
            """UPDATE session_commands SET state='failed',completed_at=?,last_error='capture coordination interrupted'
               WHERE state='processing'""",
            (now,),
        )
        con.execute(
            """UPDATE session_retention_leases SET state='released',released_at=?
               WHERE state='active' AND reason='continue-transition'""",
            (now,),
        )
        return int(cur.rowcount)

def close_stale_open_sessions(path: Path) -> int:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute("UPDATE sessions SET status='closed', ended_at=COALESCE(ended_at, ?) WHERE status='open'", (now_iso(),))
        return int(cur.rowcount)

def close_stale_audio_streams(path: Path) -> int:
    """Ferme les instances laissées ouvertes après crash/redémarrage du daemon."""
    ensure_database_ready(path)
    with connection(path) as con:
        now = now_iso()
        cur = con.execute("UPDATE audio_streams SET closed_at=? WHERE closed_at IS NULL", (now,))
        con.execute("UPDATE session_streams SET detached_at=COALESCE(detached_at,?) WHERE detached_at IS NULL", (now,))
        return int(cur.rowcount)

def register_audio_stream(
    path: Path,
    *,
    stream_key: str,
    endpoint_key: str,
    device_key: str,
    device_label: str,
    direction: str,
    kind: str,
    node_name: str,
    reasons: list[str] | tuple[str, ...],
    applications: list[str] | tuple[str, ...],
    metadata: dict[str, Any] | None = None,
) -> int:
    """Enregistre une instance de capture agnostique du fabricant/application."""
    ensure_database_ready(path)
    now = now_iso()
    meta = json.dumps(metadata or {}, ensure_ascii=False)
    with connection(path) as con:
        con.execute(
            """INSERT INTO audio_devices(device_key,label,metadata_json,first_seen_at,last_seen_at)
               VALUES (?,?,?,?,?) ON CONFLICT(device_key) DO UPDATE SET
               label=excluded.label, metadata_json=excluded.metadata_json, last_seen_at=excluded.last_seen_at""",
            (device_key, device_label, meta, now, now),
        )
        device_id = int(con.execute("SELECT id FROM audio_devices WHERE device_key=?", (device_key,)).fetchone()[0])
        con.execute(
            """INSERT INTO audio_endpoints(endpoint_key,device_id,direction,kind,node_name,metadata_json,first_seen_at,last_seen_at)
               VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(endpoint_key) DO UPDATE SET
               device_id=excluded.device_id,direction=excluded.direction,kind=excluded.kind,
               node_name=excluded.node_name,metadata_json=excluded.metadata_json,last_seen_at=excluded.last_seen_at""",
            (endpoint_key, device_id, direction, kind, node_name, meta, now, now),
        )
        endpoint_id = int(con.execute("SELECT id FROM audio_endpoints WHERE endpoint_key=?", (endpoint_key,)).fetchone()[0])
        cur = con.execute(
            """INSERT INTO audio_streams(stream_key,endpoint_id,opened_at,reasons_json,applications_json,metadata_json)
               VALUES (?,?,?,?,?,?)""",
            (stream_key, endpoint_id, now, json.dumps(list(reasons), ensure_ascii=False), json.dumps(list(applications), ensure_ascii=False), meta),
        )
        return int(cur.lastrowid)

def close_audio_stream(path: Path, stream_id: int, *, closed_at: str | None = None) -> None:
    with connection(path) as con:
        con.execute("UPDATE audio_streams SET closed_at=COALESCE(closed_at,?) WHERE id=?", (closed_at or now_iso(), stream_id))
        con.execute("UPDATE session_streams SET detached_at=COALESCE(detached_at,?) WHERE stream_id=?", (closed_at or now_iso(), stream_id))

def attach_stream_to_session(
    path: Path,
    *,
    session_id: int,
    stream_id: int,
    correlation_score: float,
    reasons: list[str] | tuple[str, ...],
) -> None:
    with connection(path) as con:
        con.execute(
            """INSERT INTO session_streams(session_id,stream_id,attached_at,correlation_score,correlation_reasons_json)
               VALUES (?,?,?,?,?) ON CONFLICT(session_id,stream_id) DO UPDATE SET
               correlation_score=max(COALESCE(session_streams.correlation_score,0),excluded.correlation_score),
               correlation_reasons_json=excluded.correlation_reasons_json""",
            (session_id, stream_id, now_iso(), float(correlation_score), json.dumps(list(reasons), ensure_ascii=False)),
        )

def add_session_event(
    path: Path,
    *,
    session_id: int | None,
    event_type: str,
    stream_id: int | None = None,
    occurred_at: str | None = None,
    detail: dict[str, Any] | None = None,
) -> int:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute(
            "INSERT INTO session_events(session_id,stream_id,event_type,occurred_at,detail_json) VALUES (?,?,?,?,?)",
            (session_id, stream_id, event_type, occurred_at or now_iso(), json.dumps(detail or {}, ensure_ascii=False)),
        )
        return int(cur.lastrowid)

def list_open_audio_streams(path: Path) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with connection(path) as con:
        rows = con.execute(
            """SELECT st.id,st.stream_key,st.opened_at,st.reasons_json,st.applications_json,
                      ep.endpoint_key,ep.direction,ep.kind,ep.node_name,
                      d.device_key,d.label AS device_label
               FROM audio_streams st
               LEFT JOIN audio_endpoints ep ON ep.id=st.endpoint_id
               LEFT JOIN audio_devices d ON d.id=ep.device_id
               WHERE st.closed_at IS NULL ORDER BY st.opened_at"""
        ).fetchall()
        return [dict(row) for row in rows]

def session_stream_context(path: Path, session_id: int) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with connection(path) as con:
        rows = con.execute(
            """SELECT ss.*,st.stream_key,ep.direction,ep.kind,ep.node_name,d.device_key,d.label AS device_label
               FROM session_streams ss
               JOIN audio_streams st ON st.id=ss.stream_id
               LEFT JOIN audio_endpoints ep ON ep.id=st.endpoint_id
               LEFT JOIN audio_devices d ON d.id=ep.device_id
               WHERE ss.session_id=? ORDER BY ss.attached_at""", (session_id,)
        ).fetchall()
        return [dict(row) for row in rows]

def segment_rows(path: Path, ids: list[int]) -> list[dict[str, Any]]:
    if not ids:
        return []
    ensure_database_ready(path)
    placeholders = ",".join("?" for _ in ids)
    with connection(path) as con:
        rows = con.execute(f"SELECT * FROM segments WHERE id IN ({placeholders}) ORDER BY id", ids).fetchall()
        return [dict(r) for r in rows]

def assign_segment_speaker_cluster(
    path: Path,
    segment_id: int,
    *,
    speaker_cluster: str | None,
    confidence: float,
    reason: str,
    preserve_manual: bool = True,
) -> str:
    """Assign one segment to a session speaker cluster independently of raw labels.

    ``speaker_cluster=None`` creates a fresh Sx label atomically. This is the
    segment-level authority used by acoustic recognition in v1.25;
    ``session_speaker`` remains untouched as provider provenance.
    """
    ensure_database_ready(path)
    con = _connect(path)
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT session_id,speaker_cluster,speaker_cluster_reason,session_speaker FROM segments WHERE id=?",
            (segment_id,),
        ).fetchone()
        if not row:
            raise KeyError("segment")
        session_id = int(row[0])
        current = str(row[1]) if row[1] is not None else None
        current_reason = str(row[2] or "")
        raw_speaker = str(row[3] or "").strip() or None
        if preserve_manual and current and current_reason == "manual-segment-reassignment":
            con.commit()
            return current
        target = str(speaker_cluster).strip() if speaker_cluster is not None else ""
        if target:
            exists = con.execute(
                "SELECT id FROM session_speaker_clusters WHERE session_id=? AND label=?",
                (session_id, target),
            ).fetchone()
            if not exists:
                con.execute(
                    "INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",
                    (session_id, target, now_iso()),
                )
        else:
            target = _next_speaker_cluster_label(con, session_id)
            con.execute(
                "INSERT INTO session_speaker_clusters(session_id,label,created_at) VALUES (?,?,?)",
                (session_id, target, now_iso()),
            )
        con.execute(
            """UPDATE segments SET speaker_cluster=?,speaker_cluster_confidence=?,speaker_cluster_reason=?
               WHERE id=?""",
            (target, max(0.0, min(1.0, float(confidence))), str(reason), segment_id),
        )

        # Keep the legacy raw-label membership table as a *prior* view only.
        # If every visible segment carrying one raw label now converges to the
        # same acoustic Sx, move that prior there and remove an empty ghost
        # cluster. If the raw label was acoustically split, retain the mapping
        # but mark its confidence 0 so it cannot be mistaken for authority.
        if raw_speaker:
            actual = [str(r[0]) for r in con.execute(
                """SELECT DISTINCT speaker_cluster FROM segments
                   WHERE session_id=? AND session_speaker=? AND speaker_cluster IS NOT NULL AND speaker_cluster<>''
                     AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0
                   ORDER BY speaker_cluster""",
                (session_id, raw_speaker),
            ).fetchall()]
            member = con.execute(
                "SELECT cluster_id,evidence_json FROM session_speaker_members WHERE session_id=? AND raw_speaker=?",
                (session_id, raw_speaker),
            ).fetchone()
            if member and len(actual) == 1:
                target_member = con.execute(
                    "SELECT id FROM session_speaker_clusters WHERE session_id=? AND label=?",
                    (session_id, actual[0]),
                ).fetchone()
                if target_member:
                    old_cluster_id = int(member[0])
                    target_cluster_id = int(target_member[0])
                    evidence_json = _append_member_evidence(
                        member[1],
                        {"reason": "acoustic-raw-prior-converged", "confidence": 0.35, "cluster": actual[0]},
                    )
                    con.execute(
                        """UPDATE session_speaker_members SET cluster_id=?,confidence=0.35,evidence_json=?,updated_at=?
                           WHERE session_id=? AND raw_speaker=?""",
                        (target_cluster_id, evidence_json, now_iso(), session_id, raw_speaker),
                    )
                    if old_cluster_id != target_cluster_id:
                        old = con.execute(
                            "SELECT label FROM session_speaker_clusters WHERE id=?", (old_cluster_id,)
                        ).fetchone()
                        old_label = str(old[0]) if old else None
                        still_members = int(con.execute(
                            "SELECT count(*) FROM session_speaker_members WHERE cluster_id=?", (old_cluster_id,)
                        ).fetchone()[0])
                        still_segments = int(con.execute(
                            "SELECT count(*) FROM segments WHERE session_id=? AND speaker_cluster=?",
                            (session_id, old_label),
                        ).fetchone()[0]) if old_label else 0
                        has_alias = int(con.execute(
                            "SELECT count(*) FROM session_speaker_aliases WHERE session_id=? AND session_speaker=?",
                            (session_id, old_label),
                        ).fetchone()[0]) if old_label else 0
                        if not still_members and not still_segments and not has_alias:
                            con.execute("DELETE FROM session_speaker_clusters WHERE id=?", (old_cluster_id,))
            elif member and len(actual) > 1:
                evidence_json = _append_member_evidence(
                    member[1],
                    {"reason": "acoustic-raw-label-split", "confidence": 0.0, "clusters": actual},
                )
                con.execute(
                    """UPDATE session_speaker_members SET confidence=0.0,evidence_json=?,updated_at=?
                       WHERE session_id=? AND raw_speaker=?""",
                    (evidence_json, now_iso(), session_id, raw_speaker),
                )

        con.commit()
        return target
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def speaker_cluster_embedding_candidates(
    path: Path,
    *,
    session_id: int,
    model: str,
    min_quality: float = 0.0,
    exclude_segment_id: int | None = None,
) -> list[dict[str, Any]]:
    """Return session-local acoustic references keyed by the segment's current Sx.

    Both unresolved observations and profile-bound embeddings are eligible here:
    global matching eligibility is deliberately irrelevant for within-session
    continuity. Human/manual cluster corrections are therefore immediately usable.
    """
    ensure_database_ready(path)
    excluded = int(exclude_segment_id) if exclude_segment_id is not None else -1
    with read_connection(path) as con:
        generation = _speaker_learning_generation_con(con)
        rows = con.execute(
            """SELECT s.speaker_cluster,o.embedding,o.audio_quality,o.source_kind,o.source_node,o.segment_id,o.created_at AS created_at
                 FROM speaker_observations o JOIN segments s ON s.id=o.segment_id
                WHERE o.session_id=? AND o.model=? AND COALESCE(o.audio_quality,0)>=?
                  AND COALESCE(o.learning_generation,0)>=? AND o.segment_id<>? AND s.speaker_cluster IS NOT NULL AND s.speaker_cluster<>''
                  AND COALESCE(s.is_duplicate,0)=0 AND COALESCE(s.is_superseded,0)=0
                UNION ALL
               SELECT s.speaker_cluster,e.embedding,e.audio_quality,e.source_kind,e.source_node,e.segment_id,e.created_at AS created_at
                 FROM speaker_embeddings e JOIN segments s ON s.id=e.segment_id
                WHERE e.session_id=? AND e.model=? AND COALESCE(e.audio_quality,0)>=?
                  AND COALESCE(e.learning_generation,0)>=? AND e.segment_id<>? AND s.speaker_cluster IS NOT NULL AND s.speaker_cluster<>''
                  AND COALESCE(s.is_duplicate,0)=0 AND COALESCE(s.is_superseded,0)=0
                ORDER BY created_at DESC""",
            (session_id, model, min_quality, generation, excluded, session_id, model, min_quality, generation, excluded),
        ).fetchall()
        return [dict(r) for r in rows]

def profile_for_session_cluster(path: Path, session_id: int, cluster: str) -> int | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute(
            "SELECT speaker_profile_id,count(*) n FROM segments WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id IS NOT NULL GROUP BY speaker_profile_id ORDER BY n DESC LIMIT 1",
            (session_id, cluster),
        ).fetchone()
        return int(row[0]) if row else None

def profile_for_raw_speaker(path: Path, session_id: int, raw_speaker: str) -> int | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute(
            "SELECT speaker_profile_id,count(*) n FROM segments WHERE session_id=? AND session_speaker=? AND speaker_profile_id IS NOT NULL GROUP BY speaker_profile_id ORDER BY n DESC LIMIT 1",
            (session_id, raw_speaker),
        ).fetchone()
        return int(row[0]) if row else None

# ---- V1.11 attachments / documents / identity suggestions ----
def create_session_attachment(path: Path, *, session_id: int, filename: str, mime_type: str | None, kind: str,
                              storage_path: str, sha256: str, size_bytes: int, extraction_status: str,
                              extracted_text: str | None, extraction_error: str | None,
                              enabled_for_llm: bool = True) -> dict[str, Any]:
    ensure_database_ready(path)
    if not get_session(path, session_id): raise KeyError("session")
    with connection(path) as con:
        row=con.execute("SELECT * FROM session_attachments WHERE session_id=? AND sha256=?",(session_id,sha256)).fetchone()
        if row: return dict(row)
        cur=con.execute("""INSERT INTO session_attachments(session_id,filename,mime_type,kind,storage_path,sha256,size_bytes,extraction_status,extracted_text,extraction_error,enabled_for_llm,created_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (session_id,filename,mime_type,kind,storage_path,sha256,size_bytes,extraction_status,extracted_text,extraction_error,1 if enabled_for_llm else 0,now_iso()))
        row=con.execute("SELECT * FROM session_attachments WHERE id=?",(cur.lastrowid,)).fetchone(); return dict(row)

def list_session_attachments(
    path: Path,
    session_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
    with_page: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_offset=max(0,int(offset))
    with read_connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError("session")
        total=int(con.execute("SELECT count(*) FROM session_attachments WHERE session_id=?",(session_id,)).fetchone()[0]) if with_page else 0
        sql="SELECT id,session_id,filename,mime_type,kind,sha256,size_bytes,extraction_status,extraction_error,enabled_for_llm,created_at FROM session_attachments WHERE session_id=? ORDER BY created_at DESC,id DESC"
        params:list[Any]=[session_id]
        if limit is not None:
            page_limit=max(1,int(limit)); sql += " LIMIT ? OFFSET ?"; params.extend([page_limit,page_offset])
        else:
            page_limit=total if with_page else 0
        items=[dict(r) for r in con.execute(sql,params)]
    if with_page:
        return {"items":items,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return items

def get_session_attachment(path: Path, attachment_id: int) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        r=con.execute("SELECT * FROM session_attachments WHERE id=?",(attachment_id,)).fetchone(); return dict(r) if r else None

def set_session_attachment_enabled(path: Path, attachment_id: int, enabled: bool) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        if not con.execute("SELECT 1 FROM session_attachments WHERE id=?",(attachment_id,)).fetchone(): raise KeyError("attachment")
        con.execute("UPDATE session_attachments SET enabled_for_llm=? WHERE id=?",(1 if enabled else 0,attachment_id))
    return get_session_attachment(path,attachment_id) or {}

def delete_session_attachment(path: Path, attachment_id: int) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        r=con.execute("SELECT * FROM session_attachments WHERE id=?",(attachment_id,)).fetchone()
        if not r: raise KeyError("attachment")
        item=dict(r); con.execute("DELETE FROM session_attachments WHERE id=?",(attachment_id,))
    return item

def enabled_attachment_context(path: Path, session_id: int, *, max_chars: int=24000) -> tuple[list[int], str]:
    ensure_database_ready(path); chunks=[]; ids=[]; used=0
    with connection(path) as con:
        rows=con.execute("SELECT id,filename,kind,extracted_text FROM session_attachments WHERE session_id=? AND enabled_for_llm=1 AND extraction_status='ready' ORDER BY created_at",(session_id,)).fetchall()
    for r in rows:
        text=str(r['extracted_text'] or '').strip()
        if not text: continue
        head=f"\n--- PJ {r['id']} [{r['kind']}] {r['filename']} ---\n"; room=max_chars-used-len(head)
        if room<=0: break
        piece=text[:room]; chunks.append(head+piece); ids.append(int(r['id'])); used += len(head)+len(piece)
    return ids,''.join(chunks)

def save_session_document(path: Path, *, session_id:int, mode:str, markdown:str, provider_name:str, model:str,
                          prompt_text:str,prompt_hash:str,source_hash:str,attachment_ids:list[int], reuse_existing: bool = True,
                          filename: str | None = None, batch_transcription_id: str | None = None,
                          variant: str = "generated") -> dict[str,Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        existing=con.execute("SELECT * FROM session_documents WHERE session_id=? AND mode=? AND source_hash=? ORDER BY id DESC LIMIT 1",(session_id,mode,source_hash)).fetchone()
        if reuse_existing and existing: return dict(existing)
        cur=con.execute("""INSERT INTO session_documents(session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,source_hash,attachment_ids_json,filename,batch_transcription_id,variant,created_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",(session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,source_hash,json.dumps(attachment_ids),filename,batch_transcription_id,str(variant or "generated"),now_iso()))
        r=con.execute("SELECT * FROM session_documents WHERE id=?",(cur.lastrowid,)).fetchone(); return dict(r)

def list_session_documents(
    path: Path,
    session_id:int,
    *,
    limit: int | None = None,
    offset: int = 0,
    with_page: bool = False,
) -> list[dict[str,Any]] | dict[str,Any]:
    ensure_database_ready(path)
    page_offset=max(0,int(offset))
    with read_connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError('session')
        total=int(con.execute("SELECT count(*) FROM session_documents WHERE session_id=?",(session_id,)).fetchone()[0]) if with_page else 0
        sql="SELECT id,session_id,mode,provider_name,model,prompt_hash,source_hash,attachment_ids_json,filename,batch_transcription_id,variant,created_at FROM session_documents WHERE session_id=? ORDER BY created_at DESC,id DESC"
        params:list[Any]=[session_id]
        if limit is not None:
            page_limit=max(1,int(limit)); sql += " LIMIT ? OFFSET ?"; params.extend([page_limit,page_offset])
        else:
            page_limit=total if with_page else 0
        rows=con.execute(sql,params).fetchall()
        out=[]
        for r in rows:
            d=dict(r); d['attachment_ids']=json.loads(d.pop('attachment_ids_json') or '[]'); out.append(d)
    if with_page:
        return {"items":out,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return out

def get_session_document(path: Path, document_id:int) -> dict[str,Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        r=con.execute("SELECT * FROM session_documents WHERE id=?",(document_id,)).fetchone()
        if not r:return None
        d=dict(r); d['attachment_ids']=json.loads(d.pop('attachment_ids_json') or '[]'); return d

def _decode_batch_row(row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    for key, default in (("config_json", {}), ("source_json", {}), ("warnings_json", []), ("bypassed_guards_json", []), ("cleanup_progress_json", {})):
        raw = item.pop(key, None)
        try:
            item[key.removesuffix("_json")] = json.loads(raw or json.dumps(default))
        except Exception:
            item[key.removesuffix("_json")] = default
    model = str(item.get("model") or "").strip()
    leaf = Path(model).name if model else ""
    if str(item.get("backend") or "") == "local_whisper":
        item["display_name"] = f"Whisper {leaf or 'local'}"
    elif model:
        item["display_name"] = leaf or model
    else:
        item["display_name"] = str(item.get("backend") or "Batch")
    return item

def list_closed_sessions_for_batch(path: Path, *, limit: int = 200) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        rows = con.execute(
            """SELECT s.* FROM sessions s
               WHERE s.status='closed'
                 AND EXISTS(
                     SELECT 1 FROM session_audio_archives a
                     WHERE a.session_id=s.id AND a.state!='deleted'
                 )
               ORDER BY COALESCE(s.ended_at,s.started_at),s.id
               LIMIT ?""",
            (max(1, int(limit)),),
        ).fetchall()
    return [dict(r) for r in rows]

def batch_has_active(path: Path, session_id: int) -> bool:
    """Return whether a session already has non-terminal batch work.

    Active work is session-scoped, independently from config/source hashes. This
    prevents auto-enqueue from creating a second logical batch after a restart or
    configuration change while an earlier job still exists.
    """
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute(
            """SELECT 1 FROM batch_transcriptions
               WHERE session_id=? AND state IN ('pending','running','cancelling')
               LIMIT 1""",
            (int(session_id),),
        ).fetchone()
    return row is not None

def recover_incomplete_batch_transcriptions(path: Path) -> dict[str, Any]:
    """Reconcile orphaned batch state after the daemon lock has been acquired.

    A process restart cannot resume an in-process STT call. Running work is moved
    back to ``pending`` *on the same batch row* and can therefore be reclaimed
    without creating a new user-visible version. A previously requested cancel is
    finalized instead of resurrecting the job. The operation is idempotent: once a
    row has left ``running``/``cancelling`` a subsequent restart does not touch it.
    """
    ensure_database_ready(path)
    now = now_iso()
    recovered: list[str] = []
    cancelled: list[str] = []
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        # Le STT et le nettoyage LLM ont deux états indépendants. Un nettoyage
        # interrompu redevient simplement pending et reprend au prochain passage.
        con.execute(
            """UPDATE batch_transcriptions
               SET cleanup_state='pending',cleanup_updated_at=?,cleanup_last_error=COALESCE(cleanup_last_error,'recovered_after_restart')
               WHERE state='completed' AND cleanup_state='running'""",
            (now,),
        )
        rows = con.execute(
            """SELECT id,state,retention_lease_id FROM batch_transcriptions
               WHERE state IN ('running','cancelling')
               ORDER BY created_at,id"""
        ).fetchall()
        for row in rows:
            batch_id = str(row["id"])
            state = str(row["state"])
            lease_id = str(row["retention_lease_id"] or "")
            if state == "cancelling":
                con.execute(
                    """UPDATE batch_transcriptions
                       SET state='cancelled',cancelled_at=COALESCE(cancelled_at,?),updated_at=?,
                           last_error=COALESCE(last_error,'cancelled_during_restart_recovery')
                       WHERE id=? AND state='cancelling'""",
                    (now, now, batch_id),
                )
                if lease_id:
                    con.execute(
                        """UPDATE session_retention_leases
                           SET state='released',released_at=?
                           WHERE id=? AND state='active'""",
                        (now, lease_id),
                    )
                cancelled.append(batch_id)
                continue
            cur = con.execute(
                """UPDATE batch_transcriptions
                   SET state='pending',updated_at=?,last_error='recovered_after_restart',
                       recovered_after_restart=1,recovery_count=COALESCE(recovery_count,0)+1,
                       recovered_at=?
                   WHERE id=? AND state='running'""",
                (now, now, batch_id),
            )
            if cur.rowcount == 1:
                recovered.append(batch_id)
    return {
        "recovered_count": len(recovered),
        "recovered_batch_ids": recovered,
        "cancelled_count": len(cancelled),
        "cancelled_batch_ids": cancelled,
    }

def create_batch_transcription(
    path: Path,
    *,
    batch_id: str,
    session_id: int,
    backend: str,
    model: str,
    language: str,
    config_hash: str,
    config: dict[str, Any],
    source_hash: str,
    source: dict[str, Any],
    retention_lease_id: str,
    retention_hours: int,
    force: bool = False,
    run_now: bool = False,
    bypassed_guards: list[str] | None = None,
) -> dict[str, Any]:
    ensure_database_ready(path)
    now_dt = datetime.now().astimezone()
    now = now_dt.isoformat(timespec="milliseconds")
    expires = (now_dt + timedelta(hours=max(1, int(retention_hours)))).isoformat(timespec="milliseconds")
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        session = con.execute("SELECT id,status FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not session:
            raise KeyError("session")
        if str(session["status"]) != "closed":
            raise ValueError("session_not_closed")
        active = con.execute(
            """SELECT * FROM batch_transcriptions
               WHERE session_id=? AND state IN ('pending','running','cancelling')
               ORDER BY created_at,id LIMIT 1""",
            (session_id,),
        ).fetchone()
        if active and not force:
            if run_now and str(active["state"]) == "pending":
                con.execute(
                    "UPDATE batch_transcriptions SET run_now=1,bypassed_guards_json=?,updated_at=? WHERE id=? AND state='pending'",
                    (json.dumps(list(bypassed_guards or []), ensure_ascii=False), now, str(active["id"])),
                )
                active = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (str(active["id"]),)).fetchone()
            item = _decode_batch_row(active) or {}
            item["reused"] = True
            lease = str(active["retention_lease_id"] or "")
            if lease and str(active["state"]) in {"pending", "running"}:
                _expire_session_retention_leases_con(con)
                con.execute(
                    "UPDATE session_retention_leases SET expires_at=?,state='active',released_at=NULL WHERE id=?",
                    (expires, lease),
                )
            return item
        if not force:
            existing = con.execute(
                """SELECT * FROM batch_transcriptions
                   WHERE session_id=? AND config_hash=? AND source_hash=? AND state='completed'
                   ORDER BY created_at DESC LIMIT 1""",
                (session_id, config_hash, source_hash),
            ).fetchone()
            if existing:
                item = _decode_batch_row(existing) or {}
                item["reused"] = True
                return item
        base_logical_key = f"{int(session_id)}:{config_hash}:{source_hash}"
        logical_key = f"{base_logical_key}:force:{batch_id}" if force else base_logical_key
        con.execute(
            """INSERT INTO batch_transcriptions(
                   id,logical_key,session_id,state,run_now,bypassed_guards_json,backend,model,language,config_hash,config_json,
                   source_hash,source_json,retention_lease_id,created_at,updated_at
               ) VALUES (?,?,?,'pending',?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                batch_id, logical_key, session_id, 1 if run_now else 0,
                json.dumps(list(bypassed_guards or []), ensure_ascii=False),
                backend, model, language, config_hash,
                json.dumps(config, ensure_ascii=False, sort_keys=True), source_hash,
                json.dumps(source, ensure_ascii=False, sort_keys=True), retention_lease_id, now, now,
            ),
        )
        _expire_session_retention_leases_con(con)
        con.execute(
            """INSERT INTO session_retention_leases(id,session_id,reason,state,created_at,expires_at)
               VALUES (?,?,?,'active',?,?)""",
            (retention_lease_id, session_id, f"batch-transcription:{batch_id}", now, expires),
        )
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
    item = _decode_batch_row(row) or {}
    item["reused"] = False
    return item

def renew_batch_retention_lease(path: Path, batch_id: str, retention_hours: int) -> None:
    ensure_database_ready(path)
    expires = (datetime.now().astimezone() + timedelta(hours=max(1, int(retention_hours)))).isoformat(timespec="milliseconds")
    with connection(path) as con:
        row = con.execute("SELECT retention_lease_id FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row or not row[0]:
            return
        _expire_session_retention_leases_con(con)
        con.execute(
            "UPDATE session_retention_leases SET expires_at=?,state='active',released_at=NULL WHERE id=?",
            (expires, str(row[0])),
        )

def release_batch_retention_lease(path: Path, batch_id: str) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute("SELECT retention_lease_id FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if row and row[0]:
            con.execute(
                "UPDATE session_retention_leases SET state='released',released_at=? WHERE id=? AND state='active'",
                (now_iso(), str(row[0])),
            )

def initialize_batch_progress(path: Path, batch_id: str, *, audio_total_seconds: float, chunk_count: int) -> dict[str, Any]:
    ensure_database_ready(path)
    return _decode_batch_row(_initialize_batch_progress(
        path, batch_id, audio_total_seconds=audio_total_seconds, chunk_count=chunk_count
    )) or {}

def list_batch_chunk_checkpoints(path: Path, batch_id: str) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    return _list_batch_chunk_checkpoints(path, batch_id)

def save_batch_chunk_checkpoint(path: Path, batch_id: str, **kwargs: Any) -> dict[str, Any]:
    ensure_database_ready(path)
    return _decode_batch_row(_save_batch_chunk_checkpoint(path, batch_id, **kwargs)) or {}

def claim_batch_transcription(path: Path, *, run_now_only: bool = False, normal_only: bool = False) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        where = "state='pending'"
        if run_now_only:
            where += " AND COALESCE(run_now,0)=1"
        elif normal_only:
            where += " AND COALESCE(run_now,0)=0"
        row = con.execute(
            f"SELECT * FROM batch_transcriptions WHERE {where} ORDER BY created_at,id LIMIT 1"
        ).fetchone()
        if not row:
            return None
        now = now_iso()
        cur = con.execute(
            """UPDATE batch_transcriptions
               SET state='running',attempts=attempts+1,started_at=COALESCE(started_at,?),updated_at=?,last_error=NULL
               WHERE id=? AND state='pending'""",
            (now, now, str(row["id"])),
        )
        if cur.rowcount != 1:
            return None
        fresh = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (str(row["id"]),)).fetchone()
    return _decode_batch_row(fresh)

def fail_or_retry_batch_transcription(path: Path, batch_id: str, *, error: str, max_attempts: int, yielded: bool = False) -> str:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute("SELECT attempts FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        attempts = int(row[0] or 0)
        state = "pending" if yielded or attempts < max(1, int(max_attempts)) else "failed"
        con.execute(
            "UPDATE batch_transcriptions SET state=?,updated_at=?,last_error=? WHERE id=?",
            (state, now_iso(), str(error)[:2000], batch_id),
        )
        return state

def complete_batch_transcription(
    path: Path,
    *,
    batch_id: str,
    segments: list[dict[str, Any]],
    markdown: str,
    filename: str,
    engine_name: str,
    warnings: list[str],
    cleanup_enabled: bool = False,
) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        con.execute("DELETE FROM batch_transcription_segments WHERE batch_transcription_id=?", (batch_id,))
        for seg in segments:
            con.execute(
                """INSERT INTO batch_transcription_segments(
                       batch_transcription_id,archive_id,started_at_ms,ended_at_ms,text,raw_speaker,
                       speaker_cluster,speaker_cluster_confidence,speaker_cluster_reason,speaker_profile_id,
                       speaker_confidence,speaker_match_method,stt_engine,source_kind,source_node
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    batch_id, seg.get("archive_id"), int(seg.get("started_at_ms") or 0), int(seg.get("ended_at_ms") or 0),
                    str(seg.get("text") or ""), seg.get("raw_speaker"), seg.get("speaker_cluster"),
                    seg.get("speaker_cluster_confidence"), seg.get("speaker_cluster_reason"), seg.get("speaker_profile_id"),
                    seg.get("speaker_confidence"), seg.get("speaker_match_method"), seg.get("stt_engine"),
                    seg.get("source_kind"), seg.get("source_node"),
                ),
            )
        prompt_hash = hashlib.sha256(b"").hexdigest()
        source_hash = str(row["source_hash"])
        cur = con.execute(
            """INSERT INTO session_documents(
                   session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,source_hash,
                   attachment_ids_json,filename,batch_transcription_id,variant,created_at
               ) VALUES (?,'batch_transcript',?,?,?,?,?,?,'[]',?,?, 'raw',?)""",
            (
                int(row["session_id"]), markdown, f"batch:{row['backend']}", engine_name, "", prompt_hash,
                source_hash, filename, batch_id, now_iso(),
            ),
        )
        document_id = int(cur.lastrowid)
        now = now_iso()
        cleanup_state = "pending" if cleanup_enabled else "disabled"
        con.execute(
            """UPDATE batch_transcriptions
               SET state='completed',markdown=?,raw_markdown=?,document_id=?,raw_document_id=?,
                   cleanup_state=?,cleanup_last_error=NULL,cleanup_next_attempt_at=NULL,cleanup_updated_at=?,cleanup_progress_json='{}',
                   warnings_json=?,updated_at=?,completed_at=?,post_documents_requested_at=COALESCE(post_documents_requested_at,?),last_error=NULL,
                   progress=1.0,audio_processed_seconds=COALESCE(audio_total_seconds,audio_processed_seconds),
                   audio_remaining_seconds=0,eta_seconds=0,current_chunk=COALESCE(chunk_count,current_chunk)
               WHERE id=?""",
            (markdown, markdown, document_id, document_id, cleanup_state, now, json.dumps(warnings, ensure_ascii=False), now, now, now, batch_id),
        )
        # Les checkpoints ne servent qu'à reprendre un batch STT interrompu. Une fois
        # les segments finaux et le document brut commités, les conserver duplique
        # massivement cluster_state_json (plusieurs Go observés en production).
        pruned = con.execute(
            "DELETE FROM batch_transcription_chunks WHERE batch_transcription_id=?",
            (batch_id,),
        ).rowcount
        fresh = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
    item = _decode_batch_row(fresh) or {}
    item["segment_count"] = len(segments)
    item["document_id"] = document_id
    item["checkpoint_rows_pruned"] = int(pruned or 0)
    return item

def prune_completed_batch_checkpoints(path: Path, *, limit: int = 25, dry_run: bool = False) -> dict[str, Any]:
    """Supprime par petit lot les checkpoints de batchs déjà finalisés.

    Le lot borné évite de créer un WAL gigantesque sur les bases historiques où
    cluster_state_json pouvait atteindre plusieurs Go.
    """
    ensure_database_ready(path)
    batch_limit = max(1, min(500, int(limit)))
    with connection(path) as con:
        rows = con.execute(
            """SELECT c.rowid,
                      COALESCE(length(c.segments_json),0)+COALESCE(length(c.warnings_json),0)+COALESCE(length(c.cluster_state_json),0) AS bytes
               FROM batch_transcription_chunks c
               JOIN batch_transcriptions b ON b.id=c.batch_transcription_id
               WHERE b.state='completed'
               ORDER BY b.completed_at,c.batch_transcription_id,c.archive_id,c.clip_start_ms
               LIMIT ?""",
            (batch_limit,),
        ).fetchall()
        rowids=[int(r["rowid"]) for r in rows]
        payload=sum(int(r["bytes"] or 0) for r in rows)
        if rowids and not dry_run:
            con.execute("BEGIN IMMEDIATE")
            con.executemany("DELETE FROM batch_transcription_chunks WHERE rowid=?", [(rid,) for rid in rowids])
        remaining = int(con.execute(
            """SELECT count(*) FROM batch_transcription_chunks c
               JOIN batch_transcriptions b ON b.id=c.batch_transcription_id
               WHERE b.state='completed'"""
        ).fetchone()[0])
    if rowids and not dry_run:
        # Chaque appel est volontairement petit. Tronquer le WAL après le commit
        # évite qu'une maintenance sur une ancienne base de plusieurs Go remplisse
        # temporairement le disque système.
        checkpoint = _connect(path)
        try:
            checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            checkpoint.close()
    return {
        "dry_run": bool(dry_run),
        "selected": len(rowids),
        "deleted": 0 if dry_run else len(rowids),
        "payload_bytes": payload,
        "completed_checkpoints_remaining": remaining,
    }


def claim_batch_cleanup(path: Path) -> dict[str, Any] | None:
    ensure_database_ready(path)
    row = _claim_batch_cleanup(path)
    return _decode_batch_row(row)

def save_batch_cleanup_progress(path: Path, batch_id: str, progress: dict[str, Any]) -> dict[str, Any]:
    ensure_database_ready(path)
    return _decode_batch_row(_save_batch_cleanup_progress(path, batch_id, progress)) or {}

def defer_batch_cleanup(path: Path, batch_id: str, *, error: str, retry_seconds: int, max_attempts: int = 0) -> dict[str, Any]:
    ensure_database_ready(path)
    return _decode_batch_row(_defer_batch_cleanup(
        path, batch_id, error=error, retry_seconds=retry_seconds, max_attempts=max_attempts
    )) or {}

def complete_batch_cleanup(path: Path, **kwargs: Any) -> dict[str, Any]:
    ensure_database_ready(path)
    return _decode_batch_row(_complete_batch_cleanup(path, **kwargs)) or {}

def list_batch_transcriptions(
    path: Path,
    session_id: int | None = None,
    *,
    limit: int = 100,
    offset: int = 0,
    with_page: bool = False,
    include_markdown: bool = True,
) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_limit=max(1,int(limit)); page_offset=max(0,int(offset))
    columns = "*" if include_markdown else "id,logical_key,session_id,state,run_now,bypassed_guards_json,cancel_requested_at,cancelled_at,recovered_after_restart,recovery_count,recovered_at,progress,audio_total_seconds,audio_processed_seconds,audio_remaining_seconds,eta_seconds,current_chunk,chunk_count,effective_rtf,processing_elapsed_seconds,backend,model,language,config_hash,config_json,source_hash,source_json,document_id,raw_document_id,cleanup_document_id,cleanup_state,cleanup_attempts,cleanup_provider,cleanup_model,cleanup_last_error,cleanup_next_attempt_at,cleanup_updated_at,cleanup_progress_json,post_documents_requested_at,retention_lease_id,attempts,warnings_json,last_error,created_at,updated_at,started_at,completed_at"
    with read_connection(path) as con:
        if session_id is None:
            total=int(con.execute("SELECT count(*) FROM batch_transcriptions").fetchone()[0]) if with_page else 0
            rows = con.execute(
                f"SELECT {columns} FROM batch_transcriptions ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (page_limit,page_offset)
            ).fetchall()
        else:
            total=int(con.execute("SELECT count(*) FROM batch_transcriptions WHERE session_id=?",(session_id,)).fetchone()[0]) if with_page else 0
            rows = con.execute(
                f"SELECT {columns} FROM batch_transcriptions WHERE session_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (session_id,page_limit,page_offset),
            ).fetchall()
    items=[_decode_batch_row(r) or {} for r in rows]
    for item in items:
        item.pop("cleanup_progress", None)
    if with_page:
        return {"items":items,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return items

def get_batch_transcription(path: Path, batch_id: str, *, include_segments: bool = False, include_cleanup_progress: bool = False) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        item = _decode_batch_row(row)
        if item is None:
            return None
        if not include_cleanup_progress:
            item.pop("cleanup_progress", None)
        if include_segments:
            segs = con.execute(
                """SELECT * FROM batch_transcription_segments
                   WHERE batch_transcription_id=? ORDER BY started_at_ms,id""",
                (batch_id,),
            ).fetchall()
            item["segments"] = [dict(r) for r in segs]
        else:
            item["segment_count"] = int(con.execute(
                "SELECT count(*) FROM batch_transcription_segments WHERE batch_transcription_id=?", (batch_id,)
            ).fetchone()[0])
    return item

def batch_has_completed(path: Path, session_id: int) -> bool:
    ensure_database_ready(path)
    with read_connection(path) as con:
        return bool(con.execute(
            "SELECT 1 FROM batch_transcriptions WHERE session_id=? AND state='completed' LIMIT 1",
            (int(session_id),),
        ).fetchone())

def request_batch_cancel(path: Path, batch_id: str, *, reason: str = "cancelled_by_user") -> dict[str, Any]:
    """Annule immédiatement un pending ou demande l'arrêt coopératif d'un running."""
    ensure_database_ready(path)
    now = now_iso()
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        state = str(row["state"])
        if state == "pending":
            con.execute(
                """UPDATE batch_transcriptions
                   SET state='cancelled',cancel_requested_at=COALESCE(cancel_requested_at,?),cancelled_at=?,completed_at=?,updated_at=?,last_error=?
                   WHERE id=? AND state='pending'""",
                (now, now, now, now, reason[:2000], batch_id),
            )
            lease_id = str(row["retention_lease_id"] or "")
            if lease_id:
                con.execute(
                    "UPDATE session_retention_leases SET state='released',released_at=? WHERE id=? AND state='active'",
                    (now, lease_id),
                )
            fresh = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
            out = _decode_batch_row(fresh) or {}
            out["cancel_requested"] = True
            out["previous_state"] = state
            return out
        if state == "running":
            con.execute(
                "UPDATE batch_transcriptions SET state='cancelling',cancel_requested_at=COALESCE(cancel_requested_at,?),updated_at=?,last_error=? WHERE id=? AND state='running'",
                (now, now, reason[:2000], batch_id),
            )
            fresh = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
            out = _decode_batch_row(fresh) or {}
            out["cancel_requested"] = True
            out["previous_state"] = state
            return out
        if state in {"cancelling", "cancelled"}:
            out = _decode_batch_row(row) or {}
            out["cancel_requested"] = True
            out["previous_state"] = state
            return out
        raise ValueError(f"batch_not_cancellable|{state}")

def finalize_batch_cancel(path: Path, batch_id: str, *, reason: str = "cancelled_by_user") -> dict[str, Any]:
    ensure_database_ready(path)
    now = now_iso()
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        if str(row["state"]) not in {"running", "cancelling"}:
            return _decode_batch_row(row) or {}
        con.execute(
            """UPDATE batch_transcriptions
               SET state='cancelled',cancel_requested_at=COALESCE(cancel_requested_at,?),cancelled_at=?,completed_at=?,updated_at=?,last_error=?
               WHERE id=? AND state IN ('running','cancelling')""",
            (now, now, now, now, reason[:2000], batch_id),
        )
        lease_id = str(row["retention_lease_id"] or "")
        if lease_id:
            con.execute(
                "UPDATE session_retention_leases SET state='released',released_at=? WHERE id=? AND state='active'",
                (now, lease_id),
            )
        fresh = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
    return _decode_batch_row(fresh) or {}

def batch_cancel_requested(path: Path, batch_id: str) -> bool:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT state,cancel_requested_at FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
    return bool(row and (str(row["state"]) in {"cancelling", "cancelled"} or row["cancel_requested_at"]))

def cancel_pending_batches_for_sessions_con(con: sqlite3.Connection, session_ids: list[int], *, reason: str) -> list[str]:
    if not session_ids:
        return []
    marks = ",".join("?" for _ in session_ids)
    rows = con.execute(
        f"SELECT id,retention_lease_id FROM batch_transcriptions WHERE session_id IN ({marks}) AND state='pending' ORDER BY created_at,id",
        [int(x) for x in session_ids],
    ).fetchall()
    now = now_iso()
    ids = [str(r["id"]) for r in rows]
    for row in rows:
        con.execute(
            """UPDATE batch_transcriptions
               SET state='cancelled',cancel_requested_at=COALESCE(cancel_requested_at,?),cancelled_at=?,completed_at=?,updated_at=?,last_error=?
               WHERE id=? AND state='pending'""",
            (now, now, now, now, reason[:2000], str(row["id"])),
        )
        lease_id = str(row["retention_lease_id"] or "")
        if lease_id:
            con.execute(
                "UPDATE session_retention_leases SET state='released',released_at=? WHERE id=? AND state='active'",
                (now, lease_id),
            )
    return ids

def delete_pending_batch_transcription(path: Path, batch_id: str) -> dict[str, Any]:
    """Supprime un job batch en attente sans toucher à la session ni aux autres versions."""
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        if str(row["state"]) != "pending":
            raise ValueError(f"batch_not_deletable|{row['state']}")
        lease_id = str(row["retention_lease_id"] or "")
        con.execute("DELETE FROM batch_transcriptions WHERE id=?", (batch_id,))
        if lease_id:
            con.execute(
                "UPDATE session_retention_leases SET state='released',released_at=? WHERE id=? AND state='active'",
                (now_iso(), lease_id),
            )
    return {"id": batch_id, "deleted": True, "previous_state": "pending"}

def set_session_title_if_untitled(path: Path, session_id: int, title: str) -> dict[str, Any]:
    """Renseigne un titre uniquement si l'utilisateur n'en a pas déjà choisi un."""
    ensure_database_ready(path)
    value = str(title or "").strip()
    if not value:
        raise ValueError("empty_title")
    with connection(path) as con:
        row = con.execute("SELECT title FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise KeyError("session")
        current = str(row[0] or "").strip()
        if current and current.casefold() != "sans titre":
            return {"session_id": session_id, "title": current, "updated": False}
        cur = con.execute(
            "UPDATE sessions SET title=? WHERE id=? AND (title IS NULL OR trim(title)='' OR lower(trim(title))='sans titre')",
            (value, session_id),
        )
        fresh = con.execute("SELECT title FROM sessions WHERE id=?", (session_id,)).fetchone()
    return {"session_id": session_id, "title": str(fresh[0] or ""), "updated": bool(cur.rowcount)}

def promote_batch_transcription(path: Path, batch_id: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Promouvoir explicitement un transcript batch en nouvelle révision live."""
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        job = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not job:
            raise KeyError("batch_transcription")
        if str(job["state"]) != "completed":
            raise ValueError(f"batch_not_completed|{job['state']}")
        session_id = int(job["session_id"])
        batch_rows = con.execute(
            "SELECT * FROM batch_transcription_segments WHERE batch_transcription_id=? ORDER BY started_at_ms,id",
            (batch_id,),
        ).fetchall()
        if not batch_rows:
            raise ValueError("batch_transcript_empty")
        active = con.execute(
            "SELECT id,revision FROM segments WHERE session_id=? AND COALESCE(is_duplicate,0)=0 AND COALESCE(is_superseded,0)=0 ORDER BY id",
            (session_id,),
        ).fetchall()
        revision = max([int(r["revision"] or 0) for r in active] + [0]) + 1
        plan = {
            "batch_id": batch_id, "session_id": session_id, "strategy": "revision",
            "superseded_segment_count": len(active), "new_segment_count": len(batch_rows),
            "revision": revision, "dry_run": bool(dry_run),
        }
        if dry_run:
            con.rollback()
            return plan
        if active:
            ids = [int(r["id"]) for r in active]
            marks = ",".join("?" for _ in ids)
            con.execute(f"UPDATE segments SET is_superseded=1,revision=revision+1 WHERE id IN ({marks})", ids)
        created: list[int] = []
        tag = str(batch_id)[:8]
        for seg in batch_rows:
            raw = str(seg["raw_speaker"] or seg["speaker_cluster"] or "").strip()
            session_speaker = f"batch_{tag}:{raw}" if raw else None
            cur = con.execute(
                """INSERT INTO segments(
                       session_id,started_at_ms,ended_at_ms,source_kind,source_node,raw_text,final_text,stt_engine,
                       session_speaker,speaker_profile_id,speaker_confidence,revision,created_at,source_audio_archive_id,
                       speaker_cluster,speaker_cluster_confidence,speaker_cluster_reason,speaker_match_method,is_superseded,is_duplicate
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,0)""",
                (
                    session_id, int(seg["started_at_ms"]), int(seg["ended_at_ms"]),
                    str(seg["source_kind"] or "retained-audio"), str(seg["source_node"] or "retained-audio"),
                    str(seg["text"] or ""), str(seg["text"] or ""), str(seg["stt_engine"] or job["model"] or "batch"),
                    session_speaker, seg["speaker_profile_id"], seg["speaker_confidence"], revision, now_iso(), seg["archive_id"],
                    seg["speaker_cluster"], seg["speaker_cluster_confidence"], "batch-promotion", seg["speaker_match_method"],
                ),
            )
            created.append(int(cur.lastrowid))
        con.execute(
            "INSERT INTO session_events(session_id,event_type,detail_json,occurred_at) VALUES (?,?,?,?)",
            (session_id, "transcript_changed", json.dumps({"reason":"batch-promotion","batch_id":batch_id,"revision":revision,"created_segment_ids":created}, ensure_ascii=False), now_iso()),
        )
    return {**plan, "dry_run": False, "created_segment_ids": created, "promoted": True}

def batch_pressure(path: Path) -> dict[str, int]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        open_sessions = int(con.execute("SELECT count(*) FROM sessions WHERE status='open'").fetchone()[0])
        processing = int(con.execute(
            "SELECT count(*) FROM processing_jobs WHERE state IN ('pending','running')"
        ).fetchone()[0])
        rows = con.execute("SELECT state,count(*) n FROM batch_transcriptions GROUP BY state").fetchall()
    states = {str(r["state"]): int(r["n"]) for r in rows}
    return {
        "open_sessions": open_sessions,
        "processing_jobs": processing,
        "batch_pending": states.get("pending", 0),
        "batch_running": states.get("running", 0),
        "batch_completed": states.get("completed", 0),
        "batch_failed": states.get("failed", 0),
        "batch_cancelling": states.get("cancelling", 0),
        "batch_cancelled": states.get("cancelled", 0),
    }

def replace_identity_suggestions(path: Path, *, session_id:int, source_hash:str, provider_name:str,model:str,prompt_version:str,items:list[dict[str,Any]]) -> list[dict[str,Any]]:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("DELETE FROM speaker_identity_suggestions WHERE session_id=?",(session_id,))
        for item in items:
            con.execute("""INSERT INTO speaker_identity_suggestions(session_id,speaker_cluster,candidate_profile_id,text_score,acoustic_score,combined_score,reasons_json,evidence_json,provider_name,model,prompt_version,source_hash,created_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",(session_id,item['speaker_cluster'],item.get('candidate_profile_id'),item.get('text_score',0),item.get('acoustic_score'),item.get('combined_score',0),json.dumps(item.get('reasons',[]),ensure_ascii=False),json.dumps(item.get('evidence',[]),ensure_ascii=False),provider_name,model,prompt_version,source_hash,now_iso()))
    return list_identity_suggestions(path,session_id)

def list_identity_suggestions(path: Path, session_id:int) -> list[dict[str,Any]]:
    ensure_database_ready(path)
    if not get_session(path,session_id): raise KeyError('session')
    with connection(path) as con:
        rows=con.execute("""SELECT s.*,p.display_name AS candidate_display_name FROM speaker_identity_suggestions s
                            LEFT JOIN speaker_profiles p ON p.id=s.candidate_profile_id WHERE s.session_id=? ORDER BY s.speaker_cluster,s.combined_score DESC""",(session_id,)).fetchall()
        out=[]
        for r in rows:
            d=dict(r); d['reasons']=json.loads(d.pop('reasons_json') or '[]'); d['evidence']=json.loads(d.pop('evidence_json') or '[]'); out.append(d)
        return out

def cluster_profile_human_confirmed(path: Path, session_id:int, speaker_cluster:str, profile_id:int) -> bool:
    ensure_database_ready(path)
    with connection(path) as con:
        row=con.execute("SELECT 1 FROM segments WHERE session_id=? AND speaker_cluster=? AND speaker_profile_id=? AND speaker_match_method='user-confirmed' LIMIT 1",(session_id,speaker_cluster,profile_id)).fetchone()
        return bool(row)

def create_session_command(path: Path, *, command_id: str, title: str | None, replace_active: bool) -> dict[str, Any]:
    ensure_database_ready(path)
    payload = {"title": title, "replace_active": bool(replace_active)}
    with connection(path) as con:
        con.execute("INSERT INTO session_commands(id,action,state,payload_json,created_at) VALUES (?,'create','requested',?,?)", (command_id, json.dumps(payload, ensure_ascii=False), now_iso()))
    return {"id": command_id, "state": "requested", **payload}

def _expire_session_retention_leases_con(con: sqlite3.Connection) -> None:
    now_utc = datetime.now(timezone.utc)
    rows = con.execute(
        "SELECT id,expires_at FROM session_retention_leases WHERE state='active'"
    ).fetchall()
    for row in rows:
        if _timestamp_due(row["expires_at"], now_utc=now_utc):
            con.execute(
                "UPDATE session_retention_leases SET state='expired',released_at=? WHERE id=? AND state='active'",
                (now_iso(), row["id"]),
            )

def active_session_retention_protections(path: Path, session_id: int | None = None) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with connection(path) as con:
        _expire_session_retention_leases_con(con)
        if session_id is None:
            rows = con.execute(
                "SELECT * FROM session_retention_leases WHERE state='active' ORDER BY created_at"
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM session_retention_leases WHERE state='active' AND session_id=? ORDER BY created_at",
                (session_id,),
            ).fetchall()
    return [dict(r) for r in rows]

def release_session_retention_lease(path: Path, lease_id: str) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute(
            "UPDATE session_retention_leases SET state='released',released_at=? WHERE id=? AND state='active'",
            (now_iso(), lease_id),
        )

def create_continue_session_command(
    path: Path,
    *,
    command_id: str,
    session_id: int,
    replace_active: bool,
    retention_lease_id: str,
    lease_seconds: int = 15,
) -> dict[str, Any]:
    """Valide l'éligibilité DB et protège l'audio pendant l'ACK daemon."""
    from datetime import timedelta
    ensure_database_ready(path)
    now_dt = datetime.now().astimezone()
    expires = (now_dt + timedelta(seconds=max(5, int(lease_seconds)))).isoformat(timespec="milliseconds")
    now = now_dt.isoformat(timespec="milliseconds")
    payload = {
        "session_id": int(session_id),
        "replace_active": bool(replace_active),
        "retention_lease_id": str(retention_lease_id),
    }
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        session = con.execute("SELECT id,origin,status FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not session:
            raise KeyError("session")
        if str(session["status"]) != "closed":
            raise ValueError("session_not_closed")
        if str(session["origin"]) != "live_capture":
            raise ValueError("session_origin_not_continuable")
        has_archive = con.execute(
            "SELECT 1 FROM session_audio_archives WHERE session_id=? AND state!='deleted' LIMIT 1",
            (session_id,),
        ).fetchone()
        if not has_archive:
            raise ValueError("session_audio_unavailable")
        incompatible = int(con.execute(
            """SELECT count(*) FROM processing_jobs
               WHERE session_id=? AND state IN ('pending','running')
                 AND job_type IN ('audio_reprocess','stt_comparison')""",
            (session_id,),
        ).fetchone()[0])
        preview = int(con.execute(
            """SELECT count(*) FROM capture_exclusion_leases
               WHERE session_id=? AND state IN ('requested','active','releasing')""",
            (session_id,),
        ).fetchone()[0])
        requested = int(con.execute(
            """SELECT count(*) FROM session_commands
               WHERE state IN ('requested','processing') AND json_extract(payload_json,'$.session_id')=?""",
            (session_id,),
        ).fetchone()[0])
        if incompatible or preview or requested:
            raise ValueError("session_busy")
        _expire_session_retention_leases_con(con)
        con.execute(
            """INSERT INTO session_retention_leases(id,session_id,reason,state,created_at,expires_at)
               VALUES (?,?,?,'active',?,?)""",
            (retention_lease_id, session_id, "continue-transition", now, expires),
        )
        con.execute(
            """INSERT INTO session_commands(id,action,state,payload_json,created_at)
               VALUES (?,'continue','requested',?,?)""",
            (command_id, json.dumps(payload, ensure_ascii=False), now),
        )
    return {"id": command_id, "action": "continue", "state": "requested", **payload}

def continue_session_transition(
    path: Path,
    *,
    session_id: int,
    replaced_session_id: int | None,
    continued_at: str,
) -> dict[str, Any]:
    """Ferme l'éventuelle session active et réouvre la cible atomiquement."""
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        target = con.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not target:
            raise KeyError("session")
        if str(target["status"]) != "closed":
            raise ValueError("session_not_closed")
        if str(target["origin"]) != "live_capture":
            raise ValueError("session_origin_not_continuable")
        previous_ended_at = target["ended_at"]

        open_rows = con.execute(
            "SELECT id FROM sessions WHERE status='open' AND id<>? ORDER BY id",
            (session_id,),
        ).fetchall()
        open_ids = [int(r[0]) for r in open_rows]
        if open_ids:
            if replaced_session_id is None or open_ids != [int(replaced_session_id)]:
                raise ValueError("active_session_conflict")

        if replaced_session_id is not None:
            if int(replaced_session_id) == int(session_id):
                raise ValueError("session_not_closed")
            current = con.execute(
                "SELECT id,status FROM sessions WHERE id=?", (replaced_session_id,)
            ).fetchone()
            if current and str(current["status"]) == "open":
                con.execute(
                    "UPDATE sessions SET ended_at=?,status='closed' WHERE id=? AND status='open'",
                    (continued_at, replaced_session_id),
                )

        con.execute(
            "UPDATE sessions SET status='open',ended_at=NULL WHERE id=? AND status='closed'",
            (session_id,),
        )
        if con.execute("SELECT changes()").fetchone()[0] != 1:
            raise ValueError("session_not_closed")
        con.execute(
            """INSERT INTO session_events(session_id,stream_id,event_type,occurred_at,detail_json)
               VALUES (?,NULL,'session_continued',?,?)""",
            (
                session_id,
                continued_at,
                json.dumps(
                    {
                        "previous_ended_at": previous_ended_at,
                        "replaced_session_id": replaced_session_id,
                    },
                    ensure_ascii=False,
                ),
            ),
        )
    return {
        "id": int(session_id),
        "origin": "live_capture",
        "status": "open",
        "title": target["title"],
        "started_at": target["started_at"],
        "ended_at": None,
        "continued_at": continued_at,
        "previous_ended_at": previous_ended_at,
        "replaced_session_id": replaced_session_id,
    }

def get_session_command(path: Path, command_id: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row = con.execute("SELECT * FROM session_commands WHERE id=?", (command_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    for k in ("payload_json", "result_json"):
        try:
            d[k[:-5]] = json.loads(d.pop(k) or "{}")
        except Exception:
            d[k[:-5]] = {}
    return d

def requested_session_commands(path: Path) -> list[dict[str, Any]]:
    """Réclame atomiquement les commandes afin qu'un seul daemon les exécute."""
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute("SELECT * FROM session_commands WHERE state='requested' ORDER BY created_at").fetchall()
        ids = [str(r["id"]) for r in rows]
        for cid in ids:
            con.execute("UPDATE session_commands SET state='processing' WHERE id=? AND state='requested'", (cid,))
    out = []
    for r in rows:
        d = dict(r)
        d["state"] = "processing"
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
        out.append(d)
    return out

def complete_session_command(path: Path, command_id: str, *, result: dict[str, Any] | None = None, error: str | None = None) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute(
            "UPDATE session_commands SET state=?,result_json=?,completed_at=?,last_error=? WHERE id=? AND state IN ('requested','processing')",
            ("failed" if error else "completed", json.dumps(result or {}, ensure_ascii=False), now_iso(), error, command_id),
        )

def add_speaker_observation(path: Path, *, session_id: int, segment_id: int, speaker_cluster: str | None, raw_speaker: str | None, embedding: bytes, model: str, quality: float, source_kind: str | None, source_node: str | None, duration_seconds: float | None, proposed_profile_id: int | None = None, proposed_score: float | None = None) -> int:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute("""INSERT INTO speaker_observations(session_id,segment_id,speaker_cluster,raw_speaker,embedding,model,audio_quality,source_kind,source_node,duration_seconds,proposed_profile_id,proposed_score,created_at,learning_generation) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (session_id, segment_id, speaker_cluster, raw_speaker, embedding, model, quality, source_kind, source_node, duration_seconds, proposed_profile_id, proposed_score, now_iso(), _speaker_learning_generation_con(con)))
        return int(cur.lastrowid)

def promote_speaker_observations(path: Path, *, session_id: int, speaker_cluster: str, profile_id: int) -> int:
    ensure_database_ready(path)
    count = 0
    with connection(path) as con:
        rows = con.execute("SELECT * FROM speaker_observations WHERE session_id=? AND speaker_cluster=? AND COALESCE(matching_eligible,1)=1 ORDER BY id", (session_id, speaker_cluster)).fetchall()
        for r in rows:
            con.execute("""INSERT INTO speaker_embeddings(speaker_profile_id,embedding,model,audio_quality,source_kind,created_at,segment_id,session_id,raw_speaker,duration_seconds,source_node,matching_eligible,learning_generation) VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)""", (profile_id, r['embedding'], r['model'], r['audio_quality'], r['source_kind'], now_iso(), r['segment_id'], r['session_id'], r['raw_speaker'], r['duration_seconds'], r['source_node'], int(r['learning_generation'] or _speaker_learning_generation_con(con))))
            count += 1
        con.execute("DELETE FROM speaker_observations WHERE session_id=? AND speaker_cluster=? AND COALESCE(matching_eligible,1)=1", (session_id, speaker_cluster))
    return count

def delete_session_business(path: Path, session_id: int) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        sess = con.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not sess:
            raise KeyError("session")
        if str(sess["status"]) == "open":
            raise ValueError("active_session_conflict")
        running = int(con.execute("SELECT count(*) FROM processing_jobs WHERE session_id=? AND state='running'", (session_id,)).fetchone()[0])
        preview = int(con.execute("SELECT count(*) FROM capture_exclusion_leases WHERE session_id=? AND state IN ('requested','active','releasing')", (session_id,)).fetchone()[0])
        if running or preview:
            raise ValueError("session_busy")
        counts = {}
        for table in ("segments", "processing_jobs", "stt_comparison_jobs", "speaker_audio_samples", "session_attachments", "session_documents", "speaker_identity_suggestions", "session_audio_archives"):
            counts[table] = int(con.execute(f"SELECT count(*) FROM {table} WHERE session_id=?", (session_id,)).fetchone()[0])
        sample_paths = [str(r[0]) for r in con.execute("SELECT audio_path FROM speaker_audio_samples WHERE session_id=?", (session_id,))]
        attachment_paths = [str(r[0]) for r in con.execute("SELECT storage_path FROM session_attachments WHERE session_id=?", (session_id,))]
        retained_audio_paths = [str(r[0]) for r in con.execute("SELECT audio_path FROM session_audio_archives WHERE session_id=? AND state!='deleted'", (session_id,))]
        spool_paths = []
        for r in con.execute("SELECT payload_json FROM processing_jobs WHERE session_id=?", (session_id,)):
            try:
                ap = json.loads(r[0] or "{}").get("audio_path")
                if ap:
                    spool_paths.append(str(ap))
            except Exception:
                pass
        preserved = []
        emb_rows = con.execute("""SELECT e.id,e.speaker_profile_id,p.status,p.display_name FROM speaker_embeddings e JOIN speaker_profiles p ON p.id=e.speaker_profile_id WHERE e.session_id=?""", (session_id,)).fetchall()
        for e in emb_rows:
            if str(e["status"]) == "confirmed" or e["display_name"]:
                con.execute("UPDATE speaker_embeddings SET session_id=NULL,segment_id=NULL,raw_speaker=NULL WHERE id=?", (e["id"],))
                preserved.append(int(e["id"]))
            else:
                con.execute("DELETE FROM speaker_embeddings WHERE id=?", (e["id"],))
        ops = []
        for r in con.execute("SELECT id,payload_json FROM speaker_operations WHERE status='active'").fetchall():
            try:
                payload = json.loads(r["payload_json"] or "{}")
            except Exception:
                payload = {}
            if int(payload.get("session_id") or -1) == session_id:
                con.execute("UPDATE speaker_operations SET invalidated_reason='session_deleted' WHERE id=?", (r["id"],))
                ops.append(str(r["id"]))
        con.execute("DELETE FROM sessions WHERE id=?", (session_id,))
    deleted_files = 0
    for raw in sample_paths + attachment_paths + spool_paths + retained_audio_paths:
        try:
            Path(raw).unlink(missing_ok=True)
            deleted_files += 1
        except OSError:
            pass
    return {"session_id": session_id, "deleted": True, "deleted_objects": counts, "deleted_files": deleted_files, "preserved_embedding_ids": preserved, "invalidated_speaker_operations": ops}

def assign_segment_speaker_unresolved(path: Path, segment_id: int, confidence: float, method: str) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("UPDATE segments SET speaker_profile_id=NULL,speaker_confidence=?,speaker_match_method=? WHERE id=?", (confidence, method, segment_id))

# ---- V1.15 retained session audio ----
def create_session_audio_archive(path: Path, *, session_id: int, stream_id: int | None, source_kind: str | None, source_node: str | None, audio_path: str, started_at: str) -> int:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute("""INSERT INTO session_audio_archives(session_id,stream_id,source_kind,source_node,audio_path,started_at,created_at) VALUES (?,?,?,?,?,?,?)""", (session_id, stream_id, source_kind, source_node, audio_path, started_at, now_iso()))
        return int(cur.lastrowid)

def update_session_audio_archive(path: Path, archive_id: int, *, ended_at: str | None = None, duration_ms: int | None = None, size_bytes: int | None = None, state: str | None = None, audio_path: str | None = None) -> None:
    ensure_database_ready(path)
    fields: list[str] = []
    vals: list[Any] = []
    for name, value in (("ended_at", ended_at), ("duration_ms", duration_ms), ("size_bytes", size_bytes), ("state", state), ("audio_path", audio_path)):
        if value is not None:
            fields.append(f"{name}=?")
            vals.append(value)
    if not fields:
        return
    vals.append(archive_id)
    with connection(path) as con:
        con.execute(f"UPDATE session_audio_archives SET {','.join(fields)} WHERE id=?", vals)

def list_session_audio_archives(path: Path, session_id: int) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        rows = con.execute("SELECT * FROM session_audio_archives WHERE session_id=? AND state!='deleted' ORDER BY started_at,id", (session_id,)).fetchall()
        return [dict(r) for r in rows]

def get_session_audio_archive(path: Path, archive_id: int) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT * FROM session_audio_archives WHERE id=?", (archive_id,)).fetchone()
        return dict(row) if row else None

def set_session_keep_audio(path: Path, session_id: int, keep: bool) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone():
            raise KeyError("session")
        con.execute("UPDATE sessions SET keep_audio=? WHERE id=?", (1 if keep else 0, session_id))
        row = con.execute("SELECT id,keep_audio,status,started_at,ended_at FROM sessions WHERE id=?", (session_id,)).fetchone()
        return dict(row)

def retained_audio_usage(path: Path) -> dict[str, Any]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT count(*),COALESCE(sum(size_bytes),0),COALESCE(sum(duration_ms),0) FROM session_audio_archives WHERE state!='deleted'").fetchone()
        sessions = int(con.execute("SELECT count(DISTINCT session_id) FROM session_audio_archives WHERE state!='deleted'").fetchone()[0])
        return {"archives": int(row[0]), "bytes": int(row[1]), "duration_ms": int(row[2]), "sessions": sessions}

def delete_audio_archive_record(path: Path, archive_id: int) -> None:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("UPDATE session_audio_archives SET state='deleted' WHERE id=?", (archive_id,))

# ---- V1.18 provider quota snapshots ----
def upsert_provider_quota_snapshot(path: Path, *, provider_name: str, service: str, unit: str,
                                   used: float | None, quota_limit: float | None, remaining: float | None,
                                   resets_at: str | None, status: str, source: str = "response_headers",
                                   detail: dict[str, Any] | None = None) -> dict[str, Any]:
    ensure_database_ready(path)
    observed = now_iso()
    with connection(path) as con:
        con.execute("""INSERT INTO provider_quota_snapshots(provider_name,service,unit,used,quota_limit,remaining,resets_at,status,source,observed_at,detail_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(provider_name,service,unit) DO UPDATE SET
                         used=excluded.used,quota_limit=excluded.quota_limit,remaining=excluded.remaining,resets_at=excluded.resets_at,
                         status=excluded.status,source=excluded.source,observed_at=excluded.observed_at,detail_json=excluded.detail_json""",
                    (provider_name,service,unit,used,quota_limit,remaining,resets_at,status,source,observed,json.dumps(detail or {},ensure_ascii=False)))
    return get_provider_quota_snapshot(path, provider_name, service, unit) or {}

def get_provider_quota_snapshot(path: Path, provider_name: str, service: str, unit: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row=con.execute("SELECT * FROM provider_quota_snapshots WHERE provider_name=? AND service=? AND unit=?",(provider_name,service,unit)).fetchone()
    if not row: return None
    item=dict(row); item["limit"]=item.pop("quota_limit")
    try: item["detail"]=json.loads(item.pop("detail_json") or "{}")
    except Exception: item["detail"]={}
    return item

def list_provider_quota_snapshots(path: Path) -> list[dict[str, Any]]:
    ensure_database_ready(path)
    with read_connection(path) as con:
        rows=con.execute("SELECT * FROM provider_quota_snapshots ORDER BY provider_name,service,unit").fetchall()
    out=[]
    for row in rows:
        item=dict(row); item["limit"]=item.pop("quota_limit")
        try: item["detail"]=json.loads(item.pop("detail_json") or "{}")
        except Exception: item["detail"]={}
        out.append(item)
    return out

# ---- V1.18 retained-audio reprocessing jobs ----
def create_audio_reprocess_job(path: Path, *, job_id: str, session_id: int, request: dict[str, Any], idempotency_key: str | None = None) -> dict[str, Any]:
    ensure_database_ready(path)
    now=now_iso()
    with connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError("session")
        if idempotency_key:
            existing=con.execute("SELECT id FROM audio_reprocess_jobs WHERE session_id=? AND idempotency_key=?",(session_id,idempotency_key)).fetchone()
            if existing: return get_audio_reprocess_job(path,str(existing[0])) or {}
        cur=con.execute("INSERT INTO processing_jobs(session_id,job_type,state,attempts,created_at,updated_at,payload_json) VALUES (?,?,?,?,?,?,?)",
                        (session_id,"audio_reprocess","pending",0,now,now,json.dumps({"reprocess_job_id":job_id},ensure_ascii=False)))
        processing_job_id=int(cur.lastrowid)
        con.execute("""INSERT INTO audio_reprocess_jobs(id,session_id,processing_job_id,state,progress,idempotency_key,request_json,result_json,created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (job_id,session_id,processing_job_id,"pending",0.0,idempotency_key,json.dumps(request,ensure_ascii=False),"{}",now,now))
    return get_audio_reprocess_job(path,job_id) or {}

def get_audio_reprocess_job(path: Path, job_id: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with connection(path) as con:
        row=con.execute("SELECT * FROM audio_reprocess_jobs WHERE id=?",(job_id,)).fetchone()
    if not row: return None
    item=dict(row)
    for src,dst,default in (("request_json","request",{}),("result_json","result",{})):
        try: item[dst]=json.loads(item.pop(src) or "{}")
        except Exception: item[dst]=default
    item["progress"]=float(item.get("progress") or 0.0)
    return item

def list_audio_reprocess_jobs(
    path: Path,
    session_id: int,
    *,
    limit: int = 50,
    offset: int = 0,
    with_page: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_limit=max(1,int(limit)); page_offset=max(0,int(offset))
    with read_connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError("session")
        total=int(con.execute("SELECT count(*) FROM audio_reprocess_jobs WHERE session_id=?",(session_id,)).fetchone()[0]) if with_page else 0
        ids=[str(r[0]) for r in con.execute("SELECT id FROM audio_reprocess_jobs WHERE session_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",(session_id,page_limit,page_offset)).fetchall()]
    items=[x for x in (get_audio_reprocess_job(path,i) for i in ids) if x]
    if with_page:
        return {"items":items,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return items

def update_audio_reprocess_job(path: Path, job_id: str, *, state: str | None = None, progress: float | None = None,
                               result: dict[str, Any] | None = None, last_error: str | None = None, completed: bool = False) -> dict[str, Any]:
    ensure_database_ready(path)
    fields=["updated_at=?"]; vals: list[Any]=[now_iso()]
    if state is not None: fields.append("state=?"); vals.append(state)
    if progress is not None: fields.append("progress=?"); vals.append(max(0.0,min(1.0,float(progress))))
    if result is not None: fields.append("result_json=?"); vals.append(json.dumps(result,ensure_ascii=False))
    if last_error is not None: fields.append("last_error=?"); vals.append(str(last_error)[:4000])
    if completed: fields.append("completed_at=?"); vals.append(now_iso())
    vals.append(job_id)
    with connection(path) as con: con.execute(f"UPDATE audio_reprocess_jobs SET {','.join(fields)} WHERE id=?",vals)
    return get_audio_reprocess_job(path,job_id) or {}

def _normalized_audio_reprocess_cancel_result(row: Any, job_id: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
    """Construit un résultat terminal contractuel, même si le job est annulé avant tout traitement."""
    merged: dict[str, Any] = dict(result or {})
    try:
        request = json.loads(row["request_json"] or "{}")
    except Exception:
        request = {}
    merged.setdefault("job_id", str(job_id))
    merged.setdefault("session_id", int(row["session_id"]))
    merged.setdefault("processing", str(request.get("processing") or "full"))
    merged.setdefault("strategy", str(request.get("strategy") or "append"))
    merged.setdefault("archive_ids", [int(x) for x in (request.get("archive_ids") or [])])
    merged.setdefault("created_segment_ids", [])
    merged.setdefault("duplicate_segment_ids", [])
    merged.setdefault("superseded_segment_ids", [])
    merged.setdefault("updated_segment_ids", [])
    warnings = list(merged.get("warnings") or [])
    if "job_cancelled_by_user" not in warnings:
        warnings.append("job_cancelled_by_user")
    merged["warnings"] = warnings
    merged.setdefault("provenance", {"source": "retained-session-audio", "job_id": str(job_id)})
    return merged

def mark_audio_reprocess_running(path: Path, job_id: str) -> dict[str, Any]:
    ensure_database_ready(path)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT state FROM audio_reprocess_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("audio_reprocess_job")
        if str(row["state"]) == "pending":
            con.execute(
                "UPDATE audio_reprocess_jobs SET state='running',progress=max(progress,0.01),updated_at=? WHERE id=? AND state='pending'",
                (now_iso(), job_id),
            )
    return get_audio_reprocess_job(path, job_id) or {}

def request_audio_reprocess_cancel(path: Path, job_id: str) -> dict[str, Any]:
    """Demande une annulation coopérative, de façon atomique et idempotente."""
    ensure_database_ready(path)
    now = now_iso()
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM audio_reprocess_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("audio_reprocess_job")
        state = str(row["state"])
        if state in {"completed", "failed"}:
            raise ValueError(f"audio_reprocess_job_not_cancellable|{state}")
        if state == "cancelled":
            return get_audio_reprocess_job(path, job_id) or {}

        processing_state = None
        if row["processing_job_id"] is not None:
            prow = con.execute(
                "SELECT state FROM processing_jobs WHERE id=?", (row["processing_job_id"],)
            ).fetchone()
            processing_state = str(prow[0]) if prow else None

        if state == "pending" and processing_state != "running":
            try:
                result = json.loads(row["result_json"] or "{}")
            except Exception:
                result = {}
            result = _normalized_audio_reprocess_cancel_result(row, str(row["id"]), result)
            con.execute(
                """UPDATE audio_reprocess_jobs
                   SET state='cancelled',cancel_requested_at=COALESCE(cancel_requested_at,?),
                       cancelled_at=?,completed_at=?,updated_at=?,result_json=?
                   WHERE id=?""",
                (now, now, now, now, json.dumps(result, ensure_ascii=False), job_id),
            )
            if row["processing_job_id"] is not None:
                con.execute(
                    """UPDATE processing_jobs SET state='cancelled',updated_at=?,last_error='cancelled by user'
                       WHERE id=? AND state='pending'""",
                    (now, row["processing_job_id"]),
                )
        else:
            con.execute(
                """UPDATE audio_reprocess_jobs
                   SET state='cancelling',cancel_requested_at=COALESCE(cancel_requested_at,?),updated_at=?
                   WHERE id=? AND state IN ('pending','running','cancelling')""",
                (now, now, job_id),
            )
    return get_audio_reprocess_job(path, job_id) or {}

def audio_reprocess_cancel_requested(path: Path, job_id: str) -> bool:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute(
            "SELECT state,cancel_requested_at FROM audio_reprocess_jobs WHERE id=?", (job_id,)
        ).fetchone()
    return bool(row and (str(row["state"]) in {"cancelling", "cancelled"} or row["cancel_requested_at"]))

def finalize_audio_reprocess_cancel(
    path: Path,
    job_id: str,
    *,
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Passe le job à cancelled après un point sûr et synchronise processing_jobs."""
    ensure_database_ready(path)
    now = now_iso()
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM audio_reprocess_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("audio_reprocess_job")
        if str(row["state"]) == "cancelled":
            return get_audio_reprocess_job(path, job_id) or {}
        if str(row["state"]) in {"completed", "failed"}:
            raise ValueError(f"audio_reprocess_job_not_cancellable|{row['state']}")
        if result is None:
            try:
                merged = json.loads(row["result_json"] or "{}")
            except Exception:
                merged = {}
        else:
            merged = dict(result)
        merged = _normalized_audio_reprocess_cancel_result(row, job_id, merged)
        con.execute(
            """UPDATE audio_reprocess_jobs
               SET state='cancelled',cancel_requested_at=COALESCE(cancel_requested_at,?),
                   cancelled_at=?,completed_at=?,updated_at=?,result_json=?
               WHERE id=?""",
            (now, now, now, now, json.dumps(merged, ensure_ascii=False), job_id),
        )
        if row["processing_job_id"] is not None:
            con.execute(
                """UPDATE processing_jobs SET state='cancelled',updated_at=?,last_error='cancelled by user'
                   WHERE id=? AND state IN ('pending','running')""",
                (now, row["processing_job_id"]),
            )
    return get_audio_reprocess_job(path, job_id) or {}

def active_reprocess_archive_ids(path: Path) -> set[int]:
    ensure_database_ready(path); out:set[int]=set()
    with connection(path) as con:
        rows=con.execute("SELECT request_json FROM audio_reprocess_jobs WHERE state IN ('pending','running','cancelling')").fetchall()
    for row in rows:
        try: req=json.loads(row[0] or "{}")
        except Exception: continue
        for value in req.get("archive_ids") or []:
            try: out.add(int(value))
            except (TypeError,ValueError): pass
    return out

# ---- V1.20 STT comparison jobs ----
def create_stt_comparison_job(path: Path, *, job_id: str, session_id: int | None, request: dict[str, Any]) -> dict[str, Any]:
    ensure_database_ready(path)
    now = now_iso()
    with connection(path) as con:
        if session_id is not None and not con.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone():
            raise KeyError("session")
        cur = con.execute(
            "INSERT INTO processing_jobs(session_id,job_type,state,attempts,created_at,updated_at,payload_json) VALUES (?,?,?,?,?,?,?)",
            (session_id, "stt_comparison", "pending", 0, now, now, json.dumps({"comparison_job_id": job_id}, ensure_ascii=False)),
        )
        processing_job_id = int(cur.lastrowid)
        con.execute(
            """INSERT INTO stt_comparison_jobs(id,session_id,processing_job_id,state,progress,request_json,result_json,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (job_id, session_id, processing_job_id, "pending", 0.0, json.dumps(request, ensure_ascii=False), "{}", now, now),
        )
    return get_stt_comparison_job(path, job_id) or {}

def get_stt_comparison_job(path: Path, job_id: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        row = con.execute("SELECT * FROM stt_comparison_jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    for src, dst in (("request_json", "request"), ("result_json", "result")):
        try:
            item[dst] = json.loads(item.pop(src) or "{}")
        except Exception:
            item[dst] = {}
    item["progress"] = float(item.get("progress") or 0.0)
    return item

def list_stt_comparison_jobs(
    path: Path,
    session_id: int,
    *,
    limit: int = 50,
    offset: int = 0,
    with_page: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    ensure_database_ready(path)
    page_limit=max(1,int(limit)); page_offset=max(0,int(offset))
    with read_connection(path) as con:
        if not con.execute("SELECT 1 FROM sessions WHERE id=?",(session_id,)).fetchone(): raise KeyError("session")
        total=int(con.execute("SELECT count(*) FROM stt_comparison_jobs WHERE session_id=?",(session_id,)).fetchone()[0]) if with_page else 0
        ids = [str(r[0]) for r in con.execute(
            "SELECT id FROM stt_comparison_jobs WHERE session_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (session_id,page_limit,page_offset)
        ).fetchall()]
    items=[x for x in (get_stt_comparison_job(path, i) for i in ids) if x]
    if with_page:
        return {"items":items,"page":{"limit":page_limit,"offset":page_offset,"total":total}}
    return items

def update_stt_comparison_job(path: Path, job_id: str, *, state: str | None = None, progress: float | None = None,
                              result: dict[str, Any] | None = None, last_error: str | None = None,
                              completed: bool = False) -> dict[str, Any]:
    ensure_database_ready(path)
    fields = ["updated_at=?"]
    vals: list[Any] = [now_iso()]
    if state is not None:
        fields.append("state=?"); vals.append(state)
    if progress is not None:
        fields.append("progress=?"); vals.append(max(0.0, min(1.0, float(progress))))
    if result is not None:
        fields.append("result_json=?"); vals.append(json.dumps(result, ensure_ascii=False))
    if last_error is not None:
        fields.append("last_error=?"); vals.append(str(last_error)[:4000])
    if completed:
        fields.append("completed_at=?"); vals.append(now_iso())
    vals.append(job_id)
    with connection(path) as con:
        con.execute(f"UPDATE stt_comparison_jobs SET {','.join(fields)} WHERE id=?", vals)
    return get_stt_comparison_job(path, job_id) or {}
