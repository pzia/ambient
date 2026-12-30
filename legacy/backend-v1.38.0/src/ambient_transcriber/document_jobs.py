from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import AppConfig
from .daemon_state import DaemonState
from .documents import document_request_snapshot, generate_session_document_from_snapshot
from .persistence.schema import _timestamp_due
from .providers import ProviderError
from .storage import ensure_database_ready, list_session_documents, read_connection
from .persistence.db import connection, PersistenceError
from .util import now_iso


def _decode(row: Any, *, include_payload: bool = False) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    raw = item.pop("attachment_ids_json", "[]")
    try:
        item["attachment_ids"] = json.loads(raw or "[]")
    except (TypeError, ValueError, json.JSONDecodeError):
        item["attachment_ids"] = []
    item["force"] = bool(item.get("force"))
    if not include_payload:
        item.pop("source_text", None)
        item.pop("attachment_context", None)
        item.pop("prompt_text", None)
    return item


def get_document_generation_job(path, job_id: str) -> dict[str, Any] | None:
    ensure_database_ready(path)
    with read_connection(path) as con:
        return _decode(con.execute("SELECT * FROM document_generation_jobs WHERE id=?", (str(job_id),)).fetchone())


def list_document_generation_jobs(path, *, session_id: int | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    ensure_database_ready(path)
    limit = max(1, min(500, int(limit)))
    offset = max(0, int(offset))
    with read_connection(path) as con:
        if session_id is None:
            total = int(con.execute("SELECT count(*) FROM document_generation_jobs").fetchone()[0])
            rows = con.execute(
                "SELECT * FROM document_generation_jobs ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        else:
            total = int(con.execute("SELECT count(*) FROM document_generation_jobs WHERE session_id=?", (int(session_id),)).fetchone()[0])
            rows = con.execute(
                "SELECT * FROM document_generation_jobs WHERE session_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (int(session_id), limit, offset),
            ).fetchall()
    return {"items": [_decode(row) for row in rows], "total": total, "limit": limit, "offset": offset}


def enqueue_document_generation(
    cfg: AppConfig,
    session_id: int,
    *,
    mode: str,
    custom_prompt: str | None = None,
    force: bool = False,
    batch_transcription_id: str | None = None,
) -> dict[str, Any]:
    """Persiste une demande sans effectuer aucun appel provider."""
    snapshot = document_request_snapshot(
        cfg,
        session_id,
        mode=mode,
        custom_prompt=custom_prompt,
        batch_transcription_id=batch_transcription_id,
    )
    source_hash = str(snapshot["source_hash"])
    now = now_iso()
    path = cfg.storage.database_path
    ensure_database_ready(path)

    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        active = con.execute(
            """SELECT * FROM document_generation_jobs
               WHERE session_id=? AND mode=? AND source_hash=?
                 AND state IN ('pending','running','retry_wait')
               ORDER BY created_at DESC LIMIT 1""",
            (int(session_id), mode, source_hash),
        ).fetchone()
        if active:
            item = _decode(active) or {}
            item["deduplicated"] = True
            return item

        if not force:
            existing_doc = con.execute(
                """SELECT * FROM session_documents
                   WHERE session_id=? AND mode=? AND source_hash=?
                   ORDER BY id DESC LIMIT 1""",
                (int(session_id), mode, source_hash),
            ).fetchone()
            if existing_doc:
                completed = con.execute(
                    """SELECT * FROM document_generation_jobs
                       WHERE session_id=? AND mode=? AND source_hash=? AND state='completed'
                       ORDER BY completed_at DESC,id DESC LIMIT 1""",
                    (int(session_id), mode, source_hash),
                ).fetchone()
                if completed:
                    item = _decode(completed) or {}
                    item["reused"] = True
                    return item
                job_id = uuid.uuid4().hex
                con.execute(
                    """INSERT INTO document_generation_jobs(
                           id,session_id,mode,state,source_hash,source_text,attachment_context,
                           attachment_ids_json,prompt_text,force,batch_transcription_id,provider_name,model,
                           document_id,attempts,next_attempt_at,last_error,created_at,updated_at,started_at,completed_at
                       ) VALUES (?,?,?,'completed',?,NULL,NULL,?,?,?,?,?,?,?,0,NULL,NULL,?,?,?,?)""",
                    (
                        job_id, int(session_id), mode, source_hash,
                        json.dumps(snapshot["attachment_ids"], ensure_ascii=False), str(snapshot["prompt"]), 0,
                        batch_transcription_id, str(existing_doc["provider_name"]), str(existing_doc["model"]),
                        int(existing_doc["id"]), now, now, now, now,
                    ),
                )
                item = _decode(con.execute("SELECT * FROM document_generation_jobs WHERE id=?", (job_id,)).fetchone()) or {}
                item["reused"] = True
                return item

        job_id = uuid.uuid4().hex
        con.execute(
            """INSERT INTO document_generation_jobs(
                   id,session_id,mode,state,source_hash,source_text,attachment_context,attachment_ids_json,
                   prompt_text,force,batch_transcription_id,attempts,created_at,updated_at
               ) VALUES (?,?,?,'pending',?,?,?,?,?,?,?,0,?,?)""",
            (
                job_id, int(session_id), mode, source_hash, str(snapshot["transcript"]),
                str(snapshot["attachment_context"]), json.dumps(snapshot["attachment_ids"], ensure_ascii=False),
                str(snapshot["prompt"]), 1 if force else 0, batch_transcription_id, now, now,
            ),
        )
        item = _decode(con.execute("SELECT * FROM document_generation_jobs WHERE id=?", (job_id,)).fetchone()) or {}
        item["deduplicated"] = False
        return item


def recover_document_generation_jobs(path) -> int:
    ensure_database_ready(path)
    with connection(path) as con:
        cur = con.execute(
            """UPDATE document_generation_jobs
               SET state='retry_wait',next_attempt_at=NULL,updated_at=?,last_error=COALESCE(last_error,'recovered_after_restart')
               WHERE state='running'""",
            (now_iso(),),
        )
        return int(cur.rowcount)


def claim_document_generation_job(path) -> dict[str, Any] | None:
    ensure_database_ready(path)
    now_dt = datetime.now(timezone.utc)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            """SELECT * FROM document_generation_jobs
               WHERE state IN ('pending','retry_wait')
               ORDER BY created_at,id LIMIT 100"""
        ).fetchall()
        row = next(
            (
                item for item in rows
                if item["next_attempt_at"] is None or _timestamp_due(item["next_attempt_at"], now_utc=now_dt)
            ),
            None,
        )
        if row is None:
            return None
        job_id = str(row["id"])
        now = now_iso()
        cur = con.execute(
            """UPDATE document_generation_jobs
               SET state='running',attempts=attempts+1,started_at=COALESCE(started_at,?),updated_at=?,last_error=NULL
               WHERE id=? AND state IN ('pending','retry_wait')""",
            (now, now, job_id),
        )
        if cur.rowcount != 1:
            return None
        return _decode(
            con.execute("SELECT * FROM document_generation_jobs WHERE id=?", (job_id,)).fetchone(),
            include_payload=True,
        )


def _defer(cfg: AppConfig, job_id: str, error: Exception) -> dict[str, Any]:
    path = cfg.storage.database_path
    with connection(path) as con:
        row = con.execute("SELECT attempts FROM document_generation_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("document_generation_job")
        attempts = int(row["attempts"] or 0)
        max_attempts = max(0, int(cfg.documents.jobs.max_attempts))
        terminal = max_attempts > 0 and attempts >= max_attempts
        state = "failed" if terminal else "retry_wait"
        delay = min(
            max(1, int(cfg.documents.jobs.retry_max_seconds)),
            max(1, int(cfg.documents.jobs.retry_initial_seconds)) * (2 ** max(0, attempts - 1)),
        )
        next_at = None if terminal else (datetime.now().astimezone() + timedelta(seconds=delay)).isoformat(timespec="milliseconds")
        con.execute(
            """UPDATE document_generation_jobs
               SET state=?,next_attempt_at=?,last_error=?,updated_at=?,completed_at=CASE WHEN ?='failed' THEN ? ELSE completed_at END
               WHERE id=?""",
            (state, next_at, str(error)[:4000], now_iso(), state, now_iso(), job_id),
        )
        return _decode(con.execute("SELECT * FROM document_generation_jobs WHERE id=?", (job_id,)).fetchone()) or {}


def execute_document_generation_job(cfg: AppConfig, job: dict[str, Any]) -> dict[str, Any]:
    job_id = str(job["id"])
    doc = generate_session_document_from_snapshot(
        cfg,
        int(job["session_id"]),
        mode=str(job["mode"]),
        transcript=str(job.get("source_text") or ""),
        attachment_ids=list(job.get("attachment_ids") or []),
        attachment_context=str(job.get("attachment_context") or ""),
        prompt=str(job.get("prompt_text") or ""),
        source_hash=str(job["source_hash"]),
        force=bool(job.get("force")),
    )
    now = now_iso()
    with connection(cfg.storage.database_path) as con:
        con.execute(
            """UPDATE document_generation_jobs
               SET state='completed',provider_name=?,model=?,document_id=?,next_attempt_at=NULL,last_error=NULL,
                   updated_at=?,completed_at=?,source_text=NULL,attachment_context=NULL
               WHERE id=? AND state='running'""",
            (str(doc.get("provider_name") or ""), str(doc.get("model") or ""), int(doc["id"]), now, now, job_id),
        )
        result = _decode(con.execute("SELECT * FROM document_generation_jobs WHERE id=?", (job_id,)).fetchone()) or {}
    result["document"] = doc
    return result


def run_one_pending_document_job(cfg: AppConfig) -> dict[str, Any] | None:
    if not bool(cfg.documents.jobs.enabled):
        return None
    job = claim_document_generation_job(cfg.storage.database_path)
    if job is None:
        return None
    try:
        return execute_document_generation_job(cfg, job)
    except (ProviderError, RuntimeError, ValueError, OSError, KeyError, PersistenceError) as exc:
        # Disponibilité provider et erreurs transitoires/données runtime : persistance + retry.
        return _defer(cfg, str(job["id"]), exc)


def enqueue_missing_batch_documents(cfg: AppConfig, *, limit: int = 20) -> list[dict[str, Any]]:
    """Réconcilie les documents automatiques après batch, y compris après restart."""
    if not bool(cfg.documents.jobs.enabled):
        return []
    wanted: list[str] = []
    if bool(cfg.batch.documents.generate_conversation):
        wanted.append("conversation")
    if bool(cfg.batch.documents.generate_summary):
        wanted.append("summary")
    if not wanted:
        return []

    with read_connection(cfg.storage.database_path) as con:
        rows = con.execute(
            """WITH ranked AS (
                   SELECT id,session_id,cleanup_state,completed_at,created_at,
                          ROW_NUMBER() OVER (
                              PARTITION BY session_id
                              ORDER BY completed_at DESC,created_at DESC,id DESC
                          ) AS rn
                   FROM batch_transcriptions
                   WHERE state='completed'
                     AND post_documents_requested_at IS NOT NULL
                     AND cleanup_state IN ('completed','disabled','failed')
               )
               SELECT id,session_id,cleanup_state,completed_at
               FROM ranked WHERE rn=1
               ORDER BY completed_at DESC,created_at DESC
               LIMIT ?""",
            (max(1, int(limit)),),
        ).fetchall()

    created: list[dict[str, Any]] = []
    for row in rows:
        sid = int(row["session_id"])
        existing_modes = {str(d.get("mode")) for d in list_session_documents(cfg.storage.database_path, sid)}
        for mode in wanted:
            if bool(cfg.batch.documents.only_if_missing) and mode in existing_modes:
                continue
            try:
                item = enqueue_document_generation(
                    cfg,
                    sid,
                    mode=mode,
                    force=not bool(cfg.batch.documents.only_if_missing),
                    batch_transcription_id=str(row["id"]),
                )
                created.append(item)
            except (KeyError, ValueError):
                continue
    return created


class DocumentWorker(threading.Thread):
    def __init__(self, cfg: AppConfig, stop_event: threading.Event, state: DaemonState) -> None:
        super().__init__(daemon=True, name="ambient-documents")
        self.cfg = cfg
        self.stop_event = stop_event
        self.state = state
        self._last_reconcile = 0.0

    def run(self) -> None:
        import time

        while not self.stop_event.is_set():
            if not bool(self.cfg.documents.jobs.enabled):
                self.stop_event.wait(1.0)
                continue
            now_mono = time.monotonic()
            if now_mono - self._last_reconcile >= 5.0:
                try:
                    enqueue_missing_batch_documents(self.cfg, limit=20)
                except (RuntimeError, ValueError, OSError, KeyError, PersistenceError) as exc:
                    self.state.error(f"document reconcile: {exc}")
                self._last_reconcile = now_mono
            try:
                result = run_one_pending_document_job(self.cfg)
                if result is not None:
                    if result.get("state") == "completed":
                        self.state.inc("document_generations")
                    continue
            except (RuntimeError, ValueError, OSError, KeyError, PersistenceError) as exc:
                self.state.error(f"document worker: {exc}")
            self.stop_event.wait(max(0.2, float(self.cfg.documents.jobs.poll_seconds)))
