from __future__ import annotations

import fcntl
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import Settings
from .db import db
from .pipeline import analyze_local, evaluate_student, pick_review, requeue_retryable_teacher_errors, scan, teacher
from .adjudicator import adjudicate_review


class AlreadyRunning(RuntimeError):
    pass


def _pending_local(settings: Settings) -> int:
    with db(settings.db_path) as con:
        return int(con.execute("SELECT count(*) FROM audio_files WHERE active=1 AND local_done=0").fetchone()[0])


def _pending_teacher(settings: Settings) -> int:
    with db(settings.db_path) as con:
        return int(con.execute(
            """SELECT count(*) FROM segments s JOIN audio_files f ON f.id=s.file_id
               WHERE (s.clip_path IS NOT NULL OR f.active=1)
                 AND s.teacher_text IS NULL AND s.teacher_error IS NULL
                 AND s.local_score>=0.25 AND (s.local_no_speech IS NULL OR s.local_no_speech<0.65)"""
        ).fetchone()[0])


def run_supervised(
    settings: Settings,
    *,
    max_minutes: float = 0,
    teacher_count: int = 500,
    teacher_batch: int = 25,
    review_count: int = 0,
    limit_files: int | None = None,
) -> dict:
    """Cron-friendly run.

    One local Whisper worker and the quota-aware teacher run concurrently. State is
    committed per file/segment, so SIGINT/SIGTERM or a reboot can resume safely.
    A workspace lock prevents overlapping cron instances.
    """
    settings.workspace.mkdir(parents=True, exist_ok=True)
    lock_path = settings.workspace / ".run.lock"
    lock_fh = lock_path.open("a+")
    try:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AlreadyRunning(f"un autre sttloop run utilise déjà {settings.workspace}") from exc

        stop_event = threading.Event()
        old_handlers = {}

        def request_stop(_signum, _frame):
            stop_event.set()

        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                old_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, request_stop)

        started = time.monotonic()
        deadline = started + max_minutes * 60.0 if max_minutes and max_minutes > 0 else None
        added, changed = scan(settings)
        teacher_requeued = requeue_retryable_teacher_errors(settings)
        stats = {
            "added": added,
            "changed": changed,
            "teacher_requeued": teacher_requeued,
            "local_ok": 0,
            "local_failed": 0,
            "teacher_ok": 0,
            "teacher_failed": 0,
            "teacher_stop": None,
            "student_ok": 0,
            "student_failed": 0,
            "review_batch": 0,
            "adjudicator_ok": 0,
            "adjudicator_failed": 0,
            "adjudicator_skipped": 0,
            "adjudicator_stop": None,
            "stopped": False,
        }

        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-whisper") as pool:
            local_future = pool.submit(analyze_local, settings, limit_files, stop_event, False)
            remaining_teacher = max(0, int(teacher_count))
            teacher_enabled = remaining_teacher > 0

            while True:
                if deadline is not None and time.monotonic() >= deadline:
                    stop_event.set()
                if stop_event.is_set():
                    break

                # Consume already-known candidates while local Whisper continues mining.
                if teacher_enabled and remaining_teacher > 0:
                    pending = _pending_teacher(settings)
                    if pending:
                        batch = min(max(1, teacher_batch), remaining_teacher, pending)
                        ok, failed, reason = teacher(settings, batch, stop_event=stop_event)
                        stats["teacher_ok"] += ok
                        stats["teacher_failed"] += failed
                        remaining_teacher -= ok + failed
                        if reason:
                            stats["teacher_stop"] = reason
                            lower_reason = reason.lower()
                            # Provider-side/auth/transient failure: keep mining locally; retry on a later run.
                            if any(token in lower_reason for token in ("quota", "budget", "authentification", "temporaire", "réseau")):
                                teacher_enabled = False
                            elif "arrêt" in lower_reason:
                                stop_event.set()
                    else:
                        if local_future.done():
                            teacher_enabled = False
                        else:
                            time.sleep(1.0)
                else:
                    if local_future.done():
                        break
                    time.sleep(1.0)

                if remaining_teacher <= 0:
                    teacher_enabled = False
                    # Continue local work until done/deadline; this is useful with a strict API budget.

                if local_future.done() and not teacher_enabled:
                    break

            # If the timer/signal fired, local worker stops between files. A long current file may finish first.
            lok, lfail = local_future.result()
            stats["local_ok"] += lok
            stats["local_failed"] += lfail

        if settings.vosk_model and settings.vosk_model.is_dir() and not stop_event.is_set():
            sok, sfail = evaluate_student(settings)
            stats["student_ok"] += sok
            stats["student_failed"] += sfail
        if review_count and not stop_event.is_set():
            stats["review_batch"] = pick_review(settings, review_count, note="run")
            if stats["review_batch"] and settings.adjudicator_enabled:
                aok, afail, askip, astop = adjudicate_review(
                    settings, batch=int(stats["review_batch"]), count=review_count, stop_event=stop_event
                )
                stats["adjudicator_ok"] = aok
                stats["adjudicator_failed"] = afail
                stats["adjudicator_skipped"] = askip
                stats["adjudicator_stop"] = astop

        stats["stopped"] = bool(stop_event.is_set())
        stats["remaining_local"] = _pending_local(settings)
        stats["remaining_teacher"] = _pending_teacher(settings)
        stats["elapsed_s"] = round(time.monotonic() - started, 1)
        return stats
    finally:
        try:
            if 'old_handlers' in locals() and threading.current_thread() is threading.main_thread():
                for sig, handler in old_handlers.items():
                    signal.signal(sig, handler)
        finally:
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            finally:
                lock_fh.close()
