from __future__ import annotations

from typing import Any

from .base import ApiResponse
from . import runtime, stt, batch, documents

_ROUTE_GROUPS = (runtime.dispatch, stt.dispatch, batch.dispatch, documents.dispatch)


def dispatch_modular(app: Any, method: str, path: str, qs: dict[str, list[str]], body: Any, max_page: int) -> ApiResponse | None:
    """Dispatch extracted API route families in stable order.

    Session/speaker/document routes remain in the legacy dispatcher for now; the
    registry is deliberately additive so later CCRs can move domains one by one.
    """
    for group in _ROUTE_GROUPS:
        response = group(app, method, path, qs, body, max_page)
        if response is not None:
            return response
    return None
