from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
import wave
from importlib.machinery import ModuleSpec
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.control import (
    capture_state,
    restore_capture_runtime_state,
    set_live_transcription_preference,
    set_recording_enabled,
)
from ambient_transcriber.storage import get_runtime_setting, initialize_database
from ambient_transcriber.stt_backends import create_stt_backend, stt_backend_catalog
from ambient_transcriber.stt_comparison import configured_stt_targets, compare_stt_models
from ambient_transcriber.stt_selection import stt_model_catalog
from ambient_transcriber.stt_vosk import normalized_vosk_audio


class _FakeVoskModel:
    def __init__(self, path: str):
        self.path = path


class _FakeVoskRecognizer:
    def __init__(self, model, sample_rate):
        self.model = model
        self.sample_rate = sample_rate
        self.words = False
        self.calls = 0

    def SetWords(self, enabled):
        self.words = bool(enabled)

    def SetMaxAlternatives(self, value):
        self.max_alternatives = int(value)

    def AcceptWaveform(self, data):
        self.calls += 1
        return self.calls == 1

    def Result(self):
        return json.dumps({
            "text": "bonjour ambient",
            "result": [
                {"word": "bonjour", "start": 0.1, "end": 0.5, "conf": 0.91},
                {"word": "ambient", "start": 0.55, "end": 1.0, "conf": 0.88},
            ],
        })

    def FinalResult(self):
        return json.dumps({"text": ""})


