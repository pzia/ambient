from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import add_session_event, create_session, initialize_database, stt_routing_stats


def _cfg(root: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.storage.database_path = root / "db.sqlite3"
    cfg.audio.temp_root = root / "runtime"
    cfg.speech.routing.mode = "hybrid"
    cfg.speech.routing.overflow_provider = "main"
    initialize_database(cfg.storage.database_path)
    return cfg


def _event(db: Path, sid: int, *, route: str, reason: str, fresh_ms: int, input_ms: int, words: int | None, chars: int | None, latency_ms: int = 1000) -> None:
    detail = {
        "job_id": fresh_ms,
        "fresh_duration_ms": fresh_ms,
        "input_duration_ms": input_ms,
        "provider_latency_ms": latency_ms,
        "stt_route": route,
        "stt_route_reason": reason,
        "stt_engine": "provider" if route == "overflow-provider" else "local_whisper:faster-whisper:small",
        "realtime_factor": latency_ms / input_ms if input_ms else None,
    }
    if words is not None:
        detail["output_word_count"] = words
    if chars is not None:
        detail["output_char_count"] = chars
    add_session_event(db, session_id=sid, event_type="asr_chunk_transcribed", detail=detail)


def test_routing_stats_percentages_and_transitions():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at="2026-09-04T05:00:00+00:00")
        _event(cfg.storage.database_path, sid, route="local", reason="fixed", fresh_ms=10000, input_ms=11000, words=100, chars=500)
        _event(cfg.storage.database_path, sid, route="overflow-provider", reason="backlog-threshold", fresh_ms=5000, input_ms=6000, words=50, chars=250)
        _event(cfg.storage.database_path, sid, route="overflow-provider", reason="backlog-threshold", fresh_ms=5000, input_ms=6000, words=50, chars=250)
        _event(cfg.storage.database_path, sid, route="local", reason="backlog-recovered", fresh_ms=10000, input_ms=11000, words=100, chars=500)

        stats = stt_routing_stats(cfg.storage.database_path, session_id=sid)
        assert stats["total"]["chunks"] == 4
        assert stats["local"]["audio_seconds"] == 20.0
        assert stats["overflow"]["audio_seconds"] == 10.0
        assert stats["percentages"]["overflow_chunks"] == 50.0
        assert stats["percentages"]["overflow_audio"] == 33.333
        assert stats["percentages"]["overflow_words"] == 33.333
        assert stats["text_metrics"]["complete"] is True
        assert stats["overflow_reasons"] == {"backlog-threshold": 2}
        assert stats["transitions"] == {"to_overflow": 1, "to_local": 1}
        assert stats["recent"][0]["route"] == "local"


def test_routing_stats_reports_legacy_text_coverage():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at="2026-09-04T05:00:00+00:00")
        _event(cfg.storage.database_path, sid, route="local", reason="fixed", fresh_ms=1000, input_ms=1000, words=None, chars=None)
        _event(cfg.storage.database_path, sid, route="overflow-provider", reason="backlog-threshold", fresh_ms=1000, input_ms=1000, words=10, chars=40)
        stats = stt_routing_stats(cfg.storage.database_path, session_id=sid)
        assert stats["text_metrics"]["complete"] is False
        assert stats["text_metrics"]["coverage_chunks"] == 1
        assert stats["text_metrics"]["coverage_percent"] == 50.0
        # La métrique texte reste explicitement partielle, mais ne casse pas l'API.
        assert stats["percentages"]["overflow_words"] == 100.0


def test_routing_stats_api():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at="2026-09-04T05:00:00+00:00")
        _event(cfg.storage.database_path, sid, route="local", reason="fixed", fresh_ms=3000, input_ms=3000, words=20, chars=100)
        _event(cfg.storage.database_path, sid, route="overflow-provider", reason="backlog-threshold", fresh_ms=1000, input_ms=1000, words=10, chars=50)
        res = ApiApplication(cfg).dispatch("GET", f"/api/v1/stt/routing/stats?session_id={sid}&limit=1")
        assert res.status == 200
        assert res.body["mode"] == "hybrid"
        assert res.body["session_id"] == sid
        assert res.body["percentages"]["overflow_audio"] == 25.0
        assert res.body["percentages"]["overflow_words"] == 33.333
        assert len(res.body["recent"]) == 1


def test_openapi_116_contains_routing_stats():
    import yaml
    root = Path(__file__).resolve().parents[1]
    js = json.loads((root / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    ya = yaml.safe_load((root / "contracts" / "openapi.yaml").read_text(encoding="utf-8"))
    assert js == ya
    assert js["info"]["version"] == "1.29.0"
    assert "/api/v1/stt/routing/stats" in js["paths"]
    assert "SttRoutingStats" in js["components"]["schemas"]
