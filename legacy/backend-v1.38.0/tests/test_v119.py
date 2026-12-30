from __future__ import annotations

import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.config import AppConfig
from ambient_transcriber.storage import ensure_database_ready, initialize_database, read_connection
from ambient_transcriber.stt_backends import MossSTTBackend


class V119DatabaseHotPathTests(unittest.TestCase):
    def test_runtime_database_initialization_is_cached_per_process(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "db.sqlite3"
            first = ensure_database_ready(db)
            self.assertTrue(first["ok"])
            with mock.patch("ambient_transcriber.storage._migrate_database") as migrate:
                second = ensure_database_ready(db)
            migrate.assert_not_called()
            self.assertEqual(second["schema_version"], first["schema_version"])

    def test_read_connection_rejects_writes(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "db.sqlite3"
            initialize_database(db)
            with read_connection(db) as con:
                self.assertEqual(con.execute("PRAGMA query_only").fetchone()[0], 1)
                with self.assertRaises(sqlite3.OperationalError):
                    con.execute("INSERT INTO schema_meta(key,value) VALUES ('x','y')")

    @mock.patch("ambient_transcriber.api.queue_stats", side_effect=AssertionError("DB queue should not be read"))
    @mock.patch("ambient_transcriber.api.read_status")
    def test_status_uses_daemon_queue_snapshot(self, read_status, _queue_stats):
        cfg = AppConfig()
        read_status.return_value = {"running": True, "paused": False, "queue": {"pending": 7, "running": 1}}
        response = ApiApplication(cfg).dispatch("GET", "/api/v1/status")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body["queue"], {"pending": 7, "running": 1})


class V119MossIsolationTests(unittest.TestCase):
    def _cfg(self, root: Path) -> tuple[AppConfig, Path, Path]:
        binary = root / "moss-transcribe"
        model = root / "model.gguf"
        audio = root / "audio.wav"
        model.write_bytes(b"gguf")
        audio.write_bytes(b"RIFF")
        cfg = AppConfig()
        cfg.speech.backend = "local_moss"
        cfg.speech.local_moss.runtime = "moss-transcribe.cpp"
        cfg.speech.local_moss.binary = str(binary)
        cfg.speech.local_moss.model_path = str(model)
        cfg.speech.local_moss.max_concurrency = 1
        return cfg, binary, audio

    def test_cpp_ready_executes_binary_probe(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg, binary, _audio = self._cfg(root)
            binary.write_text("#!/bin/sh\necho 'libggml missing' >&2\nexit 127\n", encoding="utf-8")
            binary.chmod(0o755)
            backend = MossSTTBackend(cfg)
            self.assertFalse(backend.ready())
            snap = backend.snapshot()
            self.assertFalse(snap["ready"])
            self.assertIn("Probe moss-transcribe.cpp", str(snap["last_error"]))

    def test_cpp_ready_accepts_root_usage_probe_without_global_help(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg, binary, _audio = self._cfg(root)
            binary.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--help\" ]; then echo 'unknown subcommand: --help' >&2; exit 2; fi\n"
                "echo 'Usage: moss-transcribe <transcribe|info> ...' >&2\n"
                "exit 2\n",
                encoding="utf-8",
            )
            binary.chmod(0o755)
            backend = MossSTTBackend(cfg)
            self.assertTrue(backend.ready())
            snap = backend.snapshot()
            self.assertTrue(snap["ready"])
            self.assertIsNone(snap["last_error"])

    def test_cpp_inference_is_serialized_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg, binary, audio = self._cfg(root)
            binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            binary.chmod(0o755)
            backend = MossSTTBackend(cfg)
            active = 0
            maximum = 0
            guard = threading.Lock()

            def fake_run(*args, **kwargs):
                nonlocal active, maximum
                with guard:
                    active += 1
                    maximum = max(maximum, active)
                time.sleep(0.05)
                with guard:
                    active -= 1
                return subprocess.CompletedProcess(args[0], 0, stdout='{"segments": []}', stderr="")

            errors: list[BaseException] = []
            def run_one():
                try:
                    backend.transcribe(audio, model="", language="fr", response_format="json")
                except BaseException as exc:  # pragma: no cover - assertion aid
                    errors.append(exc)

            with mock.patch("ambient_transcriber.stt_backends.subprocess.run", side_effect=fake_run):
                a = threading.Thread(target=run_one)
                b = threading.Thread(target=run_one)
                a.start(); b.start(); a.join(); b.join()
            self.assertFalse(errors)
            self.assertEqual(maximum, 1)


if __name__ == "__main__":
    unittest.main()
