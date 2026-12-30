from __future__ import annotations

import json
import math
import time
from typing import Any

from .config import AppConfig
from .storage import ensure_database_ready


DEFAULT_ENDPOINTS = [
    "/api/v1/health",
    "/api/v1/status",
    "/api/v1/batch/status",
    "/api/v1/capture/state",
    "/api/v1/sessions?limit=50",
]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * pct
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def benchmark_api(
    cfg: AppConfig,
    *,
    endpoints: list[str] | None = None,
    iterations: int = 25,
    warmup: int = 3,
    session_id: int | None = None,
) -> dict[str, Any]:
    """Benchmark reproductible des chemins API GET chauds, sans réseau HTTP.

    Le dispatch in-process isole le coût backend (SQLite, sérialisation métier,
    inventaires, statut runtime) du coût socket/HTTP. Le résultat expose p50/p95/p99
    et la taille JSON du dernier payload pour repérer les endpoints lourds.
    """
    from .api import ApiApplication

    ensure_database_ready(cfg.storage.database_path)
    app = ApiApplication(cfg)
    routes = [str(x).strip() for x in (endpoints or DEFAULT_ENDPOINTS) if str(x).strip()]
    if session_id is not None:
        sid = int(session_id)
        for target in (
            f"/api/v1/sessions/{sid}/transcript?view=segments",
            f"/api/v1/sessions/{sid}/transcript?view=segments&limit=200",
        ):
            if target not in routes:
                routes.append(target)
    n = max(1, int(iterations))
    w = max(0, int(warmup))
    results: list[dict[str, Any]] = []

    for target in routes:
        for _ in range(w):
            app.dispatch("GET", target)
        elapsed_ms: list[float] = []
        last_status = 0
        last_bytes = 0
        for _ in range(n):
            started = time.perf_counter_ns()
            response = app.dispatch("GET", target)
            elapsed_ms.append((time.perf_counter_ns() - started) / 1_000_000.0)
            last_status = int(response.status)
            try:
                last_bytes = len(json.dumps(response.body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            except Exception:
                last_bytes = len(str(response.body).encode("utf-8"))
        results.append({
            "method": "GET",
            "target": target,
            "status": last_status,
            "iterations": n,
            "response_bytes": last_bytes,
            "latency_ms": {
                "min": round(min(elapsed_ms), 3),
                "p50": round(_percentile(elapsed_ms, 0.50), 3),
                "p95": round(_percentile(elapsed_ms, 0.95), 3),
                "p99": round(_percentile(elapsed_ms, 0.99), 3),
                "max": round(max(elapsed_ms), 3),
            },
        })

    ranking = sorted(results, key=lambda x: float(x["latency_ms"]["p95"]), reverse=True)
    return {
        "schema": "ambient.api-benchmark.v1",
        "mode": "in_process_dispatch",
        "iterations": n,
        "warmup": w,
        "endpoints": results,
        "ranking_by_p95": [x["target"] for x in ranking],
    }
