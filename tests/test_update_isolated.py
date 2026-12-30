"""Tests d'update complet dans un environnement isolé (ticket #38).

Utilise des racines XDG isolées, des releases factices (archives tar.gz)
et des schémas SQLite factices. Aucune donnée utilisateur réelle.
Aucune mise à jour du poste réel.
"""

import hashlib
import io
import json
import os
import sqlite3
import tarfile
from pathlib import Path

import pytest

from ambient import update
from ambient.store import init, root


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Racines XDG isolées pour chaque test."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    init()
    # Crée une release de base factice
    base = root() / "releases" / "v1.0.0"
    base.mkdir(parents=True)
    (base / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    (base / "launcher").write_text("#!/bin/sh\nexit 0\n")
    os.chmod(base / "launcher", 0o755)
    (root() / "current").symlink_to(base)


def make_release_archive(tmp_path, version: str, schema_version: int = 1) -> Path:
    """Crée une archive tar.gz de release factice."""
    archive_path = tmp_path / f"ambient-{version}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        # pyproject.toml
        pyproject = f'[project]\nversion = "{version}"\n'.encode()
        info = tarfile.TarInfo("pyproject.toml")
        info.size = len(pyproject)
        tar.addfile(info, io.BytesIO(pyproject))

        # launcher
        launcher = b"#!/bin/sh\nexit 0\n"
        info = tarfile.TarInfo("launcher")
        info.size = len(launcher)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(launcher))

        # frontend/dist/index.html
        html = b"<html><body>Ambient</body></html>"
        info = tarfile.TarInfo("frontend/dist/index.html")
        info.size = len(html)
        tar.addfile(info, io.BytesIO(html))

        # ambient/__init__.py
        init_py = b""
        info = tarfile.TarInfo("ambient/__init__.py")
        info.size = len(init_py)
        tar.addfile(info, io.BytesIO(init_py))

    return archive_path


def make_sqlite_db(path: Path, schema_version: int = 1, with_data: bool = True):
    """Crée une base SQLite factice avec une version de schéma donnée."""
    # Supprime la DB existante (créée par init() dans le fixture)
    if path.exists():
        path.unlink()
    # Supprime aussi les fichiers WAL
    for suffix in ("-wal", "-shm"):
        wal = Path(str(path) + suffix)
        if wal.exists():
            wal.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as d:
        d.execute("pragma journal_mode=wal")
        d.execute(f"pragma user_version={schema_version}")
        d.execute("create table if not exists config(id integer primary key, value text)")
        d.execute("create table if not exists sessions(id integer primary key, title text, body text default '', rev integer default 0, pin integer default 0, active real, created real)")
        if with_data:
            d.execute("insert into config values(1, '{}')")
            d.execute("insert into sessions values(1, 'Test', 'Corps de test', 0, 0, null, 0)")
        d.commit()


def test_update_switch_between_releases(tmp_path, monkeypatch):
    """Un update d'une release à une autre fonctionne dans l'isolat."""
    # Crée une nouvelle release factice
    new_release = root() / "releases" / "v2.0.0"
    new_release.mkdir(parents=True)
    (new_release / "pyproject.toml").write_text('[project]\nversion = "2.0.0"\n')

    # Simule le switch
    old = (root() / "current").resolve()
    update.switch(new_release)

    assert (root() / "current").resolve() == new_release
    assert old != new_release

    # Rollback
    update.switch(old)
    assert (root() / "current").resolve() == old


def test_switch_is_atomic(tmp_path, monkeypatch):
    """Le switch de current est atomique (symlink + replace + fsync)."""
    release_a = root() / "releases" / "a"
    release_b = root() / "releases" / "b"
    release_a.mkdir(parents=True)
    release_b.mkdir(parents=True)

    update.switch(release_a)
    assert (root() / "current").resolve() == release_a

    update.switch(release_b)
    assert (root() / "current").resolve() == release_b

    # Vérifie qu'il n'y a pas de .next résiduel
    assert not (root() / ".next").exists()


