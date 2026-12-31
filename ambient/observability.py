"""Journaux structurés expurgés (#96).

JSONL sur stderr, collecté par journald. Champs normalisés : ``event``,
``level``, ``timestamp`` (UTC), ``component``, ``version``, ``ids`` de
corrélation (session/job/asset), ``duration_ms`` et ``error_code`` stable.

Les transcripts, secrets, chemins privés et contenus utilisateurs sont
exclus par défaut : les clés sensibles sont expurgées et les valeurs
ressemblant à un chemin privé, un bearer ou un JWT sont masquées.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from typing import Any

VERSION = "2.0.0-alpha.3"

# Clés jamais journalisées : contenus privés, transcripts ou secrets.
SENSITIVE_KEYS = frozenset(
    {
        "text",
        "transcript",
        "body",
        "prompt",
        "secret",
        "token",
        "key",
        "password",
        "passwd",
        "authorization",
        "cookie",
        "content",
        "audio",
        "pcm",
        "events",
        "result",
        "filename",
        "file",
        "path",
        "data",
        "error",
        "message",
        "exception",
        "traceback",
        "headers",
        "url",
    }
)

_PRIVATE_PATH = re.compile(r"^(/(home|root|run/media|mnt|media|Users)/|~/)")
_BEARER = re.compile(r"bearer\s+\S+", re.IGNORECASE)
_JWT = re.compile(r"^eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.")


def _redact_value(key: str, value: Any) -> Any:
    if key.lower() in SENSITIVE_KEYS:
        return "[redacted]"
    if isinstance(value, str):
        if _PRIVATE_PATH.match(value) or _BEARER.search(value) or _JWT.match(value):
            return "[redacted]"
    elif isinstance(value, dict):
        return {k: _redact_value(k, v) for k, v in value.items()}
    elif isinstance(value, (list, tuple)):
        return [_redact_value(key, v) for v in value]
    return value


def log_event(
    event: str,
    level: str = "info",
    component: str = "",
    ids: dict | None = None,
    duration_ms: float | None = None,
    error_code: str | None = None,
    **extra: Any,
) -> None:
    """Émet un record JSONL structured expurgé sur stderr."""
    record: dict[str, Any] = {
        "event": event,
        "level": level,
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "component": component,
        "version": VERSION,
    }
    if ids:
        record["ids"] = _redact_value("ids", dict(ids))
    if duration_ms is not None:
        record["duration_ms"] = round(float(duration_ms), 1)
    if error_code:
        record["error_code"] = error_code
    for k, v in extra.items():
        record[k] = _redact_value(k, v)
    print(json.dumps(record, ensure_ascii=False), file=sys.stderr, flush=True)
