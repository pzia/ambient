"""Tests du canal Git d'update (ticket #49).

Tests dans des racines XDG isolées avec sources, dépôts et bases SQLite factices.
Aucune donnée utilisateur réelle, aucune mise à jour du poste réel.
"""

import hashlib
import io
import json
import os
import sqlite3
import subprocess as sp
import tarfile
import time
from pathlib import Path

import pytest

from ambient import update
from ambient.store import db, init, root, settings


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


def make_source_tree(tmp_path: Path, version: str = "2.0.0") -> Path:
    """Crée une arborescence de sources factice."""
    src = tmp_path / "source"
    src.mkdir(parents=True)
    (src / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    (src / "ambient").mkdir()
    (src / "ambient/__init__.py").write_text("")
    (src / "frontend").mkdir()
    (src / "frontend/package.json").write_text("{}")
    (src / "frontend/dist").mkdir()
    (src / "frontend/dist/index.html").write_text("<html></html>")
    (src / "contracts").mkdir()
    (src / "deploy").mkdir()
    return src


def make_source_archive(tmp_path: Path, version: str = "2.0.0") -> Path:
    """Crée une archive tar.gz de sources factice (format GitHub tarball)."""
    archive_path = tmp_path / f"source-{version}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        prefix = f"pzia-ambient-{version[:7]}/"

        def add_file(name: str, data: bytes, mode: int = 0o644):
            info = tarfile.TarInfo(prefix + name)
            info.size = len(data)
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))

        add_file("pyproject.toml", f'[project]\nversion = "{version}"\n'.encode())
        add_file("ambient/__init__.py", b"")
        add_file("frontend/package.json", b"{}")
        add_file("frontend/dist/index.html", b"<html></html>")
        add_file("contracts/openapi.json", b"{}")
        add_file("deploy/install.sh", b"#!/bin/sh\n", 0o755)
    return archive_path


def make_sqlite_db(path: Path, schema_version: int = 1, with_table: bool = True):
    """Crée une base SQLite factice."""
    if path.exists():
        path.unlink()
    for suffix in ("-wal", "-shm"):
        wal = Path(str(path) + suffix)
        if wal.exists():
            wal.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as d:
        d.execute("pragma journal_mode=wal")
        d.execute(f"pragma user_version={schema_version}")
        d.execute("create table if not exists config(id integer primary key, value text)")
        if with_table:
            d.execute("create table if not exists sessions(id integer primary key, title text)")
            d.execute("insert into config values(1, '{}')")
            d.execute("insert into sessions values(1, 'Test')")
        d.commit()


def store_schema_sql() -> str:
    text = (Path(__file__).parents[1] / "ambient" / "store.py").read_text()
    start = text.index('d.executescript("""') + len('d.executescript("""')
    end = text.index('""")', start)
    return text[start:end]


# ---------------------------------------------------------------------------
# Tests : résolution de revision Git
# ---------------------------------------------------------------------------


def test_resolve_git_ref_full_sha():
    """Un SHA complet de 40 caractères est retourné tel quel."""
    sha = "a" * 40
    # Pas de client HTTP nécessaire pour un SHA complet
    class FakeClient:
        def get(self, *a, **k):
            raise AssertionError("Ne doit pas appeler l'API pour un SHA complet")

    result = update.resolve_git_ref(FakeClient(), sha)
    assert result == sha


def test_resolve_git_ref_default_main():
    """Sans ref, utilise main (résolu via l'API)."""
    class FakeResponse:
        status_code = 200

        def json(self):
            return {"commit": {"sha": "b" * 40}}

    class FakeClient:
        def get(self, url, **kwargs):
            assert "branches/main" in url
            return FakeResponse()

    result = update.resolve_git_ref(FakeClient(), None)
    assert result == "b" * 40


def test_resolve_git_ref_branch():
    """Une branche est résolue en SHA via l'API."""
    class FakeResponse:
        status_code = 200

        def json(self):
            return {"commit": {"sha": "c" * 40}}

    class FakeClient:
        def get(self, url, **kwargs):
            if "branches/feat" in url:
                return FakeResponse()
            raise AssertionError(f"URL inattendue: {url}")

    result = update.resolve_git_ref(FakeClient(), "feat")
    assert result == "c" * 40


