"""Small rolling windows for local capture. No audio, words or IDs are persisted."""

import json
import math
import threading
import time
from collections import OrderedDict

WINDOW = 100
# Capture and final jobs run in one process. A restart deliberately drops the
# in-flight timestamps: a new boot must never be compared with the previous one.
_pending: OrderedDict[str, float] = OrderedDict()
_lock = threading.Lock()


def now() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def close_clip(aid: str):
    with _lock:
        _pending[aid] = now()
        if len(_pending) > 256:
            _pending.popitem(last=False)


def _values(d, metric):
    row = d.execute(
        "select value from runtime where key=?", ("latency:" + metric,)
    ).fetchone()
    if row:
        try:
            values = json.loads(row[0])
            if isinstance(values, list) and all(
                type(n) is int and n >= 0 for n in values
            ):
                return values[-WINDOW:]
        except (ValueError, TypeError):
            pass
    return []


def observe(d, metric, since):
    ms = round((now() - since) * 1000)
    if ms < 0:
        return
    samples = [*_values(d, metric), ms][-WINDOW:]
    d.execute(
        "insert or replace into runtime values(?,?)",
        ("latency:" + metric, json.dumps(samples)),
    )


def final(d, aid, text):
    with _lock:
        since = _pending.pop(aid, None)
    if since is not None and text.strip():
        observe(d, "tiny_final", since)


def summary(d):
    result = {}
    for metric in ("first_partial", "tiny_final"):
        values = _values(d, metric)
        ordered = sorted(values)
        n = len(values)
        result[metric] = dict(
            count=n,
            last=values[-1] if n else None,
            p50=ordered[math.ceil(n * 0.50) - 1] if n else None,
            p95=ordered[math.ceil(n * 0.95) - 1] if n else None,
        )
    return result