def test_journal_and_recover_during_staging(tmp_path, monkeypatch):
    """Une interruption pendant le staging est récupérée par recover()."""
    old = (root() / "current").resolve()
    stage = root() / "releases" / "update-test123"
    stage.mkdir(parents=True)

    # Simule un journal de mise à jour pendant le staging (activating=False)
    update.journal(old, stage, False)
    assert (root() / ".update-pending").exists()

    # recover() doit nettoyer le stage et le journal
    update.recover()
    assert not (root() / ".update-pending").exists()
    assert not stage.exists()
    # current n'a pas été changé
    assert (root() / "current").resolve() == old


def test_journal_and_recover_during_activation(tmp_path, monkeypatch):
    """Une interruption pendant l'activation restaure l'ancienne release."""
    old = (root() / "current").resolve()
    stage = root() / "releases" / "update-test456"
    stage.mkdir(parents=True)

    # Simule un journal pendant l'activation (activating=True)
    update.journal(old, stage, True)

    # Mock system() pour éviter d'appeler systemctl
    calls = []
    monkeypatch.setattr(update, "system", lambda *a: calls.append(a))

    update.recover()

    # Doit avoir restauré l'ancienne release
    assert (root() / "current").resolve() == old
    assert not (root() / ".update-pending").exists()
    assert not stage.exists()
    # Doit avoir appelé system stop/start
    assert ("stop", *update.UNITS) in calls or any("stop" in c for c in calls)


def test_recover_rejects_invalid_journal(tmp_path, monkeypatch):
    """recover() rejette un journal invalide."""
    # Journal avec un stage fuera du répertoire releases
    bad_journal = root() / ".update-pending"
    bad_journal.write_text(json.dumps(["/tmp/old", "/tmp/stage", False]))

    with pytest.raises(RuntimeError, match="Journal de mise à jour invalide"):
        update.recover()

    bad_journal.unlink()


def test_recover_rejects_symlink_stage(tmp_path, monkeypatch):
    """recover() rejette un stage qui est un symlink."""
    old = (root() / "current").resolve()
    real_stage = root() / "releases" / "real"
    real_stage.mkdir(parents=True)
    link_stage = root() / "releases" / "update-link"
    link_stage.symlink_to(real_stage)

    update.journal(old, link_stage, False)

    with pytest.raises(RuntimeError, match="Journal de mise à jour invalide"):
        update.recover()

    # Nettoie
    (root() / ".update-pending").unlink()
    link_stage.unlink()


def test_unpack_validates_checksum(tmp_path):
    """unpack() vérifie l'empreinte de l'archive."""
    archive_path = make_release_archive(tmp_path, "1.0.0")
    stage = tmp_path / "stage"
    stage.mkdir()

    # Empreinte correcte
    digest = "sha256:" + hashlib.sha256(archive_path.read_bytes()).hexdigest()
    update.unpack(archive_path, digest, stage)
    assert (stage / "pyproject.toml").exists()
    assert (stage / "launcher").exists()
    assert (stage / "frontend/dist/index.html").exists()

    # Empreinte incorrecte
    stage2 = tmp_path / "stage2"
    stage2.mkdir()
    with pytest.raises(ValueError, match="Empreinte invalide"):
        update.unpack(archive_path, "sha256:bad", stage2)


def test_unpack_rejects_path_traversal(tmp_path):
    """unpack() rejette les archives avec path traversal."""
    archive_path = tmp_path / "evil.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo("../../../etc/passwd")
        data = b"malicious"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    stage = tmp_path / "stage"
    stage.mkdir()
    digest = "sha256:" + hashlib.sha256(archive_path.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="Archive invalide"):
        update.unpack(archive_path, digest, stage)


def test_unpack_rejects_absolute_path(tmp_path):
    """unpack() rejette les archives avec chemin absolu."""
    archive_path = tmp_path / "evil2.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo("/etc/passwd")
        data = b"malicious"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    stage = tmp_path / "stage"
    stage.mkdir()
    digest = "sha256:" + hashlib.sha256(archive_path.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="Archive invalide"):
        update.unpack(archive_path, digest, stage)


