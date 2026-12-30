from __future__ import annotations

import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import ambient_transcriber.api as api_mod
from ambient_transcriber.api import ApiServer, serve_api
from ambient_transcriber.config import AppConfig
from ambient_transcriber.http_cache import (
    CATALOG_CACHE,
    NO_STORE,
    OPENAPI_CACHE,
    PROBED_CATALOG_CACHE,
    REVALIDATE_CACHE,
    STORAGE_CACHE,
    cache_control_for_request,
    etag_for_bytes,
    if_none_match_matches,
)
from ambient_transcriber.storage import initialize_database


class _CaptureApiServer:
    handler_cls = None

    def __init__(self, address, handler_cls):
        type(self).handler_cls = handler_cls
        self.cfg = None

    def serve_forever(self):
        return None

    def server_close(self):
        return None


class V132Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = AppConfig()
        self.cfg.storage.database_path = self.root / "db.sqlite3"
        self.cfg.storage.data_root = self.root
        self.cfg.storage.hot_root = self.root
        self.cfg.storage.archive_root = self.root
        initialize_database(self.cfg.storage.database_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cache_policy_families(self):
        self.assertEqual(cache_control_for_request("GET", "/api/v1/openapi.json", 200), OPENAPI_CACHE)
        self.assertEqual(cache_control_for_request("GET", "/api/v1/storage", 200), STORAGE_CACHE)
        self.assertEqual(cache_control_for_request("GET", "/api/v1/stt/models", 200), CATALOG_CACHE)
        self.assertEqual(cache_control_for_request("GET", "/api/v1/stt/backends", 200), PROBED_CATALOG_CACHE)
        self.assertEqual(cache_control_for_request("GET", "/api/v1/status", 200), NO_STORE)
        self.assertEqual(cache_control_for_request("GET", "/api/v1/sessions/42/transcript?limit=200", 200), REVALIDATE_CACHE)
        self.assertEqual(cache_control_for_request("POST", "/api/v1/stt", 200), NO_STORE)
        self.assertEqual(cache_control_for_request("GET", "/api/v1/unknown", 404), NO_STORE)

    def test_etag_matching_supports_weak_and_multiple_validators(self):
        etag = etag_for_bytes(b"payload")
        self.assertTrue(if_none_match_matches(etag, etag))
        self.assertTrue(if_none_match_matches("W/" + etag, etag))
        self.assertTrue(if_none_match_matches('"other", ' + etag, etag))
        self.assertTrue(if_none_match_matches("*", etag))
        self.assertFalse(if_none_match_matches('"other"', etag))

    def _handler_class(self):
        _CaptureApiServer.handler_cls = None
        with patch.object(api_mod, "ApiServer", _CaptureApiServer):
            serve_api(self.cfg)
        self.assertIsNotNone(_CaptureApiServer.handler_cls)
        return _CaptureApiServer.handler_cls

    def test_openapi_123_documents_cache_contract(self):
        import json
        spec = json.loads((Path(__file__).parents[1] / "contracts" / "openapi.json").read_text())
        self.assertEqual(spec["info"]["version"], "1.29.0")
        self.assertIn("ETag", spec["components"]["headers"])
        self.assertEqual(
            spec["paths"]["/api/v1/storage"]["get"]["x-ambient-cache-control"],
            STORAGE_CACHE,
        )
        self.assertEqual(
            spec["paths"]["/api/v1/status"]["get"]["x-ambient-cache-control"],
            NO_STORE,
        )
        self.assertIn(
            "304",
            spec["paths"]["/api/v1/sessions/{session_id}/transcript"]["get"]["responses"],
        )

    def test_http_cache_headers_etag_304_and_cors(self):
        handler_cls = self._handler_class()
        server = ApiServer(("127.0.0.1", 0), handler_cls)
        server.cfg = self.cfg  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.request("GET", "/api/v1/openapi.json")
            r1 = conn.getresponse()
            body1 = r1.read()
            self.assertEqual(r1.status, 200)
            self.assertEqual(r1.getheader("Cache-Control"), OPENAPI_CACHE)
            etag = r1.getheader("ETag")
            self.assertTrue(etag)
            self.assertGreater(len(body1), 100)

            conn.request("GET", "/api/v1/openapi.json", headers={"If-None-Match": etag})
            r2 = conn.getresponse()
            self.assertEqual(r2.status, 304)
            self.assertEqual(r2.read(), b"")
            self.assertEqual(r2.getheader("ETag"), etag)
            self.assertEqual(r2.getheader("Cache-Control"), OPENAPI_CACHE)

            conn.request("GET", "/api/v1/status")
            r3 = conn.getresponse()
            r3.read()
            self.assertEqual(r3.status, 200)
            self.assertEqual(r3.getheader("Cache-Control"), NO_STORE)
            self.assertIsNone(r3.getheader("ETag"))

            conn.request("GET", "/api/v1/sessions?limit=1")
            r4 = conn.getresponse()
            r4.read()
            self.assertEqual(r4.status, 200)
            self.assertEqual(r4.getheader("Cache-Control"), REVALIDATE_CACHE)
            self.assertTrue(r4.getheader("ETag"))

            conn.request(
                "OPTIONS",
                "/api/v1/sessions",
                headers={"Origin": "http://127.0.0.1:5173"},
            )
            r5 = conn.getresponse()
            r5.read()
            self.assertEqual(r5.status, 204)
            self.assertIn("If-None-Match", r5.getheader("Access-Control-Allow-Headers") or "")
            self.assertIn("ETag", r5.getheader("Access-Control-Expose-Headers") or "")
        finally:
            conn.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