def test_resolve_git_ref_tag():
    """Un tag est résolu en SHA via l'API (après échec branches)."""
    class FakeResponse:
        def __init__(self, status_code, data=None):
            self.status_code = status_code
            self._data = data or {}

        def json(self):
            return self._data

    class FakeClient:
        def get(self, url, **kwargs):
            if "branches/v1.0" in url:
                return FakeResponse(404)
            if "tags/v1.0" in url:
                return FakeResponse(200, {"commit": {"sha": "d" * 40}})
            raise AssertionError(f"URL inattendue: {url}")

    result = update.resolve_git_ref(FakeClient(), "v1.0")
    assert result == "d" * 40


# ---------------------------------------------------------------------------
# Tests : extraction sûre d'archive
# ---------------------------------------------------------------------------


def test_safe_extract_github_tarball(tmp_path):
    """safe_extract gère le sous-répertoire unique des tarballs GitHub."""
    archive = make_source_archive(tmp_path, "2.0.0")
    stage = tmp_path / "stage"
    stage.mkdir()

    update.safe_extract(archive, stage)

    assert (stage / "pyproject.toml").is_file()
    assert (stage / "ambient/__init__.py").is_file()
    assert (stage / "frontend/dist/index.html").is_file()
    # Le sous-répertoire GitHub a été remonté
    assert not any(p.is_dir() and p.name.startswith("pzia-ambient-") for p in stage.iterdir())


def test_safe_extract_rejects_path_traversal(tmp_path):
    """safe_extract refuse les archives avec path traversal."""
    archive_path = tmp_path / "evil.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo("../../../etc/passwd")
        data = b"malicious"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    stage = tmp_path / "stage"
    stage.mkdir()

    with pytest.raises(ValueError, match="Archive invalide"):
        update.safe_extract(archive_path, stage)


def test_safe_extract_rejects_absolute_path(tmp_path):
    """safe_extract refuse les chemins absolus."""
    archive_path = tmp_path / "evil2.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        info = tarfile.TarInfo("/etc/passwd")
        data = b"malicious"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    stage = tmp_path / "stage"
    stage.mkdir()

    with pytest.raises(ValueError, match="Archive invalide"):
        update.safe_extract(archive_path, stage)


# ---------------------------------------------------------------------------
# Tests : détection des changements de composants
# ---------------------------------------------------------------------------


def test_detect_component_changes_no_changes(tmp_path):
    """Aucune changement détecté entre arborescences identiques."""
    old = make_source_tree(tmp_path / "old", "1.0.0")
    new = make_source_tree(tmp_path / "new", "1.0.0")
    # Rend les arborescences identiques
    import shutil
    shutil.rmtree(new)
    shutil.copytree(old, new)

    changed = update.detect_component_changes(old, new)
    assert changed == set()


def test_detect_component_changes_frontend(tmp_path):
    """Un changement frontend est détecté."""
    old = make_source_tree(tmp_path / "old", "1.0.0")
    new = make_source_tree(tmp_path / "new", "1.0.0")
    (new / "frontend/package.json").write_text('{"name": "changed"}')

    changed = update.detect_component_changes(old, new)
    assert "frontend" in changed


def test_detect_component_changes_backend(tmp_path):
    """Un changement backend (ambient/, pyproject.toml) est détecté."""
    old = make_source_tree(tmp_path / "old", "1.0.0")
    new = make_source_tree(tmp_path / "new", "2.0.0")

    changed = update.detect_component_changes(old, new)
    assert "backend" in changed


def test_detect_component_changes_new_file(tmp_path):
    """Un nouveau fichier dans un composant est détecté."""
    old = make_source_tree(tmp_path / "old", "1.0.0")
    new = make_source_tree(tmp_path / "new", "1.0.0")
    (new / "ambient/nouveau.py").write_text("# nouveau")

    changed = update.detect_component_changes(old, new)
    assert "backend" in changed


