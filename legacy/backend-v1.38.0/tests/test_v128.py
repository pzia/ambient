from __future__ import annotations

import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber.api import ApiApplication
from ambient_transcriber.batch import batch_block_reason, batch_guarded_windows, batch_schedule_mode, batch_window_open
from ambient_transcriber.config import AppConfig, load_config
from ambient_transcriber.cli import main
from ambient_transcriber.daemon import BatchWorker
from ambient_transcriber.stt_selection import set_stt_profile, stt_model_catalog, stt_selection_status


class _State:
    def error(self, message): pass
    def inc(self, key): pass


class V128Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = self.root / "config.toml"
        self.config.write_text(
            '[providers.main]\ntype = "openai_compatible"\nbase_url = "https://example.invalid"\napi_key_env = "AMBIENT_TEST_STT_KEY"\n\n'
            '[speech]\nbackend = "provider"\nprovider = "main"\nprovider_model = "model-a"\n\n'
            '[speech.models.provider-a]\nbackend = "provider"\nprovider = "main"\nmodel = "model-a"\n\n'
            '[speech.models.provider-b]\nbackend = "provider"\nprovider = "main"\nmodel = "model-b"\n\n'
            '[batch]\nenabled = true\nwindows = ["22:00-04:00"]\n\n'
            '[batch.stt]\nbackend = "provider"\nprovider = "main"\nprovider_model = "model-a"\nmodel = "model-a"\n',
            encoding="utf-8",
        )
        self.cfg = AppConfig()
        self.cfg.providers["main"].base_url = "https://example.invalid"
        self.cfg.providers["main"].api_key_env = "AMBIENT_TEST_STT_KEY"
        self.cfg.speech.backend = "provider"
        self.cfg.speech.provider = "main"
        self.cfg.speech.provider_model = "model-a"
        self.cfg.speech.model = "model-a"
        self.cfg.speech.models = {
            "provider-a": {"backend": "provider", "provider": "main", "model": "model-a"},
            "provider-b": {"backend": "provider", "provider": "main", "model": "model-b"},
        }
        self.cfg.batch.stt.backend = "provider"
        self.cfg.batch.stt.provider = "main"
        self.cfg.batch.stt.provider_model = "model-a"
        self.cfg.batch.stt.model = "model-a"
        self.cfg.loaded_config_path = self.config
        self.cfg.loaded_config_mtime_ns = self.config.stat().st_mtime_ns
        os.environ["AMBIENT_TEST_STT_KEY"] = "secret"

    def tearDown(self):
        os.environ.pop("AMBIENT_TEST_STT_KEY", None)
        self.tmp.cleanup()

    def test_stt_catalog_exposes_active_per_scope(self):
        catalog = stt_model_catalog(self.cfg)
        self.assertEqual(catalog["active"]["live"], "provider-a")
        self.assertEqual(catalog["active"]["batch"], "provider-a")
        row = next(x for x in catalog["items"] if x["id"] == "provider-b")
        self.assertTrue(row["selectable"])
        self.assertEqual(row["scopes"], ["live", "batch"])


    def test_batch_alias_matches_named_local_profile_by_basename(self):
        self.cfg.speech.models["whisper-small"] = {"backend": "local_whisper", "model": "/opt/models/whisper/small"}
        self.cfg.batch.stt.backend = "local_whisper"
        self.cfg.batch.stt.model = ""
        self.cfg.batch.stt.local_whisper.model = "small"
        catalog = stt_model_catalog(self.cfg)
        self.assertEqual(catalog["active"]["batch"], "whisper-small")

    def test_selection_status_detects_daemon_restart_needed(self):
        runtime = {
            "stt_backend": {"id": "provider", "model": "model-a"},
            "batch": {"stt": {"backend": "provider", "provider_model": "model-a", "model": "model-a"}},
        }
        self.assertFalse(stt_selection_status(self.cfg, runtime)["restart_required"])
        self.cfg.speech.provider_model = "model-b"
        self.cfg.speech.model = "model-b"
        self.assertTrue(stt_selection_status(self.cfg, runtime)["restart_required"])

    def test_stt_set_live_and_batch_are_independent_and_persisted(self):
        live = set_stt_profile(self.cfg, scope="live", model_id="provider-b")
        self.assertEqual(live["model"], "model-b")
        self.assertTrue(live["restart_required"])
        self.assertEqual(self.cfg.speech.provider_model, "model-b")
        self.assertEqual(self.cfg.batch.stt.provider_model, "model-a")
        batch = set_stt_profile(self.cfg, scope="batch", model_id="provider-b")
        self.assertEqual(batch["scope"], "batch")
        self.assertEqual(self.cfg.batch.stt.provider_model, "model-b")
        text = self.config.read_text(encoding="utf-8")
        self.assertIn('provider_model = "model-b"', text)
        self.assertIn('[batch.stt]', text)

    def test_unknown_stt_profile_does_not_modify_config(self):
        before = self.config.read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            set_stt_profile(self.cfg, scope="live", model_id="does-not-exist")
        self.assertEqual(self.config.read_text(encoding="utf-8"), before)


    def test_cli_stt_list_and_set(self):
        with patch("builtins.print"):
            self.assertEqual(main(["stt-list", "--config", str(self.config)]), 0)
            self.assertEqual(main(["stt-set", "--config", str(self.config), "--scope", "batch", "provider-b"]), 0)
        loaded = load_config(self.config)
        self.assertEqual(loaded.batch.stt.backend, "provider")
        self.assertEqual(loaded.batch.stt.provider_model, "model-b")
        self.assertEqual(loaded.speech.provider_model, "model-a")

    def test_stt_api_get_models_and_patch(self):
        app = ApiApplication(self.cfg)
        models = app.dispatch("GET", "/api/v1/stt/models")
        self.assertEqual(models.status, 200)
        self.assertTrue(any(x["id"] == "provider-b" for x in models.body["items"]))
        changed = app.dispatch("PATCH", "/api/v1/stt", {"scope": "live", "model_id": "provider-b"})
        self.assertEqual(changed.status, 200)
        self.assertEqual(changed.body["model_id"], "provider-b")
        status = app.dispatch("GET", "/api/v1/stt")
        self.assertEqual(status.body["live"]["model_id"], "provider-b")

    def test_legacy_windows_are_guarded(self):
        self.cfg.batch.timezone = "UTC"
        self.cfg.batch.windows = ["22:00-04:00"]
        self.cfg.batch.guarded_windows = None
        self.cfg.batch.unrestricted_windows = []
        self.assertEqual(batch_guarded_windows(self.cfg), ["22:00-04:00"])
        self.assertEqual(batch_schedule_mode(self.cfg, datetime(2026, 9, 7, 2, 0, tzinfo=timezone.utc)), "guarded")
        self.assertFalse(batch_window_open(self.cfg, datetime(2026, 9, 7, 12, 0, tzinfo=timezone.utc)))

    def test_unrestricted_window_wins_overlap_and_ignores_pressure(self):
        self.cfg.batch.timezone = "UTC"
        self.cfg.batch.guarded_windows = ["19:00-09:00"]
        self.cfg.batch.unrestricted_windows = ["23:00-07:00"]
        now = datetime(2026, 9, 7, 1, 0, tzinfo=timezone.utc)
        self.assertEqual(batch_schedule_mode(self.cfg, now), "unrestricted")
        self.assertEqual(batch_block_reason(self.cfg, {"open_sessions": 1, "processing_jobs": 5}, now), "none")

    def test_guarded_window_reports_block_reason(self):
        self.cfg.batch.timezone = "UTC"
        self.cfg.batch.guarded_windows = ["19:00-09:00"]
        self.cfg.batch.unrestricted_windows = []
        now = datetime(2026, 9, 7, 8, 0, tzinfo=timezone.utc)
        self.assertEqual(batch_schedule_mode(self.cfg, now), "guarded")
        self.assertEqual(batch_block_reason(self.cfg, {"open_sessions": 1, "processing_jobs": 0}, now), "live_session_open")
        self.assertEqual(batch_block_reason(self.cfg, {"open_sessions": 0, "processing_jobs": 2}, now), "processing_queue_busy")

    def test_batch_worker_unrestricted_does_not_block_on_live_pressure(self):
        self.cfg.batch.timezone = "UTC"
        self.cfg.batch.guarded_windows = []
        self.cfg.batch.unrestricted_windows = ["00:00-00:00"]
        worker = BatchWorker(self.cfg, threading.Event(), _State())
        with patch("ambient_transcriber.daemon.batch_pressure", return_value={"open_sessions": 1, "processing_jobs": 4}):
            self.assertFalse(worker._pressure_blocks())
        self.cfg.batch.unrestricted_windows = []
        with patch("ambient_transcriber.daemon.batch_pressure", return_value={"open_sessions": 1, "processing_jobs": 0}):
            self.assertTrue(worker._pressure_blocks())

    def test_openapi_119_exposes_selection_and_schedule(self):
        from ambient_transcriber.api import _openapi_spec
        spec = _openapi_spec()
        self.assertEqual(spec["info"]["version"], "1.29.0")
        self.assertIn("/api/v1/stt", spec["paths"])
        self.assertIn("patch", spec["paths"]["/api/v1/stt"])
        self.assertIn("/api/v1/stt/models", spec["paths"])
        self.assertIn("schedule", spec["components"]["schemas"]["BatchStatus"]["properties"])


if __name__ == "__main__":
    unittest.main()
