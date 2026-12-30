from __future__ import annotations

import base64
import json
from typing import Any


def encode_cursor(payload: dict[str, Any]) -> str:
    """Encode an opaque, URL-safe continuation cursor.

    The payload is intentionally an implementation detail. Clients must treat the
    returned token as opaque and send it back unchanged.
    """
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(token: str) -> dict[str, Any]:
    value = str(token or "").strip()
    if not value:
        raise ValueError("invalid_transcript_cursor")
    try:
        padded = value + "=" * (-len(value) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except Exception as exc:
        raise ValueError("invalid_transcript_cursor") from exc
    if not isinstance(payload, dict):
        raise ValueError("invalid_transcript_cursor")
    return payload


def page_payload(items: list[dict[str, Any]], *, limit: int, offset: int, total: int, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "items": items,
        "page": {"limit": int(limit), "offset": int(offset), "total": int(total)},
    }
    result.update(extra)
    return result
