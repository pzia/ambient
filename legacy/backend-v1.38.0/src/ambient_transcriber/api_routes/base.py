from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class ApiResponse:
    status: int = 200
    body: Any = None
    headers: dict[str, str] | None = None


def query_int(qs: dict[str, list[str]], name: str, default: int, *, minimum: int = 0, maximum: int | None = None) -> int:
    try:
        value = int(qs.get(name, [str(default)])[0])
    except (ValueError, TypeError):
        raise ValueError(f"Paramètre entier invalide: {name}")
    value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def query_bool(qs: dict[str, list[str]], name: str, default: bool = False) -> bool:
    raw = qs.get(name, ["true" if default else "false"])[0].lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Paramètre booléen invalide: {name}")


def api_error(code: str, message: str, *, status: int = 400, details: Any = None) -> ApiResponse:
    payload: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        payload["error"]["details"] = details
    return ApiResponse(status=status, body=payload)
