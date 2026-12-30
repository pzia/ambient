from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from ambient_transcriber.api_version import API_VERSION
from ambient_transcriber.config import AppConfig
from ambient_transcriber.webui import install_ui_bundle, resolve_ui_asset, ui_status


class WebUiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "ambient"
        self.bundle = Path(self.tmp.name) / "ui.zip"

    def tearDown(self):
        self.tmp.cleanup()

    def _bundle(self, *, version: str = "0.1.0", minimum: str = "1.0.0", malicious: str | None = None) -> Path:
        manifest = {
            "schema_version": 1,
            "name": "ambient-transcriber-ui",
            "ui_version": version,
            "api": {"major": 1, "minimum": minimum},
            "entrypoint": "index.html",
        }
        with zipfile.ZipFile(self.bundle, "w") as z:
            z.writestr("ambient-ui-manifest.json", json.dumps(manifest))
            z.writestr("index.html", "<!doctype html><title>Ambient UI</title><div id='app'></div>")
            z.writestr("assets/app.abcdef123456.js", "console.log('ok')")
            if malicious:
                z.writestr(malicious, "bad")
        return self.bundle

    def test_default_api_port_is_8766(self):
        self.assertEqual(AppConfig().api.port, 8766)

    def test_install_and_status(self):
        result = install_ui_bundle(self._bundle(), install_root=self.root)
        self.assertTrue(result["ok"])
        self.assertFalse(result["restart_required"])
        status = ui_status(self.root)
        self.assertTrue(status["installed"])
        self.assertEqual(status["ui_version"], "0.1.0")
        self.assertEqual(status["api_version"], API_VERSION)
        self.assertTrue(status["compatible"])

    def test_asset_and_spa_fallback(self):
        install_ui_bundle(self._bundle(), install_root=self.root)
        asset = resolve_ui_asset("/assets/app.abcdef123456.js", "*/*", self.root)
        self.assertIsNotNone(asset)
        assert asset
        self.assertIn("immutable", asset.cache_control)
        route = resolve_ui_asset("/sessions/42", "text/html,application/xhtml+xml", self.root)
        self.assertIsNotNone(route)
        assert route
        self.assertTrue(route.is_index)
        # Legacy API client, not an HTML navigation: do not swallow it with SPA fallback.
        self.assertIsNone(resolve_ui_asset("/sessions/42", "*/*", self.root))

    def test_api_and_docs_are_never_spa_fallback(self):
        install_ui_bundle(self._bundle(), install_root=self.root)
        self.assertIsNone(resolve_ui_asset("/api/v1/health", "text/html", self.root))
        self.assertIsNone(resolve_ui_asset("/docs", "text/html", self.root))
        self.assertIsNone(resolve_ui_asset("/openapi.json", "text/html", self.root))

    def test_rejects_ui_requiring_newer_api(self):
        with self.assertRaisesRegex(ValueError, "API >="):
            install_ui_bundle(self._bundle(minimum="9.0.0"), install_root=self.root)

    def test_rejects_path_traversal(self):
        with self.assertRaisesRegex(ValueError, "Chemin dangereux"):
            install_ui_bundle(self._bundle(malicious="../escape.txt"), install_root=self.root)

    def test_reinstall_is_explicit(self):
        self._bundle()
        install_ui_bundle(self.bundle, install_root=self.root)
        with self.assertRaisesRegex(ValueError, "déjà installée"):
            install_ui_bundle(self.bundle, install_root=self.root)
        result = install_ui_bundle(self.bundle, install_root=self.root, allow_reinstall=True)
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
