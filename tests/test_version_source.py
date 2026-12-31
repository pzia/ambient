"""Tests de la source unique de version et de la révision de build (#159).

CLI, doctor, journaux et API doivent partager la même version ; la révision de
construction est exposée si disponible, y compris sans répertoire Git.
"""

import json
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.version import Version

from ambient import api, observability, store
from ambient.diagnostics import doctor
from ambient.version import REVISION_UNKNOWN, VERSION, revision


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    store.init()


def test_single_source_everywhere(monkeypatch, capsys):
    from ambient import __main__ as cli

    assert observability.VERSION is VERSION
    assert api.app.version == VERSION
    assert doctor()["version"] == VERSION
    monkeypatch.setattr(sys, "argv", ["ambient", "version"])
    cli.main()
    assert capsys.readouterr().out.strip() == VERSION


def test_pyproject_packaging_coherence():
    root = Path(__file__).resolve().parent.parent
    packaging = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    assert Version(packaging) == Version(VERSION)


def test_revision_unknown_without_source_rev():
    assert revision() == REVISION_UNKNOWN
    assert doctor()["revision"] == REVISION_UNKNOWN


def test_revision_read_from_activated_release():
    current = store.root() / "current"
    current.mkdir(parents=True, exist_ok=True)
    sha = "a" * 40
    (current / ".source-rev").write_text(sha + "\n")
    assert revision() == sha
    assert doctor()["revision"] == sha


def test_revision_works_without_git_directory():
    """Lecture de fichier : aucun répertoire Git n'est nécessaire (#159)."""
    current = store.root() / "current"
    current.mkdir(parents=True, exist_ok=True)
    (current / ".source-rev").write_text("b" * 40 + "\n")
    assert not (current / ".git").exists()
    assert revision() == "b" * 40


def test_revision_empty_file_is_unknown():
    current = store.root() / "current"
    current.mkdir(parents=True, exist_ok=True)
    (current / ".source-rev").write_text("")
    assert revision() == REVISION_UNKNOWN


def test_cli_exposes_revision_when_known(monkeypatch, capsys):
    from ambient import __main__ as cli

    current = store.root() / "current"
    current.mkdir(parents=True, exist_ok=True)
    (current / ".source-rev").write_text("c" * 40 + "\n")
    monkeypatch.setattr(sys, "argv", ["ambient", "version"])
    cli.main()
    assert capsys.readouterr().out.strip() == f"{VERSION} ({'c' * 40})"


def test_logs_carry_single_source_version(capsys):
    observability.log_event("TEST.VERSION", component="test")
    record = json.loads(capsys.readouterr().err.strip())
    assert record["version"] == VERSION


def test_installed_archive_coherence(tmp_path):
    """La release activée et le code qui tourne portent la même version."""
    current = store.root() / "current"
    current.mkdir(parents=True, exist_ok=True)
    (current / "pyproject.toml").write_text(
        '[project]\nversion = "2.0.0a3"\n'
    )
    installed = tomllib.loads((current / "pyproject.toml").read_text())["project"]["version"]
    assert Version(installed) == Version(VERSION)