# ---------------------------------------------------------------------------
# Tests : manifeste des modèles
# ---------------------------------------------------------------------------


def test_load_model_manifest_absent(tmp_path):
    """Pas de manifeste → liste vide."""
    src = make_source_tree(tmp_path)
    models = update.load_model_manifest(src)
    assert models == []


def test_load_model_manifest_present(tmp_path):
    """Manifeste valide est chargé."""
    src = make_source_tree(tmp_path)
    (src / "models").mkdir()
    manifest = {
        "models": [
            {
                "name": "tiny.fr",
                "url": "https://example.com/tiny.fr",
                "sha256": "a" * 64,
                "license": "MIT",
                "version": "1.0",
            }
        ]
    }
    (src / "models/manifest.json").write_text(json.dumps(manifest))

    models = update.load_model_manifest(src)
    assert len(models) == 1
    assert models[0]["name"] == "tiny.fr"


def test_load_model_manifest_incomplete(tmp_path):
    """Manifeste incomplet → erreur."""
    src = make_source_tree(tmp_path)
    (src / "models").mkdir()
    (src / "models/manifest.json").write_text(
        json.dumps({"models": [{"name": "incomplet"}]})
    )

    with pytest.raises(ValueError, match="Manifeste modèle incomplet"):
        update.load_model_manifest(src)


# ---------------------------------------------------------------------------
# Tests : migrations SQLite
# ---------------------------------------------------------------------------


def test_snapshot_database(tmp_path):
    """snapshot_database crée une copie cohérente."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)

    snapshot = tmp_path / "snapshot.db"
    update.snapshot_database(snapshot)

    assert snapshot.is_file()
    with sqlite3.connect(snapshot) as d:
        assert d.execute("pragma user_version").fetchone()[0] == 1
        assert d.execute("select count(*) from sessions").fetchone()[0] == 1


def test_compare_schemas_identical(tmp_path):
    """compare_schemas retourne True pour des schémas identiques."""
    db_a = tmp_path / "a.db"
    db_b = tmp_path / "b.db"
    make_sqlite_db(db_a, schema_version=1)
    make_sqlite_db(db_b, schema_version=1)

    assert update.compare_schemas(db_a, db_b) is True


def test_compare_schemas_different(tmp_path):
    """compare_schemas retourne False pour des schémas différents."""
    db_a = tmp_path / "a.db"
    db_b = tmp_path / "b.db"
    make_sqlite_db(db_a, schema_version=1, with_table=True)
    make_sqlite_db(db_b, schema_version=1, with_table=False)

    assert update.compare_schemas(db_a, db_b) is False


def test_get_user_version(tmp_path):
    """get_user_version lit la version du schéma."""
    db_path = tmp_path / "test.db"
    make_sqlite_db(db_path, schema_version=1)
    assert update.get_user_version(db_path) == 1

    make_sqlite_db(db_path, schema_version=2)
    assert update.get_user_version(db_path) == 2


def test_run_schema_migrations_identical(tmp_path):
    """Un schéma identique ne déclenche aucune écriture de migration."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)
    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=1)
    snapshot = tmp_path / "snapshot.db"

    assert update.run_schema_migrations(live_db, source_db, snapshot) is False
    assert snapshot.is_file()


def test_run_schema_migrations_incompatible_version(tmp_path):
    """run_schema_migrations refuse les versions incompatibles : live plus
    récente que source, ou source au-delà du schéma connu du binaire."""
    live_db = root() / "hot/db"
    source_db = tmp_path / "source.db"
    snapshot = tmp_path / "snapshot.db"
    # live plus récente que source → refus
    make_sqlite_db(live_db, schema_version=2)
    make_sqlite_db(source_db, schema_version=1)
    with pytest.raises(RuntimeError, match="Migration non compatible"):
        update.run_schema_migrations(live_db, source_db, snapshot)
    # source au-delà du schéma connu → refus
    make_sqlite_db(live_db, schema_version=1)
    make_sqlite_db(source_db, schema_version=99)
    with pytest.raises(RuntimeError, match="Migration non compatible"):
        update.run_schema_migrations(live_db, source_db, snapshot)