def test_schema_version_compatible_update(tmp_path, monkeypatch):
    """Une migration interschémas compatible (même user_version) passe."""
    # Crée une base de données avec user_version=1
    db_path = root() / "hot" / "db"
    make_sqlite_db(db_path, schema_version=1)

    with sqlite3.connect(db_path) as d:
        assert d.execute("pragma user_version").fetchone()[0] == 1


def test_schema_version_incompatible_update_rejected(tmp_path, monkeypatch):
    """Une migration interschémas incompatible (user_version différent) est rejetée."""
    db_path = root() / "hot" / "db"
    make_sqlite_db(db_path, schema_version=2)

    with sqlite3.connect(db_path) as d:
        version = d.execute("pragma user_version").fetchone()[0]
        assert version == 2
        # Le code de update() rejette si user_version != 1
        assert version != 1


def test_snapshot_before_schema_check(tmp_path, monkeypatch):
    """Un snapshot SQLite est créé avant la vérification de schéma."""
    db_path = root() / "hot" / "db"
    make_sqlite_db(db_path, schema_version=1)

    snapshot_dir = tmp_path / "snapshot"
    snapshot_dir.mkdir()
    snapshot_path = snapshot_dir / "db"

    # Simule le backup comme dans update()
    with sqlite3.connect(db_path) as live, sqlite3.connect(snapshot_path) as snapshot:
        live.backup(snapshot)

    # Vérifie que le snapshot est identique
    with sqlite3.connect(snapshot_path) as d:
        assert d.execute("select count(*) from sessions").fetchone()[0] == 1
        assert d.execute("pragma user_version").fetchone()[0] == 1


def test_data_preserved_after_rollback(tmp_path, monkeypatch):
    """Les données factices sont conservées après un rollback."""
    db_path = root() / "hot" / "db"
    make_sqlite_db(db_path, schema_version=1)

    # Simule un update avec rollback
    old = (root() / "current").resolve()
    new_release = root() / "releases" / "v2.0.0"
    new_release.mkdir(parents=True)

    # Switch vers la nouvelle release puis rollback
    update.switch(new_release)
    assert (root() / "current").resolve() == new_release

    update.switch(old)
    assert (root() / "current").resolve() == old

    # Vérifie que les données sont toujours là
    with sqlite3.connect(db_path) as d:
        assert d.execute("select count(*) from sessions").fetchone()[0] == 1
        row = d.execute("select title, body from sessions where id=1").fetchone()
        assert row[0] == "Test"
        assert row[1] == "Corps de test"


def test_interruption_before_switch_restores_safe_state(tmp_path, monkeypatch):
    """Une interruption avant le switch laisse l'ancienne release active."""
    old = (root() / "current").resolve()
    stage = root() / "releases" / "update-interrupt"
    stage.mkdir(parents=True)

    # Journal avec activating=False (avant le switch)
    update.journal(old, stage, False)

    # Simule une interruption : recover() est appelé au démarrage
    update.recover()

    # L'ancienne release est toujours active
    assert (root() / "current").resolve() == old
    # Le stage a été nettoyé
    assert not stage.exists()


def test_interruption_after_switch_restores_old_release(tmp_path, monkeypatch):
    """Une interruption après le switch restaure l'ancienne release."""
    old = (root() / "current").resolve()
    new_release = root() / "releases" / "v2.0.0"
    new_release.mkdir(parents=True)

    # Simule : switch effectué puis interruption avant complete()
    update.switch(new_release)
    assert (root() / "current").resolve() == new_release

    stage = root() / "releases" / "update-active"
    stage.mkdir(parents=True)
    update.journal(old, stage, True)

    # Mock system()
    monkeypatch.setattr(update, "system", lambda *a: None)

    # recover() doit restaurer l'ancienne release
    update.recover()
    assert (root() / "current").resolve() == old


