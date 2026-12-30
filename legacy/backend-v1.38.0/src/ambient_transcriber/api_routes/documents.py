from __future__ import annotations

from typing import Any

from ..document_jobs import get_document_generation_job, list_document_generation_jobs
from .base import ApiResponse, api_error, query_int


def dispatch(app: Any, method: str, path: str, qs: dict[str, list[str]], body: Any, max_page: int) -> ApiResponse | None:
    db = app.cfg.storage.database_path
    parts = [p for p in path.split("/") if p]

    if len(parts) == 5 and parts[:3] == ["api", "v1", "sessions"] and parts[4] == "document-jobs" and method == "GET":
        try:
            session_id = int(parts[3])
            limit = query_int(qs, "limit", 100, minimum=1, maximum=max_page)
            offset = query_int(qs, "offset", 0, minimum=0)
        except ValueError as exc:
            return api_error("invalid_query", str(exc))
        result = list_document_generation_jobs(db, session_id=session_id, limit=limit, offset=offset)
        result["session_id"] = session_id
        return ApiResponse(body=result)

    if len(parts) == 4 and parts[:3] == ["api", "v1", "document-jobs"] and method == "GET":
        item = get_document_generation_job(db, str(parts[3]))
        return ApiResponse(body=item) if item else api_error("document_job_not_found", "Job documentaire introuvable", status=404)

    return None
