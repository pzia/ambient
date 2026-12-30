from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path
from unittest import mock

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.storage import (
    SCHEMA_VERSION,
    capture_source_preferences,
    create_session,
    create_session_audio_archive,
    get_session_audio_archive,
    initialize_database,
    set_capture_source_preferences,
    register_audio_stream,
    enqueue_audio_job,
    speech_backlog_status,
    connection,
)
from ambient_transcriber.retention import SessionAudioRetentionManager
from ambient_transcriber.reprocessing import plan_audio_reprocess
from ambient_transcriber.stt_routing import HybridSTTRouter


def _cfg(root: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.storage.database_path = root / "db.sqlite3"
    cfg.storage.hot_root = root / "hot"
    cfg.storage.archive_root = root / "archive"
    cfg.storage.retained_audio_path = root / "archive" / "retained-audio"
    cfg.storage.retained_audio_staging_path = root / "hot" / "retained-audio-staging"
    cfg.audio.temp_root = root / "runtime"
    initialize_database(cfg.storage.database_path)
    return cfg


def test_schema_v18():
    assert SCHEMA_VERSION == 25


def test_hot_cold_storage_derivation():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cfgp = root / "config.toml"
        cfgp.write_text(
            '[storage]\n'
            f'hot_root = "{root / "ssd"}"\n'
            f'archive_root = "{root / "usb"}"\n'
            'archive_on_close = true\n',
            encoding="utf-8",
        )
        cfg = load_config(cfgp)
        assert cfg.storage.database_path == root / "ssd" / "transcriber.sqlite3"
        assert cfg.storage.retained_audio_path == root / "usb" / "retained-audio"
        assert cfg.storage.retained_audio_staging_path == root / "ssd" / "retained-audio-staging"
        assert cfg.storage.archive_on_close is True


def test_capture_source_preferences_are_persistent_and_atomic():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        out = set_capture_source_preferences(cfg.storage.database_path, [
            {"key": "input:mic-a", "enabled": True},
            {"key": "input:mic-b", "enabled": False},
        ])
        assert out == {"input:mic-a": True, "input:mic-b": False}
        assert capture_source_preferences(cfg.storage.database_path) == out


class _FakeBackend:
    def __init__(self, name: str): self.name = name; self.calls = 0
    def ready(self): return True
    def transcribe(self, audio_path, *, model, language, response_format):
        self.calls += 1
        return {"text": self.name, "segments": []}
    def snapshot(self): return {"id": self.name, "ready": True}
    def engine_name(self): return self.name


def test_hybrid_router_offloads_and_recovers():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        cfg.speech.backend = "local_whisper"
        cfg.speech.routing.mode = "hybrid"
        cfg.speech.provider_model = "openai/whisper-large-v3"
        cfg.speech.routing.offload_after_audio_seconds = 30
        cfg.speech.routing.offload_after_oldest_seconds = 999
        cfg.speech.routing.recover_below_audio_seconds = 5
        local = _FakeBackend("local")
        overflow = _FakeBackend("provider")
        with mock.patch("ambient_transcriber.stt_routing.create_stt_backend", return_value=overflow), \
             mock.patch("ambient_transcriber.stt_routing.get_provider_block", return_value=None), \
             mock.patch("ambient_transcriber.stt_routing.speech_backlog_status", side_effect=[
                 {"pending_audio_seconds": 40, "oldest_pending_age_seconds": 1},
                 {"pending_audio_seconds": 3, "oldest_pending_age_seconds": 1},
             ]):
            router = HybridSTTRouter(cfg, local)
            _, backend1, info1, _ = router.transcribe(Path(__file__), model="x", language="fr", response_format="json")
            _, backend2, info2, _ = router.transcribe(Path(__file__), model="x", language="fr", response_format="json")
        assert backend1 is overflow and info1["route"] == "overflow-provider"
        assert backend2 is local and info2["route"] == "local"


def test_reprocess_can_filter_archives_by_source_key():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root)
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at="2026-09-03T10:00:00+00:00")
        files = []
        for idx, (kind, node) in enumerate((("microphone", "mic-a"), ("microphone", "mic-b")), 1):
            f = root / f"{idx}.wav"
            import wave
            with wave.open(str(f), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 16000)
            files.append(f)
            aid = create_session_audio_archive(cfg.storage.database_path, session_id=sid, stream_id=None, source_kind=kind, source_node=node, audio_path=str(f), started_at="2026-09-03T10:00:00+00:00")
            from ambient_transcriber.storage import update_session_audio_archive
            update_session_audio_archive(cfg.storage.database_path, aid, duration_ms=1000, size_bytes=f.stat().st_size, state="retained")
        plan = plan_audio_reprocess(cfg, sid, {"processing": "stt", "strategy": "append", "source_keys": ["input:mic-a"]})
        assert len(plan["archive_ids"]) == 1
        assert plan["source_keys"] == ["input:mic-a"]


