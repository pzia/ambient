from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from .db import connect


class TeacherQuotaExceeded(RuntimeError):
    """Local safety quota reached. This is not a segment failure."""


class TeacherAuthError(RuntimeError):
    """Authentication/authorization failure. Stop provider work until a later run."""


class TeacherTemporaryError(RuntimeError):
    """Transient provider/network failure after in-call retries."""


@dataclass(slots=True)
class TeacherUsage:
    requests_last_minute: int
    requests_today: int
    audio_minutes_today: float


def _utc_day_start(epoch: float) -> float:
    return math.floor(epoch / 86400.0) * 86400.0


def quota_usage(db_path: Path, provider: str, model: str, now: float | None = None) -> TeacherUsage:
    now = now or time.time()
    day_start = _utc_day_start(now)
    con = connect(db_path)
    try:
        rpm = con.execute(
            "SELECT count(*) FROM teacher_requests WHERE provider=? AND model=? AND started_epoch>?",
            (provider, model, now - 60.0),
        ).fetchone()[0]
        rpd, audio_s = con.execute(
            "SELECT count(*),coalesce(sum(duration_s),0) FROM teacher_requests WHERE provider=? AND model=? AND started_epoch>=?",
            (provider, model, day_start),
        ).fetchone()
        return TeacherUsage(int(rpm), int(rpd), float(audio_s) / 60.0)
    finally:
        con.close()


def reserve_request(
    db_path: Path,
    *,
    provider: str,
    model: str,
    segment_id: int | None,
    duration_s: float,
    rpm_limit: int,
    rpd_limit: int,
    audio_minutes_limit: float,
    stop_event=None,
) -> int:
    """Persistently reserve one API request. RPM waits; daily caps stop cleanly."""
    while True:
        if stop_event is not None and stop_event.is_set():
            raise InterruptedError("arrêt demandé")
        now = time.time()
        day_start = _utc_day_start(now)
        con = connect(db_path)
        try:
            con.execute("BEGIN IMMEDIATE")
            if rpd_limit > 0:
                used = con.execute(
                    "SELECT count(*) FROM teacher_requests WHERE provider=? AND model=? AND started_epoch>=?",
                    (provider, model, day_start),
                ).fetchone()[0]
                if used >= rpd_limit:
                    con.rollback()
                    raise TeacherQuotaExceeded(f"quota journalier atteint: {used}/{rpd_limit} requêtes (UTC)")
            if audio_minutes_limit > 0:
                used_s = float(con.execute(
                    "SELECT coalesce(sum(duration_s),0) FROM teacher_requests WHERE provider=? AND model=? AND started_epoch>=?",
                    (provider, model, day_start),
                ).fetchone()[0])
                if used_s + duration_s > audio_minutes_limit * 60.0:
                    con.rollback()
                    raise TeacherQuotaExceeded(
                        f"budget audio journalier atteint: {used_s/60.0:.1f}/{audio_minutes_limit:.1f} min (UTC)"
                    )
            if rpm_limit > 0:
                recent = con.execute(
                    "SELECT started_epoch FROM teacher_requests WHERE provider=? AND model=? AND started_epoch>? ORDER BY started_epoch",
                    (provider, model, now - 60.0),
                ).fetchall()
                if len(recent) >= rpm_limit:
                    earliest = float(recent[0][0])
                    wait_s = max(0.05, earliest + 60.05 - now)
                    con.rollback()
                    # Sleep outside SQLite lock. Wake periodically so SIGTERM can be noticed.
                    deadline = time.time() + wait_s
                    while time.time() < deadline:
                        if stop_event is not None and stop_event.is_set():
                            raise InterruptedError("arrêt demandé")
                        time.sleep(min(0.5, max(0.01, deadline - time.time())))
                    continue
            cur = con.execute(
                "INSERT INTO teacher_requests(provider,model,segment_id,started_epoch,duration_s,status) VALUES(?,?,?,?,?,'reserved')",
                (provider, model, segment_id, now, duration_s),
            )
            request_id = int(cur.lastrowid)
            con.commit()
            return request_id
        finally:
            con.close()


def finish_request(db_path: Path, request_id: int, *, status: str, http_status: int | None = None, error: str | None = None) -> None:
    con = connect(db_path)
    try:
        con.execute(
            "UPDATE teacher_requests SET status=?,http_status=?,error=?,finished_epoch=? WHERE id=?",
            (status, http_status, error, time.time(), request_id),
        )
        con.commit()
    finally:
        con.close()


