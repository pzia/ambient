from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from .db import connect


class AdjudicatorQuotaExceeded(RuntimeError):
    """Local safety quota reached."""


class AdjudicatorAuthError(RuntimeError):
    """Authentication/authorization failure."""


class AdjudicatorTemporaryError(RuntimeError):
    """Transient provider/network failure after retries."""


@dataclass(slots=True)
class AdjudicatorUsage:
    requests_last_minute: int
    requests_today: int


def _utc_day_start(epoch: float) -> float:
    return math.floor(epoch / 86400.0) * 86400.0


def quota_usage(db_path: Path, provider: str, model: str, now: float | None = None) -> AdjudicatorUsage:
    now = now or time.time()
    day_start = _utc_day_start(now)
    con = connect(db_path)
    try:
        rpm = con.execute(
            "SELECT count(*) FROM adjudicator_requests WHERE provider=? AND model=? AND started_epoch>?",
            (provider, model, now - 60.0),
        ).fetchone()[0]
        rpd = con.execute(
            "SELECT count(*) FROM adjudicator_requests WHERE provider=? AND model=? AND started_epoch>=?",
            (provider, model, day_start),
        ).fetchone()[0]
        return AdjudicatorUsage(int(rpm), int(rpd))
    finally:
        con.close()


def _reserve_request(
    db_path: Path,
    *,
    provider: str,
    model: str,
    segment_id: int,
    rpm_limit: int,
    rpd_limit: int,
    stop_event=None,
) -> int:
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
                    "SELECT count(*) FROM adjudicator_requests WHERE provider=? AND model=? AND started_epoch>=?",
                    (provider, model, day_start),
                ).fetchone()[0]
                if used >= rpd_limit:
                    con.rollback()
                    raise AdjudicatorQuotaExceeded(f"quota LLM journalier atteint: {used}/{rpd_limit} requêtes (UTC)")
            if rpm_limit > 0:
                recent = con.execute(
                    "SELECT started_epoch FROM adjudicator_requests WHERE provider=? AND model=? AND started_epoch>? ORDER BY started_epoch",
                    (provider, model, now - 60.0),
                ).fetchall()
                if len(recent) >= rpm_limit:
                    wait_s = max(0.05, float(recent[0][0]) + 60.05 - now)
                    con.rollback()
                    deadline = time.time() + wait_s
                    while time.time() < deadline:
                        if stop_event is not None and stop_event.is_set():
                            raise InterruptedError("arrêt demandé")
                        time.sleep(min(0.5, max(0.01, deadline - time.time())))
                    continue
            cur = con.execute(
                "INSERT INTO adjudicator_requests(provider,model,segment_id,started_epoch,status) VALUES(?,?,?,?, 'reserved')",
                (provider, model, segment_id, now),
            )
            req_id = int(cur.lastrowid)
            con.commit()
            return req_id
        finally:
            con.close()


def _finish(db_path: Path, req_id: int, *, status: str, http_status: int | None = None, error: str | None = None) -> None:
    con = connect(db_path)
    try:
        con.execute(
            "UPDATE adjudicator_requests SET status=?,http_status=?,error=?,finished_epoch=? WHERE id=?",
            (status, http_status, error, time.time(), req_id),
        )
        con.commit()
    finally:
        con.close()


def _extract_content(payload: dict) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError(f"Réponse LLM sans choices: {payload!r}")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    chunks.append(text)
        if chunks:
            return "\n".join(chunks)
    raise RuntimeError(f"Réponse LLM sans contenu texte: {payload!r}")


def _parse_json_object(text: str) -> dict:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError(f"Le LLM n'a pas retourné de JSON exploitable: {text[:500]!r}")
        obj = json.loads(raw[start:end + 1])
    if not isinstance(obj, dict):
        raise RuntimeError("La réponse JSON de l'arbitre n'est pas un objet")
    return obj


