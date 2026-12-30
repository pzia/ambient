from __future__ import annotations

import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "update_from_zip.py"
spec = importlib.util.spec_from_file_location("update_from_zip", SCRIPT)
assert spec and spec.loader
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


class UpdateTests(unittest.TestCase):
    def test_parse_version(self) -> None:
        self.assertEqual(update.parse_version("1.2.3")[:3], (1, 2, 3))
        with self.assertRaises(ValueError):
            update.parse_version("latest")

    def test_reject_zip_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bad.zip"
            destination = Path(tmp) / "out"
            destination.mkdir()
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("../escape.txt", "bad")
            with self.assertRaises(ValueError):
                update.safe_extract(archive, destination)


if __name__ == "__main__":
    unittest.main()
