from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ambient_transcriber.api import ApiApplication, _openapi_spec
from ambient_transcriber.config import AppConfig
from ambient_transcriber.documents import generate_session_document, render_raw_transcript_markdown
from ambient_transcriber.storage import connection, create_session, initialize_database
from ambient_transcriber.util import now_iso


class V136Tests(unittest.TestCase):
    def _cfg(self, td: str) -> AppConfig:
        cfg = AppConfig()
        cfg.storage.database_path = Path(td) / "ambient.sqlite3"
        cfg.refinement.provider = "albert"
        cfg.refinement.model = "text-model"
        cfg.providers["albert"] = cfg.providers.pop("main")
        initialize_database(cfg.storage.database_path)
        return cfg

    def _session(self, cfg: AppConfig) -> int:
        sid = create_session(
            cfg.storage.database_path,
            origin="live_capture",
            started_at="2026-09-11T08:30:00+02:00",
            title="Point produit",
        )
        with connection(cfg.storage.database_path) as con:
            con.execute(
                """INSERT INTO segments(session_id,started_at_ms,ended_at_ms,source_kind,raw_text,final_text,speaker_cluster,revision,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (sid, 1500, 3000, "microphone", "Bonjour", "Bonjour", "S1", 1, now_iso()),
            )
            con.execute(
                "INSERT INTO session_speaker_aliases(session_id,session_speaker,display_name,updated_at) VALUES (?,?,?,?)",
                (sid, "S1", "Alice", now_iso()),
            )
        return sid

    def test_raw_markdown_export_is_deterministic_and_provider_free(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            sid = self._session(cfg)
            with mock.patch("ambient_transcriber.documents.provider_client") as provider:
                md = render_raw_transcript_markdown(cfg, sid)
            provider.assert_not_called()
            self.assertIn("# Point produit", md)
            self.assertIn("### 00:00:01 — Alice", md)
            self.assertIn("Bonjour", md)
            self.assertIn("Session :", md)

    def test_raw_markdown_api_download_and_timestamp_toggle(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            sid = self._session(cfg)
            app = ApiApplication(cfg)
            result = app.dispatch("GET", f"/api/v1/sessions/{sid}/transcript.md")
            self.assertEqual(result.status, 200)
            self.assertTrue(result.headers["Content-Type"].startswith("text/markdown"))
            self.assertIn(f'session-{sid}-transcript.md', result.headers["Content-Disposition"])
            self.assertIn("00:00:01", result.body)
            without_ts = app.dispatch("GET", f"/api/v1/sessions/{sid}/transcript.md?timestamps=false")
            self.assertEqual(without_ts.status, 200)
            self.assertNotIn("00:00:01", without_ts.body)
            self.assertIn("### Alice", without_ts.body)

    def test_documents_default_provider_follows_refinement_provider(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            sid = self._session(cfg)
            cfg.documents.model = "text-model"
            fake = mock.Mock()
            fake.chat_completion.return_value = {"choices": [{"message": {"content": "# Résumé"}, "finish_reason": "stop"}]}
            with mock.patch("ambient_transcriber.documents.provider_client", return_value=fake) as client:
                generate_session_document(cfg, sid, mode="summary")
            client.assert_called_once_with(cfg, "albert")

    def test_openapi_127_exposes_raw_markdown_export(self):
        spec = _openapi_spec()
        self.assertEqual(spec["info"]["version"], "1.29.0")
        path = spec["paths"]["/api/v1/sessions/{session_id}/transcript.md"]["get"]
        self.assertEqual(path["responses"]["200"]["content"]["text/markdown"]["schema"]["type"], "string")


if __name__ == "__main__":
    unittest.main()
