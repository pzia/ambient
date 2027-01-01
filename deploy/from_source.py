"""Upgrade an existing alpha from an explicitly trusted source checkout."""

import argparse
import fcntl
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path

import httpx
from packaging.version import Version

from ambient import update
from ambient.store import root

SOURCE = Path(__file__).resolve().parents[1]


def version(path):
    return Version(
        tomllib.loads((path / "pyproject.toml").read_text())["project"]["version"]
    )


def check_api(expected):
    token = (root() / "hot/token").read_text()
    with httpx.Client(timeout=2, trust_env=False) as client:
        for _ in range(25):
            try:
                response = client.get(
                    "http://127.0.0.1:8765/api/v1/status",
                    headers={"Authorization": "Bearer " + token},
                )
                if Version(response.raise_for_status().json()["version"]) == expected:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
    raise RuntimeError("API indisponible ou version inattendue")


def stage_sources(stage, old):
    for name in ("contracts", "frontend/dist", "ambient", "deploy", "gnome-extension"):
        shutil.copytree(
            SOURCE / name,
            stage / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    for name in ("LICENSE", "pyproject.toml", "uv.lock"):
        shutil.copy2(SOURCE / name, stage)
    shutil.copy2(old / "launcher", stage)
    update.fix_launcher_pypath(stage / "launcher")
    subprocess.run(
        ["uv", "sync", "--frozen", "--no-dev", "--no-install-project"],
        cwd=stage,
        check=True,
    )


def _norm_schema(rows):
    """Normalise le SQL stocké pour la comparaison de schémas (#186) :
    ALTER TABLE ADD COLUMN réécrit le SQL avec un espace après la virgule
    (``, created real``) là où un CREATE neuf n'en a pas. La comparaison
    ignore les espaces autour des ponctuateurs, sans toucher aux littéraux.
    """
    return [
        (name, re.sub(r"\s*([,()])\s*", r"\1", sql)) for name, sql in rows
    ]


def validate(stage, backup):
    # Restore a verified text-only backup into a disposable XDG home.
    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, XDG_DATA_HOME=folder)

        def run(*cmd):
            return subprocess.check_output([stage / "launcher", *cmd], env=env)

        run("setup")
        schema = (
            "select name,sql from sqlite_master where sql is not null order by name"
        )
        with (
            sqlite3.connect(Path(folder) / "ambient/hot/db") as candidate,
            sqlite3.connect(
                (root() / "hot/db").as_uri() + "?mode=ro", uri=True
            ) as live,
        ):
            # #186 : la base live peut être en v1. On migre une COPIE de live
            # au schéma courant (live reste intacte, ouverte en lecture seule)
            # avant de comparer les schémas avec la candidate v2 : cela prouve
            # que la migration v1 → v2 produit exactement le schéma attendu.
            from ambient.store import migrate_to_current

            migrated = sqlite3.connect(Path(folder) / "live-migrated.db")
            try:
                live.backup(migrated)
                migrate_to_current(migrated)
                candidate_version = candidate.execute(
                    "pragma user_version"
                ).fetchone()[0]
                migrated_version = migrated.execute(
                    "pragma user_version"
                ).fetchone()[0]
                if candidate_version != migrated_version:
                    raise RuntimeError("Migration non compatible")
                if _norm_schema(candidate.execute(schema).fetchall()) != _norm_schema(
                    migrated.execute(schema).fetchall()
                ):
                    raise RuntimeError("Schéma différent")
            finally:
                migrated.close()
        subprocess.run([root() / "current/launcher", "backup", backup], check=True)
        with backup.open("rb") as f:
            os.fsync(f.fileno())
        update.sync_dir(backup.parent)
        env["XDG_DATA_HOME"] = str(Path(folder) / "restored")
        run("restore", backup)
        if json.loads(run("doctor", "--deep", "--json"))["integrity"] != "ok":
            raise RuntimeError("Copie SQLite invalide")


def deploy(backup):
    if not (SOURCE / "frontend/dist/index.html").is_file():
        raise RuntimeError("Compiler l’interface avant le déploiement")
    with (root() / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        update.recover()
        old = (root() / "current").resolve(strict=True)
        expected = version(SOURCE)
        if version(old) >= expected:
            raise RuntimeError("Version identique ou plus récente déjà installée")
        for unit in update.UNITS:
            update.system("is-active", unit)
        if shutil.disk_usage(root()).free < 1_000_000_000:
            raise RuntimeError("Espace disque insuffisant")
        if json.loads(subprocess.check_output([old / "launcher", "doctor", "--json"]))[
            "record"
        ]:
            raise RuntimeError("Suspendre la capture avant de continuer")
        stage = update.prepare()
        try:
            stage_sources(stage, old)
            validate(stage, backup)
            update.activate(stage, lambda: check_api(expected))
        except Exception:
            update.recover()
            raise
        print(
            f"Version activée {expected}. Version précédente conservée dans releases/{old.name}."
        )


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", required=True, type=Path)
    deploy(parser.parse_args().backup.absolute())
