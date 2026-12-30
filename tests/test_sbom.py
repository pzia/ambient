"""Tests de la génération SBOM."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy" / "generate_sbom.py"


@pytest.fixture
def fake_repo(tmp_path):
    """Crée un dépôt factice avec les fichiers de lock."""
    # uv.lock
    (tmp_path / "uv.lock").write_text(
        """version = 1

[[package]]
name = "fastapi"
version = "0.115.0"

[[package]]
name = "pydantic"
version = "2.10.0"
"""
    )
    # package-lock.json
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/package-lock.json").write_text(
        json.dumps(
            {
                "packages": {
                    "": {"name": "ambient-frontend"},
                    "node_modules/vue": {
                        "name": "vue",
                        "version": "3.5.0",
                    },
                    "node_modules/codemirror": {
                        "name": "@codemirror/state",
                        "version": "6.5.0",
                    },
                }
            }
        )
    )
    # Tiny.lock
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy/Tiny.lock").write_text(
        """# TinyASR native utility
tinyasr 1.0.0 https://example.com/tinyasr.tar.gz sha256:abc123
"""
    )
    return tmp_path


def run_generate(repo: Path, output: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(repo), str(output)],
        capture_output=True,
        text=True,
    )


def test_generates_sbom(fake_repo, tmp_path):
    output = tmp_path / "sbom.json"
    result = run_generate(fake_repo, output)
    assert result.returncode == 0
    assert output.exists()
    sbom = json.loads(output.read_text())
    assert sbom["bomFormat"] == "CycloneDX"
    assert sbom["specVersion"] == "1.5"
    assert "components" in sbom
    assert len(sbom["components"]) > 0


def test_python_deps_covered(fake_repo, tmp_path):
    output = tmp_path / "sbom.json"
    run_generate(fake_repo, output)
    sbom = json.loads(output.read_text())
    names = {c["name"] for c in sbom["components"]}
    assert "fastapi" in names
    assert "pydantic" in names


def test_node_deps_covered(fake_repo, tmp_path):
    output = tmp_path / "sbom.json"
    run_generate(fake_repo, output)
    sbom = json.loads(output.read_text())
    names = {c["name"] for c in sbom["components"]}
    assert "vue" in names
    assert "@codemirror/state" in names


def test_native_deps_covered(fake_repo, tmp_path):
    output = tmp_path / "sbom.json"
    run_generate(fake_repo, output)
    sbom = json.loads(output.read_text())
    names = {c["name"] for c in sbom["components"]}
    assert "tinyasr" in names


def test_missing_lock_files_produce_empty(fake_repo, tmp_path):
    # Supprime les fichiers de lock
    (fake_repo / "uv.lock").unlink()
    (fake_repo / "frontend/package-lock.json").unlink()
    (fake_repo / "deploy/Tiny.lock").unlink()
    output = tmp_path / "sbom.json"
    result = run_generate(fake_repo, output)
    assert result.returncode == 0
    sbom = json.loads(output.read_text())
    assert sbom["components"] == []


def test_wrong_args_fails():
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True
    )
    assert result.returncode == 2


def test_real_repo_generates_sbom():
    """Teste avec le vrai dépôt (doit produire des composants)."""
    repo = Path(__file__).parent.parent
    output = Path("/tmp/real_sbom.json")
    result = run_generate(repo, output)
    assert result.returncode == 0
    sbom = json.loads(output.read_text())
    assert len(sbom["components"]) > 0
    # Vérifie que fastapi est présent (dépendance Python connue)
    names = {c["name"] for c in sbom["components"]}
    assert "fastapi" in names
