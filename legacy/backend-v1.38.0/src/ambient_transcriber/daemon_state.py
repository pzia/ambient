from __future__ import annotations

import os
import threading
from typing import Any

from .util import now_iso

class DaemonState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.data: dict[str, Any] = {
            "running": True,
            "pid": os.getpid(),
            "started_at": now_iso(),
            "paused": False,
            "current_session_id": None,
            "capture_streams": {},
            "counters": {
                "audio_segments": 0,
                "vad_regions": 0,
                "asr_chunks": 0,
                "transcriptions": 0,
                "duplicates": 0,
                "errors": 0,
                "stream_opens": 0,
                "batch_transcriptions": 0,
                "stream_closes": 0,
                "dropped_segments": 0,
                "capture_stalls": 0,
                "capture_restarts": 0,
                "missing_audio_jobs": 0,
                "stt_segments_suppressed": 0,
                "stt_chunks_suppressed": 0,
            },
            "last_error": None,
        }

    def set(self, key: str, value: Any) -> None:
        with self.lock:
            self.data[key] = value

    def capture_stream(self, key: str, value: dict[str, Any] | None) -> None:
        with self.lock:
            streams = self.data.setdefault("capture_streams", {})
            if value is None:
                streams.pop(key, None)
            else:
                streams[key] = value

    def inc(self, key: str, amount: int = 1) -> None:
        with self.lock:
            counters = self.data.setdefault("counters", {})
            counters[key] = int(counters.get(key, 0)) + amount

    def error(self, message: str) -> None:
        with self.lock:
            self.data["last_error"] = message[:1000]
            counters = self.data.setdefault("counters", {})
            counters["errors"] = int(counters.get("errors", 0)) + 1

    def observe_asr(self, *, job_id: int, payload: dict[str, Any], provider_latency_ms: int) -> None:
        with self.lock:
            stats = self.data.setdefault("asr", {
                "completed_chunks": 0,
                "input_audio_seconds_total": 0.0,
                "fresh_audio_seconds_total": 0.0,
                "provider_seconds_total": 0.0,
            })
            stats["completed_chunks"] = int(stats.get("completed_chunks", 0)) + 1
            input_s = max(0.0, float(payload.get("asr_input_duration_ms") or 0) / 1000.0)
            fresh_s = max(0.0, float(payload.get("asr_fresh_duration_ms") or 0) / 1000.0)
            provider_s = max(0.0, provider_latency_ms / 1000.0)
            stats["input_audio_seconds_total"] = round(float(stats.get("input_audio_seconds_total", 0.0)) + input_s, 3)
            stats["fresh_audio_seconds_total"] = round(float(stats.get("fresh_audio_seconds_total", 0.0)) + fresh_s, 3)
            stats["provider_seconds_total"] = round(float(stats.get("provider_seconds_total", 0.0)) + provider_s, 3)
            count = max(1, int(stats["completed_chunks"]))
            stats["avg_input_seconds"] = round(float(stats["input_audio_seconds_total"]) / count, 3)
            stats["avg_fresh_seconds"] = round(float(stats["fresh_audio_seconds_total"]) / count, 3)
            stats["avg_provider_latency_ms"] = round(float(stats["provider_seconds_total"]) * 1000 / count)
            stats["last"] = {
                "job_id": job_id,
                "input_duration_ms": int(payload.get("asr_input_duration_ms") or 0),
                "fresh_duration_ms": int(payload.get("asr_fresh_duration_ms") or 0),
                "vad_region_count": int(payload.get("asr_vad_region_count") or 0),
                "leading_overlap_ms": int(payload.get("leading_overlap_ms") or 0),
                "context_bridge_ms": int(payload.get("asr_context_bridge_ms") or 0),
                "buffer_wait_ms": int(payload.get("asr_buffer_wait_ms") or 0),
                "flush_reason": payload.get("asr_flush_reason"),
                "provider_latency_ms": provider_latency_ms,
                "realtime_factor": round(provider_s / input_s, 3) if input_s > 0 else None,
                "completed_at": now_iso(),
            }

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            import copy
            return copy.deepcopy(self.data)
