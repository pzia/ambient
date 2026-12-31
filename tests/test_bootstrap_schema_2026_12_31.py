"""Tests du bootstrap one-shot #142 avec bases SQLite factices."""

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "bootstrap_schema_2026_12_31",
    Path(__file__).parents[1] / "deploy" / "bootstrap_schema_2026_12_31.py",
)
assert SPEC is not None and SPEC.loader is not None
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)


def store_schema_sql() -> str:
    text = (Path(__file__).parents[1] / "ambient" / "store.py").read_text()
    start = text.index('d.executescript("""') + len('d.executescript("""')
    end = text.index('""")', start)
    return text[start:end]


def test_reference_matches_store_schema():
    with sqlite3.connect(":memory:") as d:
        d.executescript(store_schema_sql())
        assert bootstrap.schema_objects(d) == bootstrap.reference_objects()


def make_old_db(path: Path) -> None:
    with sqlite3.connect(path) as d:
        d.executescript(store_schema_sql())
        for name in sorted(bootstrap.ALLOWED_ADDITIONS):
            d.execute(f"drop table {name}")
        d.execute("pragma user_version=1")
        d.execute("insert into config values(1,'{}')")
        d.execute("insert into sessions(id,title) values(1,'Test')")


def test_dry_run_detects_only_allowed_additions(tmp_path):
    db_path = tmp_path / "live.db"
    make_old_db(db_path)
    with sqlite3.connect(db_path) as d:
        missing, extra, modified = bootstrap.schema_diff(
            bootstrap.schema_objects(d), bootstrap.reference_objects()
        )

    bootstrap.validate_diff(missing, extra, modified)
    assert {name for (_, name) in missing} == bootstrap.ALLOWED_ADDITIONS
    assert extra == []
    assert modified == []


def test_existing_workers_table_dry_run_and_apply(tmp_path, monkeypatch):
    """Reproduit le dry-run #142 avec la table paresseuse de la PR #122."""
    from ambient.store import WORKERS_DDL

    db_path = tmp_path / "live.db"
    backup_path = tmp_path / "backup.db"
    make_old_db(db_path)
    with sqlite3.connect(db_path) as d:
        d.execute(WORKERS_DDL)
        d.execute("insert into workers(worker,state) values('jobs','running')")
        missing, extra, modified = bootstrap.schema_diff(
            bootstrap.schema_objects(d), bootstrap.reference_objects()
        )

    bootstrap.validate_diff(missing, extra, modified)
    expected = {"job_versions", "speaker_profiles", "speaker_assignments"}
    assert {name for (_, name) in missing} == expected
    assert extra == [] and modified == []

    monkeypatch.setattr(bootstrap, "active_services", lambda: [])
    names = bootstrap.apply_migration(
        db_path, backup_path, bootstrap.reference_objects()
    )
    assert set(names) == expected
    with sqlite3.connect(db_path) as live:
        assert bootstrap.schema_objects(live) == bootstrap.reference_objects()
        assert live.execute(
            "select state from workers where worker='jobs'"
        ).fetchone()[0] == "running"


def test_apply_migration_preserves_data_and_backup(tmp_path, monkeypatch):
    db_path = tmp_path / "live.db"
    backup_path = tmp_path / "backup.db"
    make_old_db(db_path)
    monkeypatch.setattr(bootstrap, "active_services", lambda: [])

    names = bootstrap.apply_migration(
        db_path, backup_path, bootstrap.reference_objects()
    )

    assert set(names) == bootstrap.ALLOWED_ADDITIONS
    with sqlite3.connect(db_path) as live:
        assert bootstrap.schema_objects(live) == bootstrap.reference_objects()
        assert live.execute("select title from sessions").fetchone()[0] == "Test"
        assert live.execute("select value from config").fetchone()[0] == "{}"
    with sqlite3.connect(backup_path) as backup:
        assert backup.execute("select title from sessions").fetchone()[0] == "Test"
        remaining = {
            row[0]
            for row in backup.execute(
                "select name from sqlite_master where type='table'"
            )
        }
        assert remaining.isdisjoint(bootstrap.ALLOWED_ADDITIONS)


def test_apply_refuses_active_services_without_backup(tmp_path, monkeypatch):
    db_path = tmp_path / "live.db"
    backup_path = tmp_path / "backup.db"
    make_old_db(db_path)
    monkeypatch.setattr(bootstrap, "active_services", lambda: ["ambient-api"])

    with pytest.raises(RuntimeError, match="Services encore actifs"):
        bootstrap.apply_migration(db_path, backup_path, bootstrap.reference_objects())
    assert not backup_path.exists()


def test_active_services_refuses_unexpected_systemctl_error(monkeypatch):
    monkeypatch.setattr(
        bootstrap.subprocess,
        "run",
        lambda *a, **k: bootstrap.subprocess.CompletedProcess(
            args=a, returncode=4, stderr="gestionnaire indisponible"
        ),
    )

    with pytest.raises(RuntimeError, match="État illisible"):
        bootstrap.active_services()


def test_modified_existing_object_refused(tmp_path):
    db_path = tmp_path / "live.db"
    make_old_db(db_path)
    with sqlite3.connect(db_path) as d:
        d.execute("alter table sessions add column unexpected text")
        missing, extra, modified = bootstrap.schema_diff(
            bootstrap.schema_objects(d), bootstrap.reference_objects()
        )

    with pytest.raises(RuntimeError, match="Objets modifiés refusés"):
        bootstrap.validate_diff(missing, extra, modified)


def test_unexpected_missing_object_refused(tmp_path):
    db_path = tmp_path / "live.db"
    make_old_db(db_path)
    with sqlite3.connect(db_path) as d:
        d.execute("drop table runtime")
        missing, extra, modified = bootstrap.schema_diff(
            bootstrap.schema_objects(d), bootstrap.reference_objects()
        )

    with pytest.raises(RuntimeError, match="Ajouts inattendus refusés"):
        bootstrap.validate_diff(missing, extra, modified)


def test_main_dry_run_has_no_side_effect(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "live.db"
    backup_path = tmp_path / "backup.db"
    make_old_db(db_path)
    monkeypatch.setattr(
        sys,
        "argv",
        ["bootstrap", "--db", str(db_path), "--backup", str(backup_path)],
    )

    assert bootstrap.main() == 0
    assert not backup_path.exists()
    assert "Dry-run sans écriture" in capsys.readouterr().out
    with sqlite3.connect(db_path) as d:
        missing, _, _ = bootstrap.schema_diff(
            bootstrap.schema_objects(d), bootstrap.reference_objects()
        )
        assert {name for (_, name) in missing} == bootstrap.ALLOWED_ADDITIONS