def _normalize_result(obj: dict) -> dict:
    suggested = str(obj.get("suggested_text") or "").strip()
    if not suggested:
        raise RuntimeError(f"Suggestion LLM vide: {obj!r}")
    conf = obj.get("confidence", "uncertain")
    if isinstance(conf, (int, float)):
        confidence = max(0.0, min(1.0, float(conf)))
        label = "high" if confidence >= 0.8 else "medium" if confidence >= 0.55 else "uncertain"
    else:
        label = str(conf).strip().lower()
        confidence = {"high": 0.9, "medium": 0.65, "low": 0.35, "uncertain": 0.25}.get(label, 0.25)
        if label not in {"high", "medium", "low", "uncertain"}:
            label = "uncertain"
    reason = str(obj.get("reason") or "").strip()[:800]
    uncertain = obj.get("uncertain_tokens") or []
    if isinstance(uncertain, str):
        uncertain = [uncertain]
    uncertain = [str(x).strip() for x in uncertain if str(x).strip()][:20]
    return {
        "suggested_text": suggested,
        "confidence": confidence,
        "confidence_label": label,
        "reason": reason,
        "uncertain_tokens": uncertain,
    }


def adjudicate_chat(
    *,
    db_path: Path,
    segment_id: int,
    provider: str,
    api_key: str,
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    rpm_limit: int,
    rpd_limit: int,
    timeout_s: float,
    stop_event=None,
) -> tuple[dict, dict]:
    """Call an OpenAI-compatible /chat/completions endpoint and return normalized + raw JSON."""
    last_exc: Exception | None = None
    for attempt in range(4):
        req_id = _reserve_request(
            db_path,
            provider=provider,
            model=model,
            segment_id=segment_id,
            rpm_limit=rpm_limit,
            rpd_limit=rpd_limit,
            stop_event=stop_event,
        )
        http_status = None
        try:
            body = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.0,
            }
            with httpx.Client(timeout=timeout_s) as client:
                r = client.post(
                    base_url.rstrip("/") + "/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=body,
                )
            http_status = r.status_code
            if r.status_code in {401, 403}:
                _finish(db_path, req_id, status="auth_error", http_status=r.status_code, error=r.text[:1000])
                raise AdjudicatorAuthError(f"LLM {r.status_code}: authentification/autorisation refusée")
            if r.status_code == 429 or r.status_code >= 500:
                _finish(db_path, req_id, status="retryable_error", http_status=r.status_code, error=r.text[:1000])
                last_exc = AdjudicatorTemporaryError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
            elif r.status_code >= 400:
                _finish(db_path, req_id, status="error", http_status=r.status_code, error=r.text[:1000])
                r.raise_for_status()
            else:
                payload = r.json()
                content = _extract_content(payload)
                normalized = _normalize_result(_parse_json_object(content))
                _finish(db_path, req_id, status="ok", http_status=r.status_code)
                return normalized, payload
        except (AdjudicatorAuthError, AdjudicatorQuotaExceeded, InterruptedError):
            raise
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            _finish(db_path, req_id, status="network_error", http_status=http_status, error=repr(exc))
            last_exc = AdjudicatorTemporaryError(f"réseau LLM: {exc}")
        except AdjudicatorTemporaryError as exc:
            last_exc = exc
        except Exception as exc:
            # Permanent protocol/JSON failures are not retried forever across runs.
            if http_status is None or http_status < 400:
                _finish(db_path, req_id, status="error", http_status=http_status, error=repr(exc))
            raise
        if attempt < 3:
            delay = min(20.0, 1.5 * (2 ** attempt))
            deadline = time.time() + delay
            while time.time() < deadline:
                if stop_event is not None and stop_event.is_set():
                    raise InterruptedError("arrêt demandé")
                time.sleep(min(0.5, max(0.01, deadline - time.time())))
    raise last_exc or AdjudicatorTemporaryError("échec LLM temporaire")
