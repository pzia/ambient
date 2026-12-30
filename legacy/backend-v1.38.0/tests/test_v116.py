from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication, _openapi_spec
from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.storage import initialize_database
from ambient_transcriber.stt_backends import FasterWhisperSTTBackend, MossSTTBackend, normalize_moss_payload, stt_backend_catalog


class _Word:
    start = 0.1
    end = 0.4
    word = " Bonjour"
    probability = 0.98


class _Segment:
    id = 7
    start = 0.0
    end = 1.2
    text = " Bonjour monde"
    words = [_Word()]


class _Info:
    language = "fr"
    language_probability = 0.99
    duration = 1.2


class _FakeWhisperModel:
    init_args = None
    transcribe_args = None

    def __init__(self, model, **kwargs):
        type(self).init_args = (model, kwargs)

    def transcribe(self, audio, **kwargs):
        type(self).transcribe_args = (audio, kwargs)
        return iter([_Segment()]), _Info()


class V116Tests(unittest.TestCase):
    def test_nested_local_stt_config(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.toml"
            path.write_text(
                "[speech]\n"
                "backend = \"local_whisper\"\n"
                "language = \"fr\"\n\n"
                "[speech.local_whisper]\n"
                "model = \"large-v3-turbo\"\n"
                "device = \"cpu\"\n"
                "compute_type = \"int8\"\n"
                "allow_download = true\n",
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.speech.backend, "local_whisper")
            self.assertEqual(cfg.speech.local_whisper.model, "large-v3-turbo")
            self.assertEqual(cfg.speech.local_whisper.device, "cpu")
            self.assertTrue(cfg.speech.local_whisper.allow_download)

    def test_moss_verbose_json_is_normalized_for_ambient_speakers(self):
        payload = normalize_moss_payload({
            "text": "[S01] Bonjour [S02] Salut",
            "segments": [
                {"start": 0.0, "end": 1.0, "text": "[S01] Bonjour"},
                {"start": 1.1, "end": 2.0, "text": "[S02] Salut"},
            ],
        })
        self.assertEqual(payload["text"], "Bonjour Salut")
        self.assertEqual(payload["segments"][0]["speaker"], "S01")
        self.assertEqual(payload["segments"][0]["text"], "Bonjour")
        self.assertEqual(payload["segments"][1]["speaker"], "S02")

    def test_faster_whisper_adapter_returns_openai_style_segments(self):
        cfg = AppConfig()
        cfg.speech.backend = "local_whisper"
        cfg.speech.model = ""
        cfg.speech.local_whisper.device = "cpu"
        cfg.speech.local_whisper.compute_type = "int8"
        cfg.speech.local_whisper.allow_download = False
        fake_module = types.ModuleType("faster_whisper")
        fake_module.WhisperModel = _FakeWhisperModel
        with tempfile.TemporaryDirectory() as td, patch("importlib.util.find_spec", return_value=object()), patch.dict(sys.modules, {"faster_whisper": fake_module}):
            wav = Path(td) / "a.wav"
            wav.write_bytes(b"RIFFfake")
            backend = FasterWhisperSTTBackend(cfg)
            self.assertTrue(backend.ready())
            result = backend.transcribe(wav, model="", language="fr", response_format="diarized_json")
        self.assertEqual(_FakeWhisperModel.init_args[0], "large-v3-turbo")
        self.assertTrue(_FakeWhisperModel.init_args[1]["local_files_only"])
        self.assertFalse(_FakeWhisperModel.transcribe_args[1]["vad_filter"])
        self.assertEqual(result["language"], "fr")
        self.assertEqual(result["segments"][0]["speaker"], None)
        self.assertEqual(result["segments"][0]["words"][0]["word"], " Bonjour")

    def test_api_19_exposes_read_only_stt_backend_catalog(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "db.sqlite3"
            cfg.audio.temp_root = Path(td) / "runtime"
            initialize_database(cfg.storage.database_path)
            app = ApiApplication(cfg)
            response = app.dispatch("GET", "/api/v1/stt/backends")
            self.assertEqual(response.status, 200)
            self.assertEqual(response.body["selected"], "provider")
            self.assertEqual([x["id"] for x in response.body["items"]], ["provider", "local_whisper", "local_moss", "local_vosk"])
            status = app.dispatch("GET", "/api/v1/stt/status")
            self.assertEqual(status.body["backend"], "provider")
            spec = _openapi_spec()
            self.assertEqual(spec["info"]["version"], "1.29.0")
            self.assertIn("/api/v1/stt/backends", spec["paths"])

    def test_catalog_declares_moss_diarization_and_whisper_no_diarization(self):
        cfg = AppConfig()
        result = stt_backend_catalog(cfg, probe_selected=False)
        items = {x["id"]: x for x in result["items"]}
        self.assertFalse(items["local_whisper"]["capabilities"]["diarization"])
        self.assertTrue(items["local_whisper"]["capabilities"]["word_timestamps"])
        self.assertTrue(items["local_moss"]["capabilities"]["diarization"])

    def test_moss_requires_loopback_endpoint(self):
        cfg = AppConfig()
        cfg.speech.backend = "local_moss"
        cfg.speech.local_moss.base_url = "https://example.com"
        backend = MossSTTBackend(cfg)
        self.assertFalse(backend.ready())
        snap = backend.snapshot()
        self.assertFalse(snap["configured"])
        self.assertIn("loopback", snap["last_error"])

    def test_moss_backend_normalizes_verbose_json_response(self):
        cfg = AppConfig()
        cfg.speech.backend = "local_moss"
        cfg.speech.local_moss.base_url = "http://127.0.0.1:8000"
        cfg.speech.local_moss.health_path = "/health"
        calls = []
        def fake_request(url, **kwargs):
            calls.append((url, kwargs))
            if url.endswith("/health"):
                return {"status": "ok"}
            return {"text": "[S01] Test", "segments": [{"start": 0, "end": 1, "text": "[S01] Test"}]}
        with tempfile.TemporaryDirectory() as td, patch("ambient_transcriber.stt_backends._request_json", side_effect=fake_request):
            wav = Path(td) / "a.wav"
            wav.write_bytes(b"RIFFfake")
            backend = MossSTTBackend(cfg)
            self.assertTrue(backend.ready())
            result = backend.transcribe(wav, model="", language="fr", response_format="diarized_json")
        self.assertEqual(result["segments"][0]["speaker"], "S01")
        self.assertEqual(result["segments"][0]["text"], "Test")
        self.assertTrue(calls[0][0].endswith("/health"))
        self.assertTrue(calls[1][0].endswith("/v1/audio/transcriptions"))



if __name__ == "__main__":
    unittest.main()