def test_retention_stages_hot_then_moves_to_archive_on_close():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root)
        cfg.storage.archive_on_close = True
        cfg.audio.session_retention.mode = "all"
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at="2026-09-03T10:00:00+00:00")
        mgr = SessionAudioRetentionManager(cfg)
        stream_id = register_audio_stream(cfg.storage.database_path, stream_key="test", endpoint_key="input:mic-a", device_key="dev", device_label="Mic", direction="input", kind="microphone", node_name="mic-a", reasons=("test",), applications=(), metadata={})
        start = datetime.fromisoformat("2026-09-03T10:00:00+00:00")
        assert mgr.backfill_first_segment(sid, stream_id, source_kind="microphone", source_node="mic-a", pcm=b"\0\0" * 1600, started_at=start, ended_at=start)
        writer = mgr.writers[(sid, stream_id)]
        hot_path = writer.path
        archive_id = writer.archive_id
        assert str(hot_path).startswith(str(cfg.storage.retained_audio_staging_path))
        mgr.close_stream(stream_id)
        row = get_session_audio_archive(cfg.storage.database_path, archive_id)
        assert row is not None
        cold_path = Path(row["audio_path"])
        assert cold_path.is_file()
        assert str(cold_path).startswith(str(cfg.storage.retained_audio_path))
        assert not hot_path.exists()


def test_hybrid_router_resolves_provider_model_from_named_target():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        cfg.speech.backend = "local_whisper"
        cfg.speech.routing.mode = "hybrid"
        cfg.speech.routing.overflow_provider = "main"
        cfg.speech.provider_model = ""
        cfg.speech.models = {
            "albert": {"backend": "provider", "provider": "main", "model": "openai/whisper-large-v3"}
        }
        local = _FakeBackend("local")
        overflow = _FakeBackend("provider")
        captured = {}
        def factory(cloned):
            captured["provider"] = cloned.speech.provider
            captured["model"] = cloned.speech.provider_model
            return overflow
        with mock.patch("ambient_transcriber.stt_routing.create_stt_backend", side_effect=factory):
            router = HybridSTTRouter(cfg, local)
        assert router.overflow is overflow
        assert captured == {"provider": "main", "model": "openai/whisper-large-v3"}
        assert router.snapshot()["overflow_config_error"] is None


def test_hybrid_router_reports_missing_overflow_model():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        cfg.speech.backend = "local_whisper"
        cfg.speech.routing.mode = "hybrid"
        cfg.speech.provider_model = ""
        cfg.speech.models = {}
        router = HybridSTTRouter(cfg, _FakeBackend("local"))
        snap = router.snapshot()
        assert snap["overflow"] is None
        assert snap["overflow_config_error"] == "overflow_model_missing"


def test_capture_source_preferences_api_and_routing_status():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        cfg.speech.backend = "local_whisper"
        cfg.speech.routing.mode = "hybrid"
        app = ApiApplication(cfg)
        inventory = [{"key": "input:mic-a", "effective_enabled": False}]
        with mock.patch("ambient_transcriber.api.capture_source_inventory", return_value=inventory), \
             mock.patch("ambient_transcriber.api.targets_snapshot", return_value={"sources": inventory, "targets": []}), \
             mock.patch("ambient_transcriber.api.read_status", return_value={}):
            got = app.dispatch("GET", "/api/v1/capture-sources")
            assert got.status == 200 and got.body["items"][0]["key"] == "input:mic-a"
            patched = app.dispatch("PATCH", "/api/v1/capture-sources/preferences", body={
                "preferences": [{"key": "input:mic-a", "enabled": False}]
            })
            assert patched.status == 200 and patched.body["preferences"] == {"input:mic-a": False}
            routing = app.dispatch("GET", "/api/v1/stt/routing")
            assert routing.status == 200 and routing.body["mode"] == "hybrid"
            assert "backlog" in routing.body


def test_openapi_114_contains_performance_routes():
    import json
    spec = json.loads((Path(__file__).parents[1] / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    assert spec["info"]["version"] == "1.29.0"
    assert "/api/v1/capture-sources" in spec["paths"]
    assert "/api/v1/capture-sources/preferences" in spec["paths"]
    assert "/api/v1/stt/routing" in spec["paths"]
    assert "source_keys" in spec["components"]["schemas"]["AudioReprocessRequest"]["properties"]


def test_backlog_pressure_counts_running_claimed_jobs():
    with tempfile.TemporaryDirectory() as td:
        cfg = _cfg(Path(td))
        pending = enqueue_audio_job(cfg.storage.database_path, session_id=create_session(
            cfg.storage.database_path, origin="technical_probe", started_at="2026-09-03T10:00:00+00:00"
        ), payload={"asr_fresh_duration_ms": 20000})
        running = enqueue_audio_job(cfg.storage.database_path, session_id=1, payload={"asr_fresh_duration_ms": 30000})
        with connection(cfg.storage.database_path) as con:
            con.execute("UPDATE processing_jobs SET state='running' WHERE id=?", (running,))
        snap = speech_backlog_status(cfg.storage.database_path)
        assert snap["pending_chunks"] == 1
        assert snap["running_chunks"] == 1
        assert snap["pending_audio_seconds"] == 20.0
        assert snap["running_audio_seconds"] == 30.0
        assert snap["work_audio_seconds"] == 50.0
