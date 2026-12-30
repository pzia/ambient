from __future__ import annotations

import json
import logging
import sys
from typing import Any

_CONFIGURED = False

def configure_logging() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    root = logging.getLogger("ambient_transcriber")
    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False
    _CONFIGURED = True

def logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(f"ambient_transcriber.{name}")

def log_event(log: logging.Logger, level: int, event: str, **fields: Any) -> None:
    payload = {"event": event, **{k: v for k, v in fields.items() if v is not None}}
    log.log(level, json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))
