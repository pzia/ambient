from __future__ import annotations

import http.client
import http.server
import io
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ambient_transcriber.config import AppConfig
from ambient_transcriber.providers import OpenAICompatibleClient, ProviderError, ProviderManager, _multipart, _request_json, find_asr_models


class ProviderTests(unittest.TestCase):
    def test_find_asr_models(self) -> None:
        payload = {"data": [
            {"id": "text-model", "type": "text-generation"},
            {"id": "speech-model", "type": "automatic-speech-recognition"},
        ]}
        found = find_asr_models(payload)
        self.assertEqual(found[0]["id"], "speech-model")

    def test_multipart_contains_fields_and_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.wav"
            path.write_bytes(b"RIFFsample")
            body, boundary = _multipart({"model": "m", "language": "fr"}, "file", path)
            self.assertIn(boundary.encode(), body)
            self.assertIn(b'name="model"', body)
            self.assertIn(b'filename="sample.wav"', body)
            self.assertIn(b"RIFFsample", body)

    def test_circuit_opens_and_probes_before_recovery(self) -> None:
        # Ce test doit être hermétique: ProviderManager consulte les blocs provider
        # persistés dans SQLite. Utiliser le chemin par défaut ferait dépendre le test
        # de l'état réel de l'utilisateur (ex. quota_exhausted pendant un self-update).
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig()
            cfg.storage.database_path = Path(td) / "provider-test.sqlite3"
            cfg.providers["main"].base_url = "https://example.test"
            cfg.providers["main"].api_key_env = "TEST_PROVIDER_KEY"
            cfg.providers["main"].failure_threshold = 1
            cfg.providers["main"].cooldown_seconds = 0.01
            cfg.providers["main"].max_cooldown_seconds = 0.02
            cfg.speech.model = "speech-model"
            with mock.patch.dict(os.environ, {"TEST_PROVIDER_KEY": "secret"}):
                manager = ProviderManager(cfg, "main")
                manager.client.transcribe = mock.Mock(side_effect=ProviderError("offline", kind="network"))
                with self.assertRaises(ProviderError):
                    manager.transcribe(Path(__file__), model="speech-model", language="fr", response_format="json")
                self.assertEqual(manager.snapshot()["state"], "open")
                manager.client.probe = mock.Mock(return_value={"data": []})
                manager._next_probe_monotonic = time.monotonic() - 1
                self.assertTrue(manager.ready())
                self.assertEqual(manager.snapshot()["state"], "closed")

    def test_provider_transport_sends_keep_alive(self) -> None:
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                if self.headers.get("Connection", "").lower() != "keep-alive":
                    self.connection.close()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                payload = b'{"text":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cfg = AppConfig().providers["main"]
            cfg.base_url = f"http://127.0.0.1:{server.server_port}"
            cfg.api_key_env = "TEST_PROVIDER_KEY"
            cfg.proxy_mode = "direct"
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"TEST_PROVIDER_KEY": "secret"}):
                audio = Path(tmp) / "sample.wav"
                audio.write_bytes(b"RIFFsample")
                result = OpenAICompatibleClient(cfg).transcribe(
                    audio,
                    model="speech-model",
                    language="fr",
                    response_format="json",
                )
            self.assertEqual(result, {"text": "ok"})
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_remote_disconnected_is_network_error(self) -> None:
        opener = mock.Mock()
        opener.open.side_effect = http.client.RemoteDisconnected("closed")
        with self.assertRaises(ProviderError) as ctx:
            _request_json("http://example.test", api_key="k", opener=opener)
        self.assertEqual(ctx.exception.kind, "network")
        self.assertTrue(ctx.exception.transient)

    @mock.patch("ambient_transcriber.providers.urllib.request.urlopen")
    def test_http_429_honors_retry_after(self, urlopen) -> None:
        import urllib.error
        from email.message import Message
        headers = Message(); headers["Retry-After"] = "7"
        urlopen.side_effect = urllib.error.HTTPError("https://x", 429, "rate", headers, io.BytesIO(b"busy"))
        with self.assertRaises(ProviderError) as ctx:
            _request_json("https://x", api_key="k")
        self.assertEqual(ctx.exception.kind, "rate_limit")
        self.assertEqual(ctx.exception.retry_after_seconds, 7.0)

    @mock.patch("ambient_transcriber.providers.urllib.request.urlopen")
    def test_http_401_is_auth_error(self, urlopen) -> None:
        import urllib.error
        from email.message import Message
        urlopen.side_effect = urllib.error.HTTPError("https://x", 401, "auth", Message(), io.BytesIO(b"no"))
        with self.assertRaises(ProviderError) as ctx:
            _request_json("https://x", api_key="k")
        self.assertEqual(ctx.exception.kind, "auth")

    @mock.patch("ambient_transcriber.providers.urllib.request.urlopen")
    def test_http_503_is_server_error(self, urlopen) -> None:
        import urllib.error
        from email.message import Message
        urlopen.side_effect = urllib.error.HTTPError("https://x", 503, "server", Message(), io.BytesIO(b"down"))
        with self.assertRaises(ProviderError) as ctx:
            _request_json("https://x", api_key="k")
        self.assertEqual(ctx.exception.kind, "server")


if __name__ == "__main__":
    unittest.main()
