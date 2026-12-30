from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ambient_transcriber.config import AppConfig
from ambient_transcriber.daemon_capture import CaptureManager, ManagedCapture
from ambient_transcriber.daemon_state import DaemonState
from ambient_transcriber.streams import CaptureTarget
from ambient_transcriber.stt_vosk import VoskSTTBackend


class _FakeWorker:
    def __init__(self, *args, **kwargs):
        self.started = False
        self.stalled = False
        self.pid = 4242

    def start(self):
        self.started = True

    def request_stop(self):
        pass

    def join(self, timeout=None):
        pass

    def is_alive(self):
        return self.started


class V1351RegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.root / "ambient.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def _target(self) -> CaptureTarget:
        return CaptureTarget(
            key="input:test",
            capture_source="alsa_input.test",
            endpoint_name="alsa_input.test",
            kind="microphone",
            direction="input",
            device_key="hw:test",
            device_label="Test microphone",
            default=True,
            reasons=("default-input",),
            client_stream_ids=(),
            applications=(),
            properties={"object.serial": "123"},
        )

    def test_managed_capture_is_constructible(self):
        target = self._target()
        worker = _FakeWorker()
        managed = ManagedCapture(target=target, stream_id=7, worker=worker)
        self.assertEqual(managed.target, target)
        self.assertEqual(managed.stream_id, 7)
        self.assertIs(managed.worker, worker)
        self.assertIsNone(managed.missing_since)

    def test_capture_manager_start_registers_and_starts_worker(self):
        state = DaemonState()
        coordinator = MagicMock()
        manager = CaptureManager(
            self.cfg,
            threading.Event(),
            state,
            coordinator,
            on_segment=lambda *_: None,
        )
        target = self._target()

        with patch("ambient_transcriber.daemon_capture.register_audio_stream", return_value=77) as register, patch(
            "ambient_transcriber.daemon_capture.FixedCaptureWorker", _FakeWorker
        ):
            manager._start(target)

        register.assert_called_once()
        self.assertIn(target.key, manager.managed)
        item = manager.managed[target.key]
        self.assertEqual(item.stream_id, 77)
        self.assertTrue(item.worker.started)
        self.assertEqual(state.snapshot()["counters"]["stream_opens"], 1)

    def test_vosk_catalog_backend_uses_vosk_model_when_whisper_is_selected(self):
        whisper = self.root / "whisper-small"
        vosk = self.root / "vosk-refined"
        whisper.mkdir()
        vosk.mkdir()
        self.cfg.speech.backend = "local_whisper"
        self.cfg.speech.model = str(whisper)
        self.cfg.speech.local_vosk.model_path = str(vosk)

        backend = VoskSTTBackend(self.cfg)
        self.assertEqual(backend.effective_model, str(vosk))
        self.assertEqual(backend.snapshot()["model"], str(vosk))



if __name__ == "__main__":
    unittest.main()
