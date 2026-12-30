from __future__ import annotations

from pathlib import Path
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .corpus import archive_segment
from .config import Settings
from .db import db


def make_app(settings: Settings, batch: int | None = None) -> FastAPI:
    app = FastAPI(title="STTLoop Review")
    templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

    def get_rows():
        with db(settings.db_path) as con:
            if batch:
                return con.execute(
                    """SELECT s.*,f.path,f.relpath FROM segments s JOIN audio_files f ON f.id=s.file_id
                       WHERE s.review_batch=? ORDER BY CASE WHEN s.review_status IS NULL THEN 0 ELSE 1 END, s.priority DESC,s.id""", (batch,)
                ).fetchall()
            return con.execute(
                """SELECT s.*,f.path,f.relpath FROM segments s JOIN audio_files f ON f.id=s.file_id
                   WHERE s.review_batch IS NOT NULL ORDER BY CASE WHEN s.review_status IS NULL THEN 0 ELSE 1 END,s.priority DESC,s.review_batch DESC,s.id"""
            ).fetchall()

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, sid: int | None = None):
        rows = get_rows()
        pending = [r for r in rows if r["review_status"] is None]
        if sid is None:
            row = pending[0] if pending else (rows[0] if rows else None)
        else:
            row = next((r for r in rows if r["id"] == sid), None)

        prev_sid = next_sid = None
        if pending:
            pending_ids = [r["id"] for r in pending]
            if row is not None and row["id"] in pending_ids:
                idx = pending_ids.index(row["id"])
                if idx > 0:
                    prev_sid = pending_ids[idx - 1]
                if idx + 1 < len(pending_ids):
                    next_sid = pending_ids[idx + 1]
            else:
                next_sid = pending_ids[0]

        context = {
            "row": row,
            "rows": rows,
            "pending": len(pending),
            "batch": batch,
            "prev_sid": prev_sid,
            "next_sid": next_sid,
        }
        # Starlette >= 0.46 expects the Request as a dedicated argument.
        # Using keywords also avoids the positional-signature ambiguity that caused
        # `TypeError: unhashable type: 'dict'` with recent FastAPI/Starlette.
        return templates.TemplateResponse(
            request=request, name="review.html", context=context
        )

    @app.get("/audio/{sid}")
    def audio(sid: int):
        with db(settings.db_path) as con:
            r = con.execute("SELECT s.*,f.path FROM segments s JOIN audio_files f ON f.id=s.file_id WHERE s.id=?", (sid,)).fetchone()
        if not r:
            raise HTTPException(404)
        clip = archive_segment(settings, sid)
        return FileResponse(clip, media_type="audio/wav")

    @app.post("/review/{sid}")
    def review(sid: int, transcript: str = Form(""), action: str = Form("validate")):
        with db(settings.db_path) as con:
            r = con.execute("SELECT * FROM segments WHERE id=?", (sid,)).fetchone()
            if not r:
                raise HTTPException(404)
            if action == "skip":
                con.execute("UPDATE segments SET review_status='skipped',reviewed_at=CURRENT_TIMESTAMP WHERE id=?", (sid,))
            elif action == "bad_audio":
                con.execute("UPDATE segments SET review_status='bad_audio',reviewed_at=CURRENT_TIMESTAMP WHERE id=?", (sid,))
            else:
                t = transcript.strip()
                if not t:
                    raise HTTPException(400, "Transcription vide")
                status = "validated" if t == (r["teacher_text"] or "").strip() else "corrected"
                con.execute("UPDATE segments SET human_text=?,review_status=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?", (t, status, sid))
        return RedirectResponse(url="/", status_code=303)

    return app