def test_run_schema_migrations_additive_table_preserves_data(tmp_path):
    """Une table additive est migrée sans toucher aux données existantes."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)
    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=1)
    with sqlite3.connect(source_db) as d:
        d.execute("create table job_versions(id integer primary key,result text)")
    snapshot = tmp_path / "snapshot.db"

    assert update.run_schema_migrations(live_db, source_db, snapshot) is True
    assert update.compare_schemas(live_db, source_db)
    with sqlite3.connect(live_db) as d:
        assert d.execute("select count(*) from sessions").fetchone()[0] == 1
        assert d.execute("select title from sessions").fetchone()[0] == "Test"
    with sqlite3.connect(snapshot) as d:
        assert d.execute(
            "select count(*) from sqlite_master where name='job_versions'"
        ).fetchone()[0] == 0


def test_run_schema_migrations_current_store_additions(tmp_path):
    """Le cas #142 avec workers déjà présent migre et reste idempotent."""
    additions = {"job_versions", "speaker_profiles", "speaker_assignments"}
    old_schema = "\n".join(
        line
        for line in store_schema_sql().splitlines()
        if not any(name in line for name in additions)
    )
    live_db = tmp_path / "live.db"
    source_db = tmp_path / "source.db"
    with sqlite3.connect(live_db) as d:
        d.executescript(old_schema)
        d.execute("insert into sessions(id,title) values(1,'Test')")
        d.execute("insert into workers(worker,state) values('jobs','running')")
    with sqlite3.connect(source_db) as d:
        d.executescript(store_schema_sql())

    snapshot = tmp_path / "snapshot.db"
    assert update.run_schema_migrations(live_db, source_db, snapshot) is True
    assert update.compare_schemas(live_db, source_db)
    assert update.run_schema_migrations(
        live_db, source_db, tmp_path / "snapshot-2.db"
    ) is False
    with sqlite3.connect(live_db) as d:
        assert d.execute("select title from sessions").fetchone()[0] == "Test"
        assert d.execute(
            "select state from workers where worker='jobs'"
        ).fetchone()[0] == "running"


def test_run_schema_migrations_additive_index(tmp_path):
    """Un index additif est créé après les tables manquantes."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)
    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=1)
    with sqlite3.connect(source_db) as d:
        d.execute("create index sessions_title on sessions(title)")

    assert update.run_schema_migrations(
        live_db, source_db, tmp_path / "snapshot.db"
    ) is True
    assert update.compare_schemas(live_db, source_db)


def test_run_schema_migrations_modified_object_refused(tmp_path):
    """Une modification d'une table existante est refusée sans écriture."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)
    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=1)
    with sqlite3.connect(source_db) as d:
        d.execute("alter table sessions add column body text")
    snapshot = tmp_path / "snapshot.db"

    with pytest.raises(RuntimeError, match="Modification du schéma refusée"):
        update.run_schema_migrations(live_db, source_db, snapshot)
    assert update.compare_schemas(live_db, snapshot)


def test_run_schema_migrations_removed_object_refused(tmp_path):
    """La disparition d'un objet live dans la source est refusée."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1, with_table=True)
    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=1, with_table=False)

    with pytest.raises(RuntimeError, match="Objet live absent de la source"):
        update.run_schema_migrations(live_db, source_db, tmp_path / "snapshot.db")


def test_run_schema_migrations_unsupported_addition_refused(tmp_path):
    """Les vues et autres objets non tables/index sont refusés."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)
    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=1)
    with sqlite3.connect(source_db) as d:
        d.execute("create view session_titles as select title from sessions")

    with pytest.raises(RuntimeError, match="Ajout de schéma non supporté"):
        update.run_schema_migrations(live_db, source_db, tmp_path / "snapshot.db")


