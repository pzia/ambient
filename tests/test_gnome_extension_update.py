"""Tests de la gestion de l'extension GNOME Shell dans l'updater."""

import json
from pathlib import Path

import pytest

from ambient import update
from ambient.store import init, root


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    init()


def make_release_with_extension(name: str = "test-release") -> Path:
    release = root() / "releases" / name
    ext_dir = release / "gnome-extension" / update.GNOME_EXT_NAME
    ext_dir.mkdir(parents=True, exist_ok=True)
    (ext_dir / "extension.js").write_text("// test")
    (ext_dir / "metadata.json").write_text(json.dumps({"uuid": update.GNOME_EXT_NAME}))
    return release


def make_release_without_extension(name: str = "test-release-no-ext") -> Path:
    release = root() / "releases" / name
    release.mkdir(parents=True, exist_ok=True)
    return release


def test_has_gnome_extension():
    release = make_release_with_extension("with-ext")
    assert update.has_gnome_extension(release)
    release2 = make_release_without_extension("without-ext")
    assert not update.has_gnome_extension(release2)


def test_install_gnome_extension(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    release = make_release_with_extension("install-test")
    result = update.install_gnome_extension(release)
    assert result
    ext_dir = update.gnome_extensions_dir() / update.GNOME_EXT_NAME
    assert ext_dir.exists()
    assert (ext_dir / "extension.js").exists()
    assert (ext_dir / "metadata.json").exists()


def test_install_gnome_extension_no_extension(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    release = make_release_without_extension("no-ext-test")
    result = update.install_gnome_extension(release)
    assert not result
    ext_dir = update.gnome_extensions_dir() / update.GNOME_EXT_NAME
    assert not ext_dir.exists()


def test_remove_legacy_applet(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    # Crée un unit file factice
    units_dir = update.units_dir()
    units_dir.mkdir(parents=True, exist_ok=True)
    unit_file = units_dir / "ambient-applet.service"
    unit_file.write_text("[Unit]\nDescription=test")
    # Crée un répertoire applet factice
    fake_release = root() / "releases" / "fake-legacy"
    applet_dir = fake_release / "ambient" / "applet"
    applet_dir.mkdir(parents=True, exist_ok=True)
    current_link = root() / "current"
    if current_link.is_symlink() or current_link.exists():
        current_link.unlink()
    current_link.symlink_to(fake_release)
    # Exécute le nettoyage
    update.remove_legacy_applet()
    # Vérifie que le unit file a été supprimé
    assert not unit_file.exists()
    # Vérifie que le répertoire applet a été supprimé
    assert not applet_dir.exists()
