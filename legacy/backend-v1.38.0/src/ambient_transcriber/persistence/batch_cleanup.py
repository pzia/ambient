from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..util import now_iso
from .db import connection
from .schema import _timestamp_due


def claim(path: Path) -> sqlite3.Row | None:
    now_dt = datetime.now(timezone.utc)
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            """SELECT * FROM batch_transcriptions
               WHERE state='completed' AND cleanup_state='pending'
               ORDER BY COALESCE(cleanup_next_attempt_at,completed_at,created_at),id
               LIMIT 100"""
        ).fetchall()
        chosen = next(
            (row for row in rows if row["cleanup_next_attempt_at"] is None or _timestamp_due(row["cleanup_next_attempt_at"], now_utc=now_dt)),
            None,
        )
        if chosen is None:
            return None
        batch_id = str(chosen["id"])
        now = now_iso()
        cur = con.execute(
            """UPDATE batch_transcriptions
               SET cleanup_state='running',cleanup_attempts=COALESCE(cleanup_attempts,0)+1,
                   cleanup_updated_at=?,cleanup_last_error=NULL
               WHERE id=? AND cleanup_state='pending'""",
            (now, batch_id),
        )
        if cur.rowcount != 1:
            return None
        return con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()


def save_progress(path: Path, batch_id: str, progress: dict[str, Any]) -> sqlite3.Row:
    with connection(path) as con:
        con.execute(
            """UPDATE batch_transcriptions
               SET cleanup_progress_json=?,cleanup_updated_at=?
               WHERE id=? AND cleanup_state='running'""",
            (json.dumps(progress, ensure_ascii=False), now_iso(), batch_id),
        )
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        return row


def defer(path: Path, batch_id: str, *, error: str, retry_seconds: int, max_attempts: int = 0) -> sqlite3.Row:
    with connection(path) as con:
        row = con.execute("SELECT cleanup_attempts FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        attempts = int(row[0] or 0)
        terminal = int(max_attempts or 0) > 0 and attempts >= int(max_attempts)
        state = "failed" if terminal else "pending"
        next_at = None if terminal else (
            datetime.now().astimezone() + timedelta(seconds=max(1, int(retry_seconds)))
        ).isoformat(timespec="milliseconds")
        now = now_iso()
        con.execute(
            """UPDATE batch_transcriptions
               SET cleanup_state=?,cleanup_last_error=?,cleanup_next_attempt_at=?,cleanup_updated_at=?
               WHERE id=?""",
            (state, str(error)[:4000], next_at, now, batch_id),
        )
        fresh = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not fresh:
            raise KeyError("batch_transcription")
        return fresh


def complete(
    path: Path,
    *,
    batch_id: str,
    markdown: str,
    provider_name: str,
    model: str,
    prompt_text: str,
    source_hash: str,
    attachment_ids: list[int],
    filename: str,
) -> sqlite3.Row:
    prompt_hash = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
    now = now_iso()
    with connection(path) as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not row:
            raise KeyError("batch_transcription")
        cur = con.execute(
            """INSERT INTO session_documents(
                   session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,source_hash,
                   attachment_ids_json,filename,batch_transcription_id,variant,created_at
               ) VALUES (?,'batch_transcript',?,?,?,?,?,?,?,?,?,'cleaned',?)""",
            (
                int(row["session_id"]), markdown, provider_name, model, prompt_text, prompt_hash,
                source_hash, json.dumps(attachment_ids, ensure_ascii=False), filename, batch_id, now,
            ),
        )
        document_id = int(cur.lastrowid)
        con.execute(
            """UPDATE batch_transcriptions
               SET markdown=?,document_id=?,cleanup_document_id=?,cleanup_state='completed',
                   cleanup_provider=?,cleanup_model=?,cleanup_last_error=NULL,cleanup_next_attempt_at=NULL,
                   cleanup_updated_at=?,cleanup_progress_json='{}',updated_at=?
               WHERE id=?""",
            (markdown, document_id, document_id, provider_name, model, now, now, batch_id),
        )
        fresh = con.execute("SELECT * FROM batch_transcriptions WHERE id=?", (batch_id,)).fetchone()
        if not fresh:
            raise KeyError("batch_transcription")
        return fresh