def _post_transcription(
    clip: Path,
    *,
    api_key: str,
    base_url: str,
    model: str,
    language: str,
    provider: str,
    timeout_s: float,
) -> httpx.Response:
    url = base_url.rstrip("/") + "/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"}
    with clip.open("rb") as fh:
        files = {"file": (clip.name, fh, "audio/wav")}
        if provider == "voxtral":
            data = {"model": model, "language": language, "diarize": "false"}
        else:
            # Albert exposes an OpenAI-compatible endpoint. Generic providers may ignore response_format.
            data = {"model": model, "language": language, "response_format": "json"}
        with httpx.Client(timeout=timeout_s) as client:
            return client.post(url, headers=headers, files=files, data=data)


def transcribe_teacher(
    clip: Path,
    *,
    db_path: Path,
    segment_id: int | None,
    provider: str,
    api_key: str,
    base_url: str,
    model: str,
    language: str,
    rpm_limit: int,
    rpd_limit: int,
    audio_minutes_limit: float,
    timeout_s: float = 180.0,
    stop_event=None,
) -> tuple[str, dict]:
    last_exc: Exception | None = None
    duration_s = _wav_duration_fast(clip)
    for attempt in range(4):
        req_id = reserve_request(
            db_path,
            provider=provider,
            model=model,
            segment_id=segment_id,
            duration_s=duration_s,
            rpm_limit=rpm_limit,
            rpd_limit=rpd_limit,
            audio_minutes_limit=audio_minutes_limit,
            stop_event=stop_event,
        )
        try:
            r = _post_transcription(
                clip,
                api_key=api_key,
                base_url=base_url,
                model=model,
                language=language,
                provider=provider,
                timeout_s=timeout_s,
            )
            if r.status_code in (401, 403):
                finish_request(db_path, req_id, status="auth_error", http_status=r.status_code, error=r.text[:1000])
                raise TeacherAuthError(f"authentification professeur refusée: HTTP {r.status_code}")
            if r.status_code == 429 or 500 <= r.status_code < 600:
                finish_request(db_path, req_id, status="retryable_error", http_status=r.status_code, error=r.text[:1000])
                if attempt < 3:
                    retry_after = r.headers.get("retry-after")
                    try:
                        delay = float(retry_after) if retry_after else float(2 ** attempt)
                    except ValueError:
                        delay = float(2 ** attempt)
                    _interruptible_sleep(min(60.0, max(0.5, delay)), stop_event)
                    continue
                raise TeacherTemporaryError(f"erreur professeur temporaire après retries: HTTP {r.status_code}")
            r.raise_for_status()
            try:
                raw = r.json()
            except json.JSONDecodeError:
                raw = {"text": r.text}
            text = raw.get("text") if isinstance(raw, dict) else None
            if not text:
                raise RuntimeError(f"Réponse professeur sans champ text: {raw!r}")
            finish_request(db_path, req_id, status="ok", http_status=r.status_code)
            return str(text).strip(), raw
        except TeacherQuotaExceeded:
            raise
        except InterruptedError:
            finish_request(db_path, req_id, status="interrupted", error="arrêt demandé")
            raise
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_exc = exc
            finish_request(db_path, req_id, status="network_error", error=repr(exc))
            if attempt < 3:
                _interruptible_sleep(float(2 ** attempt), stop_event)
                continue
            raise TeacherTemporaryError(f"erreur réseau professeur après retries: {exc!r}") from exc
        except (TeacherAuthError, TeacherTemporaryError):
            raise
        except Exception as exc:
            # A non-retryable HTTP error or malformed response.
            finish_request(db_path, req_id, status="error", http_status=(getattr(getattr(exc, "response", None), "status_code", None)), error=repr(exc))
            raise
    raise RuntimeError(f"Échec professeur après retries: {last_exc!r}")


def _interruptible_sleep(seconds: float, stop_event=None) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if stop_event is not None and stop_event.is_set():
            raise InterruptedError("arrêt demandé")
        time.sleep(min(0.5, max(0.01, deadline - time.time())))


def _wav_duration_fast(path: Path) -> float:
    import wave
    with wave.open(str(path), "rb") as w:
        rate = w.getframerate() or 16000
        return float(w.getnframes()) / float(rate)


def list_models(*, api_key: str, base_url: str) -> dict:
    with httpx.Client(timeout=60) as client:
        r = client.get(base_url.rstrip("/") + "/models", headers={"Authorization": f"Bearer {api_key}"})
        r.raise_for_status()
        return r.json()
