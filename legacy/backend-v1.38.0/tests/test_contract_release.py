from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from ambient_transcriber.api_version import API_VERSION
from ambient_transcriber.contract_release import build_contract_release


class ContractReleaseTests(unittest.TestCase):
    def test_build_contract_release_contains_source_of_truth_and_workflow(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "contract.zip"
            result = build_contract_release(out)
            self.assertEqual(result["api_version"], API_VERSION)
            self.assertTrue(Path(result["sha256_file"]).is_file())
            with zipfile.ZipFile(out) as z:
                names = z.namelist()
                self.assertTrue(any(n.endswith("/openapi.yaml") for n in names))
                self.assertTrue(any(n.endswith("/HOSTING.md") for n in names))
                self.assertTrue(any(n.endswith("/change-requests/CCR-TEMPLATE.md") for n in names))
                manifest_name = next(n for n in names if n.endswith("/manifest.json") and "/workflow/" not in n)
                manifest = json.loads(z.read(manifest_name))
                self.assertEqual(manifest["api_version"], API_VERSION)


if __name__ == "__main__":
    unittest.main()