def test_run_schema_migrations_rolls_back_on_error(tmp_path, monkeypatch):
    """Une erreur pendant les DDL annule toute la transaction."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)
    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=1)
    monkeypatch.setattr(
        update,
        "additive_schema_statements",
        lambda *_: ["create table added(id integer primary key)", "invalid sql"],
    )

    with pytest.raises(sqlite3.OperationalError):
        update.run_schema_migrations(live_db, source_db, tmp_path / "snapshot.db")
    with sqlite3.connect(live_db) as d:
        assert d.execute(
            "select count(*) from sqlite_master where name='added'"
        ).fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Tests : rétention des sauvegardes techniques
# ---------------------------------------------------------------------------


def test_create_tech_backup(tmp_path):
    """create_tech_backup crée une archive ZIP avec la base."""
    live_db = root() / "hot/db"
    make_sqlite_db(live_db, schema_version=1)

    backup = update.create_tech_backup("test")
    assert backup.is_file()
    assert backup.parent == update.tech_backups_dir()
    assert backup.name.startswith(update.TECH_BACKUP_PREFIX)

    import zipfile
    with zipfile.ZipFile(backup) as z:
        assert "database" in z.namelist()
        assert "sha256" in z.namelist()
        data = z.read("database")
        assert hashlib.sha256(data).hexdigest() == z.read("sha256").decode()


def test_enforce_tech_backup_retention_count(tmp_path, monkeypatch):
    """La rétention limite à MAX_TECH_BACKUPS versions."""
    backup_dir = update.tech_backups_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Crée 5 backups factices
    for i in range(5):
        p = backup_dir / f"{update.TECH_BACKUP_PREFIX}test-{i}.zip"
        p.write_bytes(b"dummy")
        # Espace les mtimes
        old_time = time.time() - (i * 3600)
        os.utime(p, (old_time, old_time))

    update.enforce_tech_backup_retention()

    remaining = list(backup_dir.glob(f"{update.TECH_BACKUP_PREFIX}*.zip"))
    assert len(remaining) <= update.MAX_TECH_BACKUPS


def test_enforce_tech_backup_retention_age(tmp_path, monkeypatch):
    """La rétention supprime les backups de plus de 24h."""
    backup_dir = update.tech_backups_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Backup récent (1h)
    recent = backup_dir / f"{update.TECH_BACKUP_PREFIX}recent.zip"
    recent.write_bytes(b"dummy")
    recent_time = time.time() - 3600
    os.utime(recent, (recent_time, recent_time))

    # Backup vieux (48h)
    old = backup_dir / f"{update.TECH_BACKUP_PREFIX}old.zip"
    old.write_bytes(b"dummy")
    old_time = time.time() - 48 * 3600
    os.utime(old, (old_time, old_time))

    update.enforce_tech_backup_retention()

    assert recent.is_file(), "Backup récent doit être conservé"
    assert not old.is_file(), "Backup de plus de 24h doit être supprimé"


def test_enforce_tech_backup_retention_keeps_snapshot(tmp_path):
    """Le snapshot de rollback en cours n'est jamais supprimé."""
    backup_dir = update.tech_backups_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Crée des backups vieux
    for i in range(5):
        p = backup_dir / f"{update.TECH_BACKUP_PREFIX}test-{i}.zip"
        p.write_bytes(b"dummy")
        old_time = time.time() - (i * 48 * 3600)
        os.utime(p, (old_time, old_time))

    # Snapshot à conserver (même s'il est vieux)
    keep = backup_dir / f"{update.TECH_BACKUP_PREFIX}keep-me.zip"
    keep.write_bytes(b"snapshot")
    old_time = time.time() - 72 * 3600
    os.utime(keep, (old_time, old_time))

    update.enforce_tech_backup_retention(keep_snapshot=keep)

    assert keep.is_file(), "Le snapshot de rollback doit être conservé"


def test_tech_backups_distinct_from_user_backups(tmp_path):
    """Les backups techniques sont dans un répertoire distinct."""
    tech_dir = update.tech_backups_dir()
    assert tech_dir == root() / "backups" / "technical"
    # Les backups utilisateur sont elsewhere (ambient backup → fichier ZIP utilisateur)


# ---------------------------------------------------------------------------
# Tests : décision de déploiement par revision (version identique mais nouveau code)
# ---------------------------------------------------------------------------


