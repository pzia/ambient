from __future__ import annotations

import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "ambient_transcriber"


class ArchitectureGuards(unittest.TestCase):
    def test_sqlite_imports_are_confined_to_persistence_or_legacy_boundaries(self) -> None:
        # doctor/data_migration are explicit diagnostic/migration boundaries retained
        # during CCR-049. Runtime business code must use the persistence facade.
        allowed = {
            SRC / "storage.py",
            SRC / "doctor.py",
            SRC / "data_migration.py",
        }
        offenders: list[str] = []
        for path in SRC.rglob("*.py"):
            if "persistence" in path.parts or path in allowed:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import) and any(alias.name == "sqlite3" for alias in node.names):
                    offenders.append(str(path.relative_to(ROOT)))
                if isinstance(node, ast.ImportFrom) and node.module == "sqlite3":
                    offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_hotspots_do_not_regress_past_refactor_baseline(self) -> None:
        limits = {
            SRC / "storage.py": 3500,
            SRC / "api.py": 1300,
            SRC / "daemon.py": 500,
            SRC / "cli.py": 550,
        }
        for path, maximum in limits.items():
            lines = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lines, maximum, f"{path.name}: {lines}>{maximum}")

    def test_api_dispatch_complexity_baseline(self) -> None:
        path = SRC / "api.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        dispatch = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "dispatch"
        )
        size = int(dispatch.end_lineno or 0) - int(dispatch.lineno) + 1
        self.assertLessEqual(size, 900, f"ApiApplication.dispatch reste trop volumineux: {size} lignes")

    def test_broad_exception_baseline_does_not_increase(self) -> None:
        count = 0
        for path in SRC.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.Name) and node.type.id == "Exception":
                    count += 1
        # Existing resilience boundaries are tracked as technical debt. New broad
        # catches require replacing/removing another one or updating the review.
        self.assertLessEqual(count, 101)


if __name__ == "__main__":
    unittest.main()
