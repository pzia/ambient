from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from rich.progress import Progress

from .teacher_api import TeacherAuthError, TeacherQuotaExceeded, TeacherTemporaryError, transcribe_teacher
from .audio import sha256_file, wav_duration
from .corpus import archive_file_pending, archive_pending, archive_segment
from .config import Settings
from .db import db
from .local_asr import LocalTranscriber
from .scoring import disagreement, lexical_novelty, normalize_text, text_key
from .vosk_student import VoskStudent
from .adjudicator import adjudicate_review


def scan(settings: Settings) -> tuple[int, int]:
    settings.workspace.mkdir(parents=True, exist_ok=True)
    settings.clip_cache.mkdir(parents=True, exist_ok=True)
    settings.corpus_clips.mkdir(parents=True, exist_ok=True)
    if not settings.audio_root.exists():
        raise RuntimeError(f"Racine audio introuvable: {settings.audio_root}")

    # Safe 0.1.0 migration phase: promote legacy cache only. Never recreate from a
    # source until its current SHA256 has been verified against the DB snapshot.
    archive_pending(settings, only_available_sources=True, allow_source=False)

    paths = sorted(p for p in settings.audio_root.rglob("*") if p.is_file() and p.suffix.lower() == ".wav")
    with db(settings.db_path) as con:
        con.execute("UPDATE audio_files SET active=0")

    added = changed = 0
    for path in paths:
        resolved = str(path.resolve())
        st = path.stat()
        with db(settings.db_path) as con:
            row = con.execute("SELECT * FROM audio_files WHERE path=?", (resolved,)).fetchone()

        if row and row["size"] == st.st_size and row["mtime_ns"] == st.st_mtime_ns:
            with db(settings.db_path) as con:
                con.execute("UPDATE audio_files SET active=1 WHERE id=?", (row["id"],))
            # stat unchanged => same snapshot as previous successful scan.
            archive_file_pending(settings, row["id"], allow_source=True)
            continue

        digest = sha256_file(path)
        dur = wav_duration(path)
        rel = str(path.relative_to(settings.audio_root))

        if row and row["sha256"] == digest:
            with db(settings.db_path) as con:
                con.execute(
                    "UPDATE audio_files SET relpath=?,size=?,mtime_ns=?,duration=?,updated_at=CURRENT_TIMESTAMP,active=1 WHERE id=?",
                    (rel, st.st_size, st.st_mtime_ns, dur, row["id"]),
                )
            archive_file_pending(settings, row["id"], allow_source=True)
            continue

        if row:
            # Current file has different bytes. Old segments may only survive if
            # they had already been durably archived (or promoted from legacy cache).
            with db(settings.db_path) as con:
                unarchived = con.execute(
                    "SELECT count(*) FROM segments WHERE file_id=? AND (clip_path IS NULL OR clip_path='')",
                    (row["id"],),
                ).fetchone()[0]
            if unarchived:
                raise RuntimeError(
                    f"Refus de remplacer {path}: SHA256 différent et {unarchived} ancien(s) segment(s) "
                    "ne disposent pas d'un clip durable. Restaurez l'ancien WAV ou son cache, lancez `sttloop archive`, "
                    "puis réessayez. Aucun ancien segment n'a été reconstruit depuis le nouveau contenu."
                )
            tombstone = f"{row['path']}#sttloop-archived-{row['id']}-{row['sha256'][:12]}"
            with db(settings.db_path) as con:
                con.execute("UPDATE audio_files SET path=?,active=0,updated_at=CURRENT_TIMESTAMP WHERE id=?", (tombstone, row["id"]))
                con.execute(
                    "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,duration,active) VALUES(?,?,?,?,?,?,1)",
                    (resolved, rel, st.st_size, st.st_mtime_ns, digest, dur),
                )
            changed += 1
        else:
            with db(settings.db_path) as con:
                con.execute(
                    "INSERT INTO audio_files(path,relpath,size,mtime_ns,sha256,duration,active) VALUES(?,?,?,?,?,?,1)",
                    (resolved, rel, st.st_size, st.st_mtime_ns, digest, dur),
                )
            added += 1
    return added, changed