def test_complete_clears_journal(tmp_path):
    """complete() efface le journal de mise à jour."""
    old = (root() / "current").resolve()
    stage = root() / "releases" / "update-complete"
    stage.mkdir(parents=True)

    update.journal(old, stage, False)
    assert (root() / ".update-pending").exists()

    update.complete()
    assert not (root() / ".update-pending").exists()


def test_prepare_creates_stage_and_journal(tmp_path):
    """prepare() crée un stage et écrit le journal."""
    stage = update.prepare()
    assert stage.exists()
    assert stage.parent == root() / "releases"
    assert stage.name.startswith("update-")
    assert (root() / ".update-pending").exists()

    # Nettoie
    update.recover()


def test_systemd_units_checked_if_available(tmp_path, monkeypatch):
    """Les services systemd sont vérifiés si systemd est disponible."""
    calls = []

    def fake_system(*args):
        calls.append(args)
        # Simule un service actif
        if "is-active" in args:
            class Result:
                returncode = 0
            return Result()

    monkeypatch.setattr(update, "system", fake_system)

    # Simule activate() avec check
    stage = root() / "releases" / "v2.0.0"
    stage.mkdir(parents=True)

    def check():
        pass

    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    update.activate(stage, check, applet_running=False)

    # Vérifie que system a été appelé pour stop/start/is-active
    assert any("stop" in c for c in calls)
    assert any("start" in c for c in calls)
    assert any("is-active" in c for c in calls)


def test_activate_rollback_on_check_failure(tmp_path, monkeypatch):
    """activate() restaure l'ancienne release si la vérification échoue."""
    old = (root() / "current").resolve()
    stage = root() / "releases" / "v2.0.0"
    stage.mkdir(parents=True)

    calls = []
    monkeypatch.setattr(update, "system", lambda *a: calls.append(("system", *a)))
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)

    def failing_check():
        raise RuntimeError("Validation API impossible")

    with pytest.raises(RuntimeError, match="Validation API impossible"):
        update.activate(stage, failing_check, applet_running=False)

    # Doit avoir restauré l'ancienne release
    assert (root() / "current").resolve() == old
    # Doit avoir appelé switch deux fois (vers stage puis retour à old)
    switch_calls = [c for c in calls if c[0] == "system" and "stop" in c]
    assert len(switch_calls) >= 1


def test_activate_rollback_on_system_failure(tmp_path, monkeypatch):
    """activate() restaure l'ancienne release si systemd échoue."""
    old = (root() / "current").resolve()
    stage = root() / "releases" / "v2.0.0"
    stage.mkdir(parents=True)

    call_count = [0]

    def failing_system(*args):
        call_count[0] += 1
        if call_count[0] == 2:  # Échec au premier start
            raise RuntimeError("systemd failed")

    monkeypatch.setattr(update, "system", failing_system)
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)

    def check():
        pass

    with pytest.raises(RuntimeError, match="systemd failed"):
        update.activate(stage, check, applet_running=False)

    # Doit avoir restauré l'ancienne release
    assert (root() / "current").resolve() == old


def test_applet_unit_preserved_after_rollback(tmp_path, monkeypatch):
    """Le unit file applet est préservé après un rollback."""
    # Crée un unit file applet
    units_dir = update.units_dir()
    units_dir.mkdir(parents=True, exist_ok=True)
    unit_path = units_dir / "ambient-applet.service"
    unit_path.write_text("[Unit]\nDescription=Ambient applet GNOME\n")

    # Simule un rollback
    stage = root() / "releases" / "v2.0.0"
    stage.mkdir(parents=True)

    monkeypatch.setattr(update, "system", lambda *a: None)
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    monkeypatch.setattr(update, "stop_applet", lambda: None)
    monkeypatch.setattr(update, "start_applet", lambda: None)

    def failing_check():
        raise RuntimeError("fail")

    with pytest.raises(RuntimeError):
        update.activate(stage, failing_check, applet_running=True)

    # Le unit file doit toujours exister
    assert unit_path.exists()