def test_deployment_decision_newer_version():
    """Une version supérieure déclenche toujours le déploiement."""
    assert (
        update.deployment_decision("2.0.0a3", "2.0.0a2", None, "a" * 40) == "deploy"
    )


def test_deployment_decision_same_version_same_rev_up_to_date():
    """Même version et même revision : déjà à jour."""
    sha = "a" * 40
    assert (
        update.deployment_decision("2.0.0a2", "2.0.0a2", sha, sha) == "up-to-date"
    )


def test_deployment_decision_same_version_new_rev_deploys():
    """Même version mais revision différente : de nouveaux commits à déployer."""
    assert (
        update.deployment_decision(
            "2.0.0a2", "2.0.0a2", "b" * 40, "a" * 40
        )
        == "deploy"
    )


def test_deployment_decision_same_version_untracked_install_deploys():
    """Installation sans revision tracée (from_source) : on déploie pour tracer."""
    assert (
        update.deployment_decision("2.0.0a2", "2.0.0a2", None, "a" * 40) == "deploy"
    )


def test_deployment_decision_older_version_downgrade():
    """Une version strictement inférieure est refusée (pas de rétrogradation)."""
    assert (
        update.deployment_decision("2.0.0a1", "2.0.0a2", None, "a" * 40)
        == "downgrade"
    )
    assert (
        update.deployment_decision(
            "2.0.0a1", "2.0.0a2", "b" * 40, "a" * 40
        )
        == "downgrade"
    )


# ---------------------------------------------------------------------------
# Tests : compilation du frontend dans le stage
# ---------------------------------------------------------------------------


def test_build_frontend_runs_npm_in_stage_without_touching_sources(
    tmp_path, monkeypatch
):
    """build_frontend build dans le stage sans supprimer ni copier les sources."""
    frontend = tmp_path / "frontend"
    (frontend / "src").mkdir(parents=True)
    (frontend / "package.json").write_text("{}")
    (frontend / "src/app.js").write_text("// source")
    calls = []
    monkeypatch.setattr(
        update.sp, "run", lambda cmd, **kw: calls.append((cmd, kw.get("cwd")))
    )
    update.build_frontend(tmp_path)
    assert calls == [
        (["npm", "ci"], frontend),
        (["npm", "run", "build"], frontend),
    ]
    assert (frontend / "src/app.js").is_file()
    assert (frontend / "package.json").is_file()


def test_build_frontend_without_package_json_does_nothing(tmp_path, monkeypatch):
    """Sans package.json, aucun build n'est lancé."""
    calls = []
    monkeypatch.setattr(update.sp, "run", lambda cmd, **kw: calls.append(cmd))
    update.build_frontend(tmp_path)
    assert calls == []


# ---------------------------------------------------------------------------
# Tests : état initial des services, capture et applet (ticket #49)
# ---------------------------------------------------------------------------


def test_service_states(monkeypatch):
    """service_states capture l'état actif de chaque unité."""
    active = {"ambient-api", "ambient-core"}

    def fake_run(cmd, **kwargs):
        unit = cmd[-1]
        return sp.CompletedProcess(cmd, 0 if unit in active else 3)

    monkeypatch.setattr(update.sp, "run", fake_run)
    states = update.service_states()
    assert states == {
        "ambient-api": True,
        "ambient-core": True,
    }


def test_service_states_systemctl_unavailable(monkeypatch):
    """Si systemctl est indisponible, toutes les unités sont considérées arrêtées."""

    def fake_run(cmd, **kwargs):
        raise OSError("systemctl not found")

    monkeypatch.setattr(update.sp, "run", fake_run)
    states = update.service_states()
    assert states == {
        "ambient-api": False,
        "ambient-core": False,
    }


def test_capture_active_and_set_record():
    """set_record suspend/réactive la capture sans toucher aux autres réglages."""
    assert update.capture_active() is False
    update.set_record(True)
    assert update.capture_active() is True
    with db() as d:
        assert settings(d).live is True
    update.set_record(False)
    assert update.capture_active() is False


