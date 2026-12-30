"""Install, refresh and recover the optional Shell extension in disposable XDG homes."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from ambient import update
from ambient.store import init, root
from deploy import gnome_extension as gnome

UUID = gnome.GNOME_EXT_NAME
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    init()


def make_release(name: str) -> Path:
    release = root() / "releases" / name
    ext_dir = release / "gnome-extension" / UUID
    ext_dir.mkdir(parents=True)
    (ext_dir / "extension.js").write_text(f"// {name}")
    (ext_dir / "metadata.json").write_text(json.dumps({"uuid": UUID}))
    return release


def test_install_without_gnome_session(tmp_path, monkeypatch):
    spy = tmp_path / "gnome-extensions"
    spy.write_text('#!/bin/sh\ntouch "$HOME/invoked"\n')
    spy.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    for _ in range(2):
        subprocess.run(["bash", REPO / "deploy/install-gnome-extension.sh"], check=True)
    target = tmp_path / "data/gnome-shell/extensions" / UUID
    assert update.dirs_equal(REPO / "gnome-extension" / UUID, target)
    assert not (tmp_path / "invoked").exists()
    assert not (tmp_path / ".local").exists()
    assert not list(target.parent.parent.glob(f"{UUID}.bak.*"))


def test_without_extension(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME")
    assert gnome.gnome_extensions_dir() == tmp_path / ".local/share/gnome-shell/extensions"
    assert not gnome.install_gnome_extension(tmp_path)
    assert not gnome.gnome_extensions_dir().exists()


def test_refuse_redirect_or_foreign_copy(tmp_path):
    src = make_release("new")
    dst = gnome.gnome_extensions_dir() / UUID
    dst.parent.mkdir(parents=True)
    outside = tmp_path / "unrelated"
    outside.mkdir()
    dst.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        gnome.install_gnome_extension(src)
    assert not list(outside.iterdir())
    dst.unlink()
    dst.mkdir()
    (dst / "extension.js").write_text("// foreign")
    (dst / "metadata.json").write_text('{"uuid":"other@example.org"}')
    with pytest.raises(ValueError):
        gnome.install_gnome_extension(src)
    assert (dst / "extension.js").read_text() == "// foreign"


def test_failed_publish_preserves_previous(monkeypatch):
    assert gnome.install_gnome_extension(make_release("old"))
    dst = gnome.gnome_extensions_dir() / UUID
    rename = Path.rename

    def fail_publish(src, target):
        if target == dst and src.name == UUID:
            raise OSError("publication")
        return rename(src, target)

    monkeypatch.setattr(Path, "rename", fail_publish)
    with pytest.raises(OSError, match="publication"):
        gnome.install_gnome_extension(make_release("new"))
    assert (dst / "extension.js").read_text() == "// old"


@pytest.mark.parametrize("already_installed", [False, True])
def test_refresh_only_after_successful_activation(monkeypatch, already_installed):
    old = make_release("old")
    (root() / "current").symlink_to(old)
    legacy = old / "ambient/applet"
    legacy.mkdir(parents=True)
    if already_installed:
        gnome.install_gnome_extension(old)
    dst = gnome.gnome_extensions_dir() / UUID
    stage = make_release("new")
    monkeypatch.setattr(update, "system", lambda *args: None)

    def rejected():
        raise RuntimeError("API")

    with pytest.raises(RuntimeError, match="API"):
        update.activate(stage, rejected)
    assert (root() / "current").resolve() == old
    if already_installed:
        assert (dst / "extension.js").read_text() == "// old"
    else:
        assert not dst.exists()
    update.activate(stage, lambda: None)
    assert legacy.exists()
    if already_installed:
        assert (dst / "extension.js").read_text() == "// new"
        [backup] = dst.parent.parent.glob(f"{UUID}.bak.*")
        assert (backup / "extension.js").read_text() == "// old"
    else:
        assert not dst.exists()