class V135Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.root / "ambient.sqlite3"
        self.cfg.storage.hot_root = self.root
        self.cfg.storage.data_root = self.root
        self.cfg.storage.archive_root = self.root
        self.cfg.audio.temp_root = self.root / "runtime"
        initialize_database(self.cfg.storage.database_path)

    def tearDown(self):
        self.tmp.cleanup()

    def _wav(self, path: Path, *, rate: int = 16000):
        with wave.open(str(path), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(rate)
            writer.writeframes(b"\0\0" * rate * 2)

    def test_record_off_survives_restart_even_when_runtime_control_file_is_lost(self):
        set_live_transcription_preference(self.cfg, True)
        set_recording_enabled(self.cfg, False)
        self.assertFalse(capture_state(self.cfg)["recording_enabled"])
        self.assertFalse(capture_state(self.cfg)["live_transcription_active"])
        (self.cfg.audio.temp_root / "control.json").unlink()

        restored = restore_capture_runtime_state(self.cfg)
        self.assertEqual(restored["restored_from"], "runtime_settings")
        self.assertFalse(restored["recording_enabled"])
        self.assertTrue(restored["live_transcription_preference"])
        self.assertFalse(restored["live_transcription_active"])
        self.assertFalse(get_runtime_setting(self.cfg.storage.database_path, "recording_enabled", None))

    def test_first_start_migrates_explicit_control_state_then_persists_it(self):
        self.cfg.audio.temp_root.mkdir(parents=True)
        (self.cfg.audio.temp_root / "control.json").write_text('{"paused": true}\n', encoding="utf-8")
        restored = restore_capture_runtime_state(self.cfg)
        self.assertEqual(restored["restored_from"], "control_migration")
        self.assertFalse(restored["recording_enabled"])
        self.assertFalse(get_runtime_setting(self.cfg.storage.database_path, "recording_enabled", None))

    def test_loads_vosk_configuration_and_named_model(self):
        config = self.root / "config.toml"
        config.write_text(
            '[speech]\nbackend="local_vosk"\nlanguage="fr"\n\n'
            '[speech.local_vosk]\nmodel_path="/models/vosk/latest"\nword_timestamps=true\nmax_alternatives=0\n\n'
            '[speech.models.vosk-refined]\nbackend="local_vosk"\nmodel="/models/vosk/latest"\nlanguage="fr"\n\n'
            '[batch.stt]\nbackend="local_vosk"\nlanguage="fr"\n\n'
            '[batch.stt.local_vosk]\nmodel_path="/models/vosk/latest"\n',
            encoding="utf-8",
        )
        cfg = load_config(config)
        self.assertEqual(cfg.speech.backend, "local_vosk")
        self.assertEqual(cfg.speech.local_vosk.model_path, "/models/vosk/latest")
        self.assertEqual(cfg.batch.stt.local_vosk.model_path, "/models/vosk/latest")
        targets = configured_stt_targets(cfg)
        self.assertIn("vosk-refined", [x["id"] for x in targets])

    def test_vosk_backend_converts_words_to_ambient_segments(self):
        model_dir = self.root / "vosk-model"
        model_dir.mkdir()
        wav = self.root / "sample.wav"
        self._wav(wav)
        self.cfg.speech.backend = "local_vosk"
        self.cfg.speech.model = str(model_dir)
        self.cfg.speech.local_vosk.model_path = str(model_dir)
        self.cfg.speech.local_vosk.word_timestamps = True

        fake = types.ModuleType("vosk")
        fake.__spec__ = ModuleSpec("vosk", loader=None)
        fake.Model = _FakeVoskModel
        fake.KaldiRecognizer = _FakeVoskRecognizer
        with patch.dict(sys.modules, {"vosk": fake}):
            backend = create_stt_backend(self.cfg)
            self.assertTrue(backend.ready())
            result = backend.transcribe(wav, model=str(model_dir), language="fr", response_format="json")

        self.assertEqual(result["text"], "bonjour ambient")
        self.assertEqual(result["segments"][0]["speaker"], None)
        self.assertEqual(result["segments"][0]["words"][0]["word"], "bonjour")
        self.assertAlmostEqual(result["segments"][0]["words"][0]["probability"], 0.91)
        self.assertTrue(backend.engine_name().startswith("local_vosk:vosk:"))

    def test_vosk_comparison_produces_wer_cer_and_rtf(self):
        model_dir = self.root / "vosk-model-compare"
        model_dir.mkdir()
        wav = self.root / "compare.wav"
        self._wav(wav)
        self.cfg.speech.local_vosk.model_path = str(model_dir)
        self.cfg.speech.models = {"vosk-refined": {"backend": "local_vosk", "model": str(model_dir), "language": "fr"}}
        fake = types.ModuleType("vosk")
        fake.__spec__ = ModuleSpec("vosk", loader=None)
        fake.Model = _FakeVoskModel
        fake.KaldiRecognizer = _FakeVoskRecognizer
        with patch.dict(sys.modules, {"vosk": fake}):
            result = compare_stt_models(
                self.cfg, wav, target_ids=["vosk-refined"],
                reference_text="bonjour ambient", repetitions=1, warmup=False,
            )
        row = result["results"][0]
        self.assertEqual(row["state"], "completed")
        self.assertEqual(row["wer"], 0.0)
        self.assertEqual(row["cer"], 0.0)
        self.assertIsNotNone(row["rtf"])

    def test_vosk_normalizes_non_16k_input_through_ffmpeg(self):
        source = self.root / "8k.wav"
        self._wav(source, rate=8000)

        def fake_run(command, **kwargs):
            output = Path(command[-1])
            self._wav(output, rate=16000)
            class Done:
                returncode = 0
            return Done()

        with patch("ambient_transcriber.stt_vosk.shutil.which", return_value="/usr/bin/ffmpeg"), patch(
            "ambient_transcriber.stt_vosk.subprocess.run", side_effect=fake_run
        ):
            with normalized_vosk_audio(source, 16000) as normalized:
                self.assertNotEqual(normalized, source)
                with wave.open(str(normalized), "rb") as reader:
                    self.assertEqual(reader.getframerate(), 16000)
                    self.assertEqual(reader.getnchannels(), 1)
                    self.assertEqual(reader.getsampwidth(), 2)

    def test_vosk_is_exposed_in_backend_and_model_catalogs(self):
        model_dir = self.root / "vosk-model"
        model_dir.mkdir()
        self.cfg.speech.local_vosk.model_path = str(model_dir)
        self.cfg.speech.models["vosk-refined"] = {
            "backend": "local_vosk",
            "model": str(model_dir),
            "language": "fr",
        }
        fake = types.ModuleType("vosk")
        fake.__spec__ = ModuleSpec("vosk", loader=None)
        fake.Model = _FakeVoskModel
        fake.KaldiRecognizer = _FakeVoskRecognizer
        with patch.dict(sys.modules, {"vosk": fake}):
            backend_ids = [x["id"] for x in stt_backend_catalog(self.cfg)["items"]]
            self.assertIn("local_vosk", backend_ids)
            catalog = stt_model_catalog(self.cfg)
        item = next(x for x in catalog["items"] if x["id"] == "vosk-refined")
        self.assertEqual(item["backend"], "local_vosk")
        self.assertTrue(item["selectable"])
        self.assertEqual(item["display_name"], "Vosk Refined")


if __name__ == "__main__":
    unittest.main()