def analyze_local(settings: Settings, limit_files: int | None = None, stop_event=None, show_progress: bool = True) -> tuple[int, int]:
    with db(settings.db_path) as con:
        q = "SELECT * FROM audio_files WHERE local_done=0 AND active=1 ORDER BY discovered_at,id"
        rows = con.execute(q).fetchall()
        if limit_files:
            rows = rows[:limit_files]
    ok = failed = 0
    if not rows:
        return ok, failed
    transcriber = LocalTranscriber(
        settings.local_model, settings.local_compute_type, settings.language,
        settings.min_segment_s, settings.target_segment_s, settings.max_segment_s,
    )
    from contextlib import nullcontext
    progress_ctx = Progress() if show_progress else nullcontext(None)
    with progress_ctx as progress:
        task = progress.add_task("Analyse locale", total=len(rows)) if progress else None
        for row in rows:
            if stop_event is not None and stop_event.is_set():
                break
            try:
                cands = transcriber.candidates(Path(row["path"]))
                segment_ids = []
                with db(settings.db_path) as con:
                    for c in cands:
                        start = round(c.start, 3); end = round(c.end, 3)
                        con.execute(
                            """INSERT OR IGNORE INTO segments
                            (file_id,start,end,duration,local_text,local_avg_logprob,local_no_speech,local_score,text_key,priority)
                            VALUES(?,?,?,?,?,?,?,?,?,?)""",
                            (row["id"], start, end, round(c.end-c.start,3), c.text,
                             c.avg_logprob, c.no_speech, c.score, text_key(c.text), c.score),
                        )
                        sid = con.execute(
                            "SELECT id FROM segments WHERE file_id=? AND start=? AND end=?",
                            (row["id"], start, end),
                        ).fetchone()[0]
                        segment_ids.append(sid)
                # Durability boundary: every locally retained candidate gets its own WAV now.
                for sid in segment_ids:
                    archive_segment(settings, sid)
                with db(settings.db_path) as con:
                    con.execute("UPDATE audio_files SET local_done=1,local_error=NULL WHERE id=?", (row["id"],))
                ok += 1
            except Exception as e:
                with db(settings.db_path) as con:
                    con.execute("UPDATE audio_files SET local_error=? WHERE id=?", (repr(e), row["id"]))
                failed += 1
            if progress:
                progress.advance(task)
    return ok, failed


