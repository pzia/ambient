from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import TextIO

from .util import ensure_parent, now_iso


def _write_event(handle: TextIO, event: object) -> None:
    payload = {"observed_at": now_iso(), "event": event}
    handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    handle.flush()


def supervise_pipewire(log_path: Path, *, max_seconds: float | None = None) -> int:
    ensure_parent(log_path)
    started = time.monotonic()
    process = subprocess.Popen(
        ["pw-dump", "--monitor", "--no-colors"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None
    decoder = json.JSONDecoder()
    buffer = ""
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            while True:
                if max_seconds is not None and time.monotonic() - started >= max_seconds:
                    break
                chunk = process.stdout.read(4096)
                if not chunk:
                    if process.poll() is not None:
                        break
                    time.sleep(0.1)
                    continue
                buffer += chunk
                while buffer:
                    stripped = buffer.lstrip()
                    whitespace = len(buffer) - len(stripped)
                    try:
                        event, index = decoder.raw_decode(stripped)
                    except json.JSONDecodeError:
                        break
                    _write_event(handle, event)
                    buffer = stripped[index:]
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        if buffer.strip():
            with log_path.open("a", encoding="utf-8") as handle:
                _write_event(handle, {"unparsed": buffer[-2000:]})
    return process.returncode or 0
