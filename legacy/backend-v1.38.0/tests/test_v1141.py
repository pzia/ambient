from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ambient_transcriber import runtime_env


class V1141Tests(unittest.TestCase):
    def test_ensure_app_venv_creates_persistent_python(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ambient-transcriber"
            py = runtime_env.ensure_app_venv(root)
            self.assertTrue(py.is_file())
            self.assertEqual(py, root / "venv" / "bin" / "python")
            # Reuse must be idempotent.
            self.assertEqual(runtime_env.ensure_app_venv(root), py)

    def test_neural_install_dry_run_targets_app_venv_without_network(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ambient-transcriber"
            release = root / "releases" / "1.14.1"
            release.mkdir(parents=True)
            py = root / "venv" / "bin" / "python"
            py.parent.mkdir(parents=True)
            py.write_text("", encoding="utf-8")
            with patch.object(runtime_env, "installed_layout", return_value=(root, release)):
                result = runtime_env.install_speaker_neural_package(dry_run=True)
            self.assertTrue(result["dry_run"])
            self.assertEqual(result["python"], str(py))
            self.assertEqual(result["command"][-1], "speakeronnx")

    def test_runtime_status_reports_installed_venv(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "ambient-transcriber"
            release = root / "releases" / "1.14.1"
            release.mkdir(parents=True)
            with patch.object(runtime_env, "installed_layout", return_value=(root, release)):
                status = runtime_env.runtime_environment_status()
            self.assertTrue(status["installed_layout"])
            self.assertEqual(status["venv_path"], str(root / "venv"))

    def test_update_launcher_uses_persistent_venv(self):
        # Import updater as tests/test_update.py does, then inspect launcher.
        import importlib.util
        script = Path(__file__).resolve().parents[1] / "scripts" / "update_from_zip.py"
        spec = importlib.util.spec_from_file_location("update_141", script)
        assert spec and spec.loader
        update = importlib.util.module_from_spec(spec); spec.loader.exec_module(update)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            bin_path = Path(td) / "bin" / "ambient-transcriber"
            update.write_wrapper(bin_path, root, root / "venv" / "bin" / "python")
            text = bin_path.read_text(encoding="utf-8")
            self.assertIn("venv/bin/python", text)
            self.assertNotIn("exec python3 -m ambient_transcriber", text)


if __name__ == "__main__":
    unittest.main()
