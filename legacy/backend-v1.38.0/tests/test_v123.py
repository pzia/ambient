from __future__ import annotations

import tempfile
import wave
from pathlib import Path

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.hallucination_guard import filter_response
from ambient_transcriber.storage import add_session_event, create_session, hallucination_guard_stats, initialize_database


def _cfg(root: Path) -> AppConfig:
    cfg = AppConfig()
    cfg.storage.database_path = root / "db.sqlite3"
    cfg.audio.temp_root = root / "runtime"
    initialize_database(cfg.storage.database_path)
    return cfg


def _wav(path: Path, value: int = 0, seconds: float = 1.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sample = int(value).to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(sample * int(16000 * seconds))


def test_known_subtitle_credit_is_suppressed_with_weak_whisper_signal():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); audio = root / "silence.wav"; _wav(audio)
        response = {
            "text": "Sous-titrage ST' 501",
            "segments": [{
                "id": 1, "start": 0, "end": 1, "text": "Sous-titrage ST' 501",
                "no_speech_prob": 0.92, "avg_logprob": -1.7,
            }],
        }
        filtered, discarded = filter_response(
            cfg, response=response, audio_path=audio,
            job_payload={"speech_frames": 2, "total_frames": 20},
            stt_engine="local_whisper:faster-whisper:small",
        )
        assert filtered["segments"] == []
        assert filtered["text"] == ""
        assert discarded[0]["discarded_reason"] == "known_whisper_hallucination"
        assert discarded[0]["pattern_id"] == "subtitle_credit_st501"


def test_generic_subtitling_sentence_is_not_filtered():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); audio = root / "silence.wav"; _wav(audio)
        response = {"text": "Nous allons parler du sous-titrage aujourd'hui.", "segments": [{"start": 0, "end": 1, "text": "Nous allons parler du sous-titrage aujourd'hui.", "no_speech_prob": 0.99}]}
        filtered, discarded = filter_response(cfg, response=response, audio_path=audio, job_payload={}, stt_engine="local_whisper:faster-whisper:small")
        assert discarded == []
        assert filtered["text"] == response["text"]


def test_punctuation_only_output_is_dropped_but_only_for_whisper():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); audio = root / "silence.wav"; _wav(audio)
        response = {"text": "...", "segments": [{"start": 0, "end": 1, "text": "..."}]}
        filtered, discarded = filter_response(cfg, response=response, audio_path=audio, job_payload={}, stt_engine="local_whisper:faster-whisper:small")
        assert filtered["segments"] == [] and discarded[0]["discarded_reason"] == "non_lexical_output"
        untouched, none = filter_response(cfg, response=response, audio_path=audio, job_payload={}, stt_engine="local_moss:moss-transcribe.cpp:q5.gguf")
        assert none == [] and untouched["text"] == "..."


def test_known_credit_without_weak_signal_is_kept_in_conservative_mode():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root); audio = root / "voice.wav"; _wav(audio, value=12000)
        response = {"text": "Sous-titrage Société Radio-Canada", "segments": [{"start": 0, "end": 1, "text": "Sous-titrage Société Radio-Canada", "no_speech_prob": 0.01, "avg_logprob": -0.1, "words": [{"word": "Sous", "probability": 0.99}]}]}
        filtered, discarded = filter_response(cfg, response=response, audio_path=audio, job_payload={"speech_frames": 20, "total_frames": 20}, stt_engine="openai/whisper-large-v3")
        assert discarded == []
        assert filtered["segments"]


def test_guard_status_is_persistent_and_api_visible():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root)
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at="2026-09-03T20:00:00+00:00")
        add_session_event(cfg.storage.database_path, session_id=sid, event_type="stt_segment_discarded", detail={
            "job_id": 42, "discarded_reason": "known_whisper_hallucination", "pattern_id": "subtitle_credit_st501", "text": "Sous-titrage ST' 501"
        })
        stats = hallucination_guard_stats(cfg.storage.database_path, session_id=sid)
        assert stats["suppressed_segments"] == 1
        assert stats["suppressed_chunks"] == 1
        assert stats["by_pattern"]["subtitle_credit_st501"] == 1
        res = ApiApplication(cfg).dispatch("GET", f"/api/v1/stt/hallucination-guard?session_id={sid}&limit=10")
        assert res.status == 200
        assert res.body["enabled"] is True
        assert res.body["suppressed_segments"] == 1
        assert res.body["recent"][0]["discarded_reason"] == "known_whisper_hallucination"


def test_guard_config_can_be_overridden():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td); path = root / "config.toml"
        path.write_text("[speech.hallucination_guard]\nenabled=false\nmax_speech_ratio=0.2\n", encoding="utf-8")
        cfg = load_config(path)
        assert cfg.speech.hallucination_guard.enabled is False
        assert cfg.speech.hallucination_guard.max_speech_ratio == 0.2


def test_openapi_115_contains_hallucination_guard():
    import json
    import yaml
    root = Path(__file__).resolve().parents[1]
    js = json.loads((root / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    ya = yaml.safe_load((root / "contracts" / "openapi.yaml").read_text(encoding="utf-8"))
    assert js == ya
    assert js["info"]["version"] == "1.29.0"
    assert "/api/v1/stt/hallucination-guard" in js["paths"]
    assert "SttHallucinationGuardStatus" in js["components"]["schemas"]


def test_processing_worker_does_not_persist_known_whisper_hallucination():
    import threading
    import time
    from unittest import mock
    from datetime import datetime, timezone
    from ambient_transcriber.daemon import DaemonState, ProcessingWorker
    from ambient_transcriber.storage import enqueue_audio_job, get_session, queue_stats

    with tempfile.TemporaryDirectory() as td:
        root = Path(td); cfg = _cfg(root)
        cfg.speech.backend = "provider"; cfg.speech.model = "openai/whisper-large-v3"
        cfg.daemon.delete_audio_after_processing = False
        started = datetime.now(timezone.utc).isoformat()
        sid = create_session(cfg.storage.database_path, origin="live_capture", started_at=started)
        audio = root / "x.wav"; _wav(audio)
        enqueue_audio_job(cfg.storage.database_path, session_id=sid, payload={
            "audio_path": str(audio), "source_kind": "microphone", "source_node": "fake",
            "capture_started_at": started, "speech_frames": 1, "total_frames": 20,
            "asr_input_duration_ms": 1000, "asr_fresh_duration_ms": 1000, "asr_vad_region_count": 1,
        })
        provider = mock.Mock()
        provider.ready.return_value = True
        provider.snapshot.return_value = {"id": "provider", "state": "closed"}
        provider.engine_name.return_value = "openai/whisper-large-v3"
        provider.transcribe.return_value = {"text": "Sous-titrage Société Radio-Canada", "segments": [{
            "start": 0, "end": 1, "text": "Sous-titrage Société Radio-Canada", "no_speech_prob": 0.95,
        }]}
        stop = threading.Event(); state = DaemonState(); worker = ProcessingWorker(cfg, stop, state, provider)
        worker.start()
        deadline = time.time() + 3
        while time.time() < deadline and queue_stats(cfg.storage.database_path).get("done", 0) < 1:
            time.sleep(0.03)
        stop.set(); worker.join(timeout=2)
        detail = get_session(cfg.storage.database_path, sid)
        assert detail["segments"] == []
        discarded = [e for e in detail["events"] if e["event_type"] == "stt_segment_discarded"]
        assert len(discarded) == 1
        assert state.snapshot()["counters"]["stt_segments_suppressed"] == 1
