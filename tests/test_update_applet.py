"""Tests de l'intégration applet dans le processus de mise à jour."""

import subprocess as sp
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
    # Crée un symlink current pointant vers une release factice
    fake_release = root() / "releases" / "fake"
    fake_release.mkdir(parents=True)
    (root() / "current").symlink_to(fake_release)


def make_release(with_applet: bool, name: str = "test-release") -> Path:
    release = root() / "releases" / name
    (release / "ambient").mkdir(parents=True, exist_ok=True)
    if with_applet:
        (release / "ambient/applet").mkdir(exist_ok=True)
        (release / "ambient/applet/__init__.py").write_text("")
    return release


def test_has_applet_code():
    release = make_release(with_applet=True, name="with-applet")
    assert update.has_applet_code(release)
    release2 = make_release(with_applet=False, name="without-applet")
    assert not update.has_applet_code(release2)


def test_ensure_applet_unit_creates_when_code_present():
    release = make_release(with_applet=True)
    created = update.ensure_applet_unit(release)
    assert created
    unit_path = update.units_dir() / "ambient-applet.service"
    assert unit_path.is_file()
    content = unit_path.read_text()
    assert "Ambient applet GNOME" in content
    assert "ExecStart=" in content


def test_ensure_applet_unit_skips_when_no_code():
    release = make_release(with_applet=False)
    created = update.ensure_applet_unit(release)
    assert not created
    unit_path = update.units_dir() / "ambient-applet.service"
    assert not unit_path.exists()


def test_ensure_applet_unit_idempotent():
    release = make_release(with_applet=True)
    assert update.ensure_applet_unit(release)
    assert not update.ensure_applet_unit(release)  # déjà créé
    unit_path = update.units_dir() / "ambient-applet.service"
    assert unit_path.is_file()


def test_applet_unit_content():
    content = update.applet_unit_content()
    assert "[Unit]" in content
    assert "Description=Ambient applet GNOME" in content
    assert "After=ambient-api.service" in content
    assert "Requires=ambient-api.service" in content
    assert "[Service]" in content
    assert "ExecStart=" in content
    assert "[Install]" in content
    assert "WantedBy=default.target" in content


def test_applet_was_running_no_systemd(monkeypatch):
    def fake_run(*args, **kwargs):
        return sp.CompletedProcess(args[0], 3)  # exit code 3 = not active

    monkeypatch.setattr(update.sp, "run", fake_run)
    assert not update.applet_was_running()


def test_applet_was_running_active(monkeypatch):
    def fake_run(*args, **kwargs):
        return sp.CompletedProcess(args[0], 0)  # exit code 0 = active

    monkeypatch.setattr(update.sp, "run", fake_run)
    assert update.applet_was_running()


def test_applet_was_running_error(monkeypatch):
    def fake_run(*args, **kwargs):
        raise OSError("systemctl not found")

    monkeypatch.setattr(update.sp, "run", fake_run)
    assert not update.applet_was_running()


def test_activate_stops_and_restarts_applet(monkeypatch):
    calls = []

    def fake_system(*args):
        calls.append(("system", *args))

    def fake_stop_applet():
        calls.append(("stop_applet",))

    def fake_start_applet():
        calls.append(("start_applet",))

    monkeypatch.setattr(update, "system", fake_system)
    monkeypatch.setattr(update, "stop_applet", fake_stop_applet)
    monkeypatch.setattr(update, "start_applet", fake_start_applet)
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    monkeypatch.setattr(update, "switch", lambda *a: calls.append(("switch", *a)))
    monkeypatch.setattr(update, "journal", lambda *a: None)
    monkeypatch.setattr(update, "complete", lambda: calls.append(("complete",)))

    stage = make_release(with_applet=True, name="stage1")
    update.activate(stage, lambda: None, applet_running=True)

    names = [c[0] for c in calls]
    assert "stop_applet" in names
    assert "start_applet" in names
    assert names.index("stop_applet") < names.index("switch")
    assert names.index("start_applet") > names.index("switch")


def test_activate_no_applet_when_not_running(monkeypatch):
    calls = []

    def fake_system(*args):
        calls.append(("system", *args))

    def fake_stop_applet():
        calls.append(("stop_applet",))

    def fake_start_applet():
        calls.append(("start_applet",))

    monkeypatch.setattr(update, "system", fake_system)
    monkeypatch.setattr(update, "stop_applet", fake_stop_applet)
    monkeypatch.setattr(update, "start_applet", fake_start_applet)
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    monkeypatch.setattr(update, "switch", lambda *a: calls.append(("switch", *a)))
    monkeypatch.setattr(update, "journal", lambda *a: None)
    monkeypatch.setattr(update, "complete", lambda: calls.append(("complete",)))

    stage = make_release(with_applet=True, name="stage2")
    update.activate(stage, lambda: None, applet_running=False)

    names = [c[0] for c in calls]
    assert "stop_applet" not in names
    assert "start_applet" not in names


def test_applet_unit_content_xdg_data_preserved(tmp_path, monkeypatch):
    """XDG_DATA_HOME défini est utilisé tel quel, pas son parent."""
    custom = tmp_path / "custom-data"
    monkeypatch.setenv("XDG_DATA_HOME", str(custom))
    content = update.applet_unit_content()
    assert f'Environment="XDG_DATA_HOME={custom}"' in content
    assert f'Environment="XDG_DATA_HOME={custom.parent}"' not in content
    assert 'Environment="PYTHONPATH=/usr/lib/python3/dist-packages"' in content


def test_applet_unit_content_xdg_data_default(monkeypatch):
    """Sans XDG_DATA_HOME, le unit utilise ~/.local/share."""
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    content = update.applet_unit_content()
    assert f'Environment="XDG_DATA_HOME={Path.home() / ".local/share"}"' in content
    assert 'Environment="PYTHONPATH=/usr/lib/python3/dist-packages"' in content


def test_fix_launcher_pypath(tmp_path):
    """Le launcher copié préserve le PYTHONPATH hérité (gi système pour l'applet)."""
    launcher = tmp_path / "launcher"
    launcher.write_text(
        "#!/bin/bash\nset -eu\n"
        'export PYTHONPATH="$(dirname "$(readlink -f "$0")")"\n'
        'exec "$PYTHONPATH/.venv/bin/python" -s -P -m ambient "$@"\n'
    )
    update.fix_launcher_pypath(launcher)
    content = launcher.read_text()
    assert "${PYTHONPATH:+:$PYTHONPATH}" in content
    update.fix_launcher_pypath(launcher)
    assert launcher.read_text() == content


def test_fix_launcher_pypath_without_line_unchanged(tmp_path):
    """Un launcher sans la ligne PYTHONPATH historique est inchangé."""
    launcher = tmp_path / "launcher"
    original = "#!/bin/sh\nexit 0\n"
    launcher.write_text(original)
    update.fix_launcher_pypath(launcher)
    assert launcher.read_text() == original