def _mock_activate(monkeypatch, events):
    """Mole les effets de bord de activate() et journalise les appels."""
    monkeypatch.setattr(update, "system", lambda *a: events.append(("system", *a)))
    monkeypatch.setattr(update, "switch", lambda *a: events.append(("switch", *a)))
    monkeypatch.setattr(update.sp, "run", lambda *a, **k: None)
    monkeypatch.setattr(update, "set_record", lambda r: events.append(("set_record", r)))


def _stage():
    stage = root() / "releases" / "stage-test"
    stage.mkdir(parents=True, exist_ok=True)
    return stage


def test_activate_core_initially_stopped_not_restarted(monkeypatch):
    """core initialement arrêté n'est pas redémarré après le déploiement."""
    events = []
    _mock_activate(monkeypatch, events)
    initial_states = {
        "ambient-api": True,
        "ambient-core": False,
    }
    update.activate(
        _stage(), lambda: None, initial_states=initial_states, initial_record=False
    )
    assert ("system", "start", "ambient-api") in events
    assert ("system", "start", "ambient-core") not in events


def test_activate_api_initially_stopped_stopped_after_check(monkeypatch):
    """api initialement arrêtée est démarrée pour la validation puis rajoutée arrêtée."""
    events = []
    _mock_activate(monkeypatch, events)
    initial_states = {
        "ambient-api": False,
        "ambient-core": True,
    }
    update.activate(
        _stage(), lambda: None, initial_states=initial_states, initial_record=False
    )
    api_events = [
        e
        for e in events
        if len(e) == 3
        and e[0] == "system"
        and e[1] in ("start", "stop")
        and e[2] == "ambient-api"
    ]
    assert api_events[0] == ("system", "start", "ambient-api")
    assert api_events[-1] == ("system", "stop", "ambient-api")
    assert ("system", "start", "ambient-core") in events


def test_activate_initial_record_suspended_then_restored(monkeypatch):
    """La capture est suspendue avant l'arrêt et restaurée avant le redémarrage de core."""
    events = []
    _mock_activate(monkeypatch, events)
    initial_states = {
        "ambient-api": True,
        "ambient-core": True,
    }
    update.activate(
        _stage(), lambda: None, initial_states=initial_states, initial_record=True
    )
    stop_idx = events.index(("system", "stop", *update.UNITS))
    assert events.index(("set_record", False)) < stop_idx
    assert events.index(("set_record", True)) < events.index(
        ("system", "start", "ambient-core")
    )


def test_activate_rollback_restores_initial_state(monkeypatch):
    """En cas d'échec, l'état initial des services et de la capture est restauré."""
    events = []
    _mock_activate(monkeypatch, events)
    initial_states = {
        "ambient-api": True,
        "ambient-core": False,
    }

    def failing_check():
        raise RuntimeError("Validation API impossible")

    with pytest.raises(RuntimeError, match="Validation API impossible"):
        update.activate(
            _stage(),
            failing_check,
            initial_states=initial_states,
            initial_record=True,
        )
    assert ("set_record", True) in events
    old = (root() / "current").resolve()
    assert ("switch", old) in events
    assert ("system", "start", "ambient-api") in events
    # core initialement arrêté n'est pas redémarré pendant le rollback non plus
    assert events.count(("system", "start", "ambient-core")) == 0


def test_migration_deleguee_au_stage_condition(tmp_path):
    """#243 : la délégation au code du stage ne s'active que lorsque le code
    installé est plus ancien que le schéma source (saut de version)."""
    from ambient.store import SCHEMA_VERSION

    source_db = tmp_path / "source.db"
    make_sqlite_db(source_db, schema_version=SCHEMA_VERSION)
    assert update.migration_deleguee_au_stage(source_db) is False
    make_sqlite_db(source_db, schema_version=SCHEMA_VERSION - 1)
    assert update.migration_deleguee_au_stage(source_db) is False
    make_sqlite_db(source_db, schema_version=SCHEMA_VERSION + 1)
    assert update.migration_deleguee_au_stage(source_db) is True
