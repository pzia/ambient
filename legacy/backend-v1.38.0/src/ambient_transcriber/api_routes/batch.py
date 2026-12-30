from __future__ import annotations

from typing import Any

from ..batch import batch_status, enqueue_all_closed_sessions, enqueue_session_batch
from .base import ApiResponse, api_error


def dispatch(app: Any, method: str, path: str, qs: dict[str, list[str]], body: Any, max_page: int) -> ApiResponse | None:
    cfg = app.cfg
    if path == "/api/v1/batch/status" and method == "GET":
        return ApiResponse(body=batch_status(cfg))
    if path == "/api/v1/batch/enqueue" and method == "POST":
        if not isinstance(body, dict):
            body = {}
        force = bool(body.get("force", False))
        session_ids = body.get("session_ids")
        if session_ids is not None:
            if not isinstance(session_ids, list) or not session_ids:
                return api_error("invalid_batch_session_ids", "session_ids doit être une liste non vide")
            created = []
            errors = []
            for raw in session_ids:
                try:
                    created.append(enqueue_session_batch(cfg, int(raw), force=force))
                except (KeyError, ValueError, TypeError) as exc:
                    errors.append({"session_id": raw, "error": str(exc)})
            return ApiResponse(status=202, body={"created": created, "errors": errors})
        try:
            limit = int(body.get("limit") or cfg.batch.max_enqueue_per_scan)
        except (TypeError, ValueError):
            return api_error("invalid_batch_limit", "limit invalide")
        return ApiResponse(status=202, body=enqueue_all_closed_sessions(cfg, force=force, limit=max(1, limit)))
    if path == "/api/v1/batch/run-now" and method == "POST":
        if not isinstance(body, dict) or body.get("session_id") is None:
            return api_error("invalid_batch_run_now_request", "session_id est requis")
        try:
            session_id = int(body["session_id"])
            result = enqueue_session_batch(
                cfg, session_id, force=bool(body.get("force_new_version", False)), run_now=True
            )
            result["accepted"] = True
            result["run_now"] = True
            return ApiResponse(status=202, body=result)
        except KeyError:
            return api_error("session_not_found", "Session introuvable", status=404)
        except (ValueError, TypeError) as exc:
            code = str(exc)
            conflict = {"session_not_closed", "batch_active_conflict"}
            return api_error(code if code else "invalid_batch_run_now_request", code, status=409 if code in conflict else 400)
    return None