def _teacher_candidates(con: sqlite3.Connection, count: int):
    # Preselect more than needed, then enforce per-file/text diversity.
    rows = con.execute(
        """SELECT s.*, f.path, f.relpath FROM segments s JOIN audio_files f ON f.id=s.file_id
           WHERE (s.clip_path IS NOT NULL OR f.active=1) AND s.teacher_text IS NULL AND s.teacher_error IS NULL
             AND s.local_score >= 0.25
             AND (s.local_no_speech IS NULL OR s.local_no_speech < 0.65)
           ORDER BY s.local_score DESC, s.id ASC LIMIT ?""",
        (max(count * 10, count),),
    ).fetchall()
    previous = {
        r[0]: r[1] for r in con.execute(
            "SELECT text_key,count(*) FROM segments WHERE teacher_text IS NOT NULL AND text_key IS NOT NULL GROUP BY text_key"
        )
    }
    picked, picked_ids, per_file, seen_text = [], set(), defaultdict(int), defaultdict(int)
    for r in rows:
        if len(picked) >= count:
            break
        key = r["text_key"] or ""
        if len(normalize_text(r["local_text"]).split()) < 2:
            continue
        if per_file[r["file_id"]] >= max(3, count // 12):
            continue
        # Autorise deux occurrences d'une même phrase au total, utile pour la diversité acoustique.
        if key and previous.get(key, 0) + seen_text[key] >= 2:
            continue
        picked.append(r); picked_ids.add(r["id"])
        per_file[r["file_id"]] += 1
        if key:
            seen_text[key] += 1
    # Si les contraintes de diversité empêchent d'atteindre le budget, on remplit avec les meilleurs restants.
    if len(picked) < count:
        for r in rows:
            if len(picked) >= count:
                break
            if r["id"] in picked_ids or len(normalize_text(r["local_text"]).split()) < 2:
                continue
            picked.append(r); picked_ids.add(r["id"])
    return picked


def requeue_retryable_teacher_errors(settings: Settings, all_errors: bool = False) -> int:
    """Requeue errors that are safe to retry on a later invocation.

    By default only transient/auth failures are requeued. HTTP 2xx malformed/empty
    responses and permanent 4xx request errors remain quarantined for inspection.
    """
    with db(settings.db_path) as con:
        if all_errors:
            cur = con.execute(
                "UPDATE segments SET teacher_error=NULL WHERE teacher_text IS NULL AND teacher_error IS NOT NULL"
            )
            return int(cur.rowcount or 0)

        rows = con.execute(
            """
            SELECT tr.segment_id, tr.status, tr.http_status
              FROM teacher_requests tr
             WHERE tr.provider=? AND tr.model=? AND tr.segment_id IS NOT NULL
               AND tr.id = (
                   SELECT MAX(t2.id) FROM teacher_requests t2
                    WHERE t2.segment_id=tr.segment_id AND t2.provider=? AND t2.model=?
               )
            """,
            (settings.teacher_provider, settings.teacher_model, settings.teacher_provider, settings.teacher_model),
        ).fetchall()
        retry_ids = []
        for r in rows:
            status = r["status"] or ""
            http_status = r["http_status"]
            retryable = status in {"auth_error", "network_error", "retryable_error", "interrupted"}
            retryable = retryable or http_status in {401, 403, 408, 425, 429}
            retryable = retryable or (http_status is not None and int(http_status) >= 500)
            if retryable:
                retry_ids.append(int(r["segment_id"]))
        if not retry_ids:
            return 0
        placeholders = ",".join("?" for _ in retry_ids)
        cur = con.execute(
            f"UPDATE segments SET teacher_error=NULL WHERE teacher_text IS NULL AND teacher_error IS NOT NULL AND id IN ({placeholders})",
            retry_ids,
        )
        return int(cur.rowcount or 0)


def teacher(settings: Settings, count: int, retry_errors: bool = False, stop_event=None) -> tuple[int, int, str | None]:
    """Transcribe up to count candidates with a quota-aware, parallel API teacher.

    Returns (ok, failed, stop_reason). Quota exhaustion and SIGTERM-like stops are
    not written as per-segment errors so a later cron run can resume normally.
    """
    if not settings.teacher_api_key:
        raise RuntimeError(
            f"Clé API absente pour provider={settings.teacher_provider}. "
            "Renseignez ALBERT_API_KEY, VOXTRAL_API_KEY/MISTRAL_API_KEY ou TEACHER_API_KEY."
        )
    if retry_errors:
        requeue_retryable_teacher_errors(settings, all_errors=True)
    with db(settings.db_path) as con:
        rows = _teacher_candidates(con, count)
    if not rows:
        return 0, 0, None

    from concurrent.futures import ThreadPoolExecutor, as_completed
    import threading
    provider_abort = threading.Event()

    def one(r):
        if provider_abort.is_set():
            return ("provider_stopped", r["id"], "professeur arrêté pour cette exécution")
        if stop_event is not None and stop_event.is_set():
            return ("stopped", r["id"], "arrêt demandé")
        try:
            clip = archive_segment(settings, r["id"])
            text, raw = transcribe_teacher(
                clip,
                db_path=settings.db_path,
                segment_id=int(r["id"]),
                provider=settings.teacher_provider,
                api_key=settings.teacher_api_key,
                base_url=settings.teacher_base_url,
                model=settings.teacher_model,
                language=settings.language,
                rpm_limit=settings.teacher_rpm,
                rpd_limit=settings.teacher_rpd,
                audio_minutes_limit=settings.teacher_daily_audio_minutes,
                timeout_s=settings.teacher_timeout_s,
                stop_event=stop_event,
            )
            dis = disagreement(r["local_text"], text)
            with db(settings.db_path) as con:
                con.execute(
                    """UPDATE segments SET teacher_text=?,teacher_raw_json=?,teacher_model=?,teacher_provider=?,teacher_at=CURRENT_TIMESTAMP,
                       disagreement=?,priority=?,teacher_error=NULL WHERE id=?""",
                    (text, json.dumps(raw, ensure_ascii=False), settings.teacher_model, settings.teacher_provider, dis,
                     min(2.0, 0.55 * dis + 0.45 * float(r["local_score"])), r["id"]),
                )
            return ("ok", r["id"], None)
        except TeacherQuotaExceeded as e:
            provider_abort.set()
            return ("quota", r["id"], str(e))
        except TeacherAuthError as e:
            provider_abort.set()
            return ("auth", r["id"], str(e))
        except TeacherTemporaryError as e:
            provider_abort.set()
            return ("temporary", r["id"], str(e))
        except InterruptedError as e:
            return ("stopped", r["id"], str(e))
        except Exception as e:
            with db(settings.db_path) as con:
                con.execute("UPDATE segments SET teacher_error=? WHERE id=?", (repr(e), r["id"]))
            return ("error", r["id"], repr(e))

    ok = failed = 0
    stop_reason = None
    with ThreadPoolExecutor(max_workers=settings.teacher_workers, thread_name_prefix="teacher") as pool:
        futures = [pool.submit(one, r) for r in rows]
        for fut in as_completed(futures):
            status, _sid, reason = fut.result()
            if status == "ok":
                ok += 1
            elif status == "error":
                failed += 1
            elif status in {"quota", "auth", "temporary", "stopped"}:
                stop_reason = reason or status
                if status == "stopped" and stop_event is not None:
                    stop_event.set()
                # provider_abort prevents queued teacher jobs from issuing more requests.
            elif status == "provider_stopped":
                pass
    return ok, failed, stop_reason


def evaluate_student(settings: Settings, force: bool = False) -> tuple[int, int]:
    if not settings.vosk_model:
        return 0, 0
    student = VoskStudent(settings.vosk_model)
    with db(settings.db_path) as con:
        if force:
            rows = con.execute(
                """SELECT s.*,f.path FROM segments s JOIN audio_files f ON f.id=s.file_id
                   WHERE (s.clip_path IS NOT NULL OR f.active=1) AND s.teacher_text IS NOT NULL ORDER BY s.id"""
            ).fetchall()
        else:
            rows = con.execute(
                """SELECT s.*,f.path FROM segments s JOIN audio_files f ON f.id=s.file_id
                   WHERE (s.clip_path IS NOT NULL OR f.active=1) AND s.teacher_text IS NOT NULL
                     AND (s.student_text IS NULL OR s.student_model IS NULL OR s.student_model<>?) ORDER BY s.id""",
                (student.signature,),
            ).fetchall()
    ok = failed = 0
    with Progress() as progress:
        task = progress.add_task("Évaluation Vosk", total=len(rows))
        for r in rows:
            try:
                clip = archive_segment(settings, r["id"])
                text = student.transcribe(clip)
                dis = disagreement(text, r["teacher_text"])
                with db(settings.db_path) as con:
                    con.execute(
                        "UPDATE segments SET student_text=?,student_model=?,student_disagreement=?,student_at=CURRENT_TIMESTAMP WHERE id=?",
                        (text, student.signature, dis, r["id"]),
                    )
                ok += 1
            except Exception:
                failed += 1
            progress.advance(task)
    return ok, failed


def pick_review(settings: Settings, count: int, note: str | None = None) -> int:
    with db(settings.db_path) as con:
        rows = con.execute(
            """SELECT s.*,f.relpath FROM segments s JOIN audio_files f ON f.id=s.file_id
               WHERE (s.clip_path IS NOT NULL OR f.active=1) AND s.teacher_text IS NOT NULL AND s.review_status IS NULL AND s.review_batch IS NULL"""
        ).fetchall()
        counts = Counter()
        for r in con.execute("SELECT teacher_text FROM segments WHERE teacher_text IS NOT NULL"):
            counts.update(normalize_text(r[0]).split())
        scored = []
        for r in rows:
            novelty = lexical_novelty(r["teacher_text"], counts)
            dis = float(r["disagreement"] or 0)
            student_dis = r["student_disagreement"]
            local = float(r["local_score"] or 0)
            if student_dis is not None:
                score = 0.60 * min(1.0, float(student_dis)) + 0.20 * min(1.0, dis) + 0.10 * local + 0.10 * novelty
            else:
                score = 0.55 * min(1.0, dis) + 0.25 * local + 0.20 * novelty
            scored.append((score, r))
        scored.sort(key=lambda x: (-x[0], x[1]["id"]))
        selected, per_file, seen = [], defaultdict(int), set()
        file_cap = max(2, count // 10)
        selected_ids = set()
        for score, r in scored:
            if len(selected) >= count:
                break
            key = text_key(r["teacher_text"])
            if key in seen or per_file[r["file_id"]] >= file_cap:
                continue
            selected.append((score, r)); selected_ids.add(r["id"])
            seen.add(key)
            per_file[r["file_id"]] += 1
        if len(selected) < count:
            for score, r in scored:
                if len(selected) >= count:
                    break
                if r["id"] in selected_ids:
                    continue
                selected.append((score, r)); selected_ids.add(r["id"])
        if not selected:
            return 0
        cur = con.execute("INSERT INTO batches(kind,requested_count,note) VALUES('review',?,?)", (count, note))
        batch_id = cur.lastrowid
        for score, r in selected:
            con.execute("UPDATE segments SET review_batch=?,priority=? WHERE id=?", (batch_id, score, r["id"]))
        return int(batch_id)


def cycle(settings: Settings, teacher_count: int, review_count: int, limit_files: int | None = None) -> dict:
    a, c = scan(settings)
    lok, lfail = analyze_local(settings, limit_files=limit_files)
    tok, tfail, tstop = teacher(settings, teacher_count) if teacher_count else (0, 0, None)
    sok, sfail = evaluate_student(settings) if settings.vosk_model else (0, 0)
    batch = pick_review(settings, review_count, note="cycle") if review_count else 0
    aok = afail = askip = 0
    astop = None
    if batch and settings.adjudicator_enabled:
        aok, afail, askip, astop = adjudicate_review(settings, batch=batch, count=review_count)
    return {"added": a, "changed": c, "local_ok": lok, "local_failed": lfail, "teacher_ok": tok, "teacher_failed": tfail, "teacher_stop": tstop, "student_ok": sok, "student_failed": sfail, "review_batch": batch, "adjudicator_ok": aok, "adjudicator_failed": afail, "adjudicator_skipped": askip, "adjudicator_stop": astop}
