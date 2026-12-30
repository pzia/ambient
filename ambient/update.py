"""Only schema-compatible releases may switch in this alpha."""

import fcntl
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess as sp
import tarfile
import tempfile
import time
import tomllib
import uuid
from pathlib import Path

import httpx
from packaging.version import Version

from .store import db, root

REPO = "pzia/ambient"
UNITS = ["ambient-api", "ambient-core"]


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def journal(old, stage, activating):
    tmp = root() / ".update-writing"
    with tmp.open("w") as f:
        json.dump([str(old), str(stage), activating], f)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(root() / ".update-pending")
    sync_dir(root())


def complete():
    (root() / ".update-pending").unlink(missing_ok=True)
    sync_dir(root())


def recover():
    pending = root() / ".update-pending"
    if not pending.exists():
        return
    old_name, stage_name, activating = json.loads(pending.read_text())
    old, stage = Path(old_name), Path(stage_name)
    if (
        stage.parent != root() / "releases"
        or not stage.name.startswith("update-")
        or stage.is_symlink()
        or not old.is_dir()
        or old == stage
    ):
        raise RuntimeError("Journal de mise à jour invalide")
    if activating:
        system("stop", *UNITS)
        switch(old)
        system("start", *UNITS)
        system("is-active", *UNITS)
    if stage.exists():
        shutil.rmtree(stage)
        sync_dir(stage.parent)
    complete()


def prepare():
    stage = root() / "releases" / ("update-" + uuid.uuid4().hex)
    journal((root() / "current").resolve(strict=True), stage, False)
    stage.mkdir(mode=0o700)
    return stage


def switch(target):
    tmp = root() / ".next"
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(target)
    tmp.replace(root() / "current")
    sync_dir(root())


def unpack(path, digest, stage):
    if digest != "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError("Empreinte invalide")
    with tarfile.open(path) as t:
        members = t.getmembers()
        if sum(x.size for x in members) > 300_000_000 or any(
            not (x.isfile() or x.isdir())
            or Path(x.name).is_absolute()
            or ".." in Path(x.name).parts
            for x in members
        ):
            raise ValueError("Archive invalide")
        t.extractall(stage, filter="data")


def system(*args):
    sp.run(["systemctl", "--user", *args], check=True, timeout=45)


def activate(stage, check):
    old = (root() / "current").resolve(strict=True)
    sp.run(["sync", "-f", stage], check=True)
    journal(old, stage, True)
    system("stop", *UNITS)
    try:
        switch(stage)
        system("start", "ambient-api")
        check()
        system("start", "ambient-core")
        system("is-active", *UNITS)
    except BaseException:
        system("stop", *UNITS)
        switch(old)
        system("start", *UNITS)
        raise
    complete()


def update(pre):
    if (
        platform.machine() != "x86_64"
        or platform.freedesktop_os_release().get("VERSION_ID") != "26.04"
    ):
        raise RuntimeError("Ubuntu 26.04 x86_64 requis")
    with (
        (root() / "update.lock").open("a") as lock,
        tempfile.TemporaryDirectory() as folder,
        httpx.Client(timeout=60, trust_env=False) as client,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        recover()
        releases = (
            client.get(f"https://api.github.com/repos/{REPO}/releases")
            .raise_for_status()
            .json()
        )
        latest = max(
            (r for r in releases if not r["draft"] and (pre or not r["prerelease"])),
            key=lambda r: Version(r["tag_name"]),
            default=None,
        )
        current = tomllib.loads((root() / "current/pyproject.toml").read_text())[
            "project"
        ]["version"]
        if not latest or Version(latest["tag_name"]) <= Version(current):
            print("Aucune mise à jour")
            return
        asset = next(
            a for a in latest["assets"] if a["name"] == "ambient-linux-x86_64.tar.gz"
        )
        if (
            shutil.disk_usage(root()).free < 1_000_000_000
            or asset["size"] > 100_000_000
        ):
            raise OSError
        path = Path(folder) / asset["name"]
        path.write_bytes(
            client.get(asset["browser_download_url"], follow_redirects=True)
            .raise_for_status()
            .content
        )
        sp.run(
            [
                "gh",
                "attestation",
                "verify",
                path,
                "--repo",
                REPO,
                "--signer-workflow",
                REPO + "/.github/workflows/release.yml",
            ],
            check=True,
        )
        stage = prepare()
        unpack(path, asset["digest"], stage)
        version = tomllib.loads((stage / "pyproject.toml").read_text())["project"][
            "version"
        ]
        if Version(version) != Version(latest["tag_name"]):
            raise ValueError
        sp.run(
            ["uv", "sync", "--frozen", "--no-dev", "--no-install-project"],
            cwd=stage,
            check=True,
        )
        shutil.copy2(root() / "current/launcher", stage)
        env = dict(os.environ, XDG_DATA_HOME=folder)
        sp.run([stage / "launcher", "setup"], env=env, check=True)
        if not (stage / "frontend/dist/index.html").is_file():
            raise ValueError
        with db() as d:
            if d.execute("pragma user_version").fetchone()[0] != 1:
                raise ValueError

        with sqlite3.connect(Path(folder) / "ambient/hot/db") as d2:
            if d2.execute("pragma user_version").fetchone()[0] != 1:
                raise ValueError("Migration non compatible")

        def check():
            for _ in range(25):
                try:
                    r = client.get(
                        "http://127.0.0.1:8765/api/v1/status",
                        headers={
                            "Authorization": "Bearer "
                            + (root() / "hot/token").read_text()
                        },
                        timeout=2,
                    )
                    if Version(r.raise_for_status().json()["version"]) == Version(
                        version
                    ):
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.5)
            raise RuntimeError("Validation API impossible")

        # No writes to the live schema in this channel. Exercise setup on a
        # disposable SQLite snapshot and reject even an unversioned schema change.
        with (
            sqlite3.connect(Path(folder) / "ambient/hot/db") as snapshot,
            sqlite3.connect(root() / "hot/db") as live,
        ):
            schema = (
                "select name,sql from sqlite_master where sql is not null order by name"
            )
            if snapshot.execute(schema).fetchall() != live.execute(schema).fetchall():
                raise RuntimeError("Schéma différent")
            live.backup(snapshot)
        sp.run([stage / "launcher", "setup"], env=env, check=True)
        sp.run(
            [stage / "launcher", "doctor", "--deep"],
            env=env,
            check=True,
            stdout=sp.DEVNULL,
        )
        for unit in UNITS:
            system("is-active", unit)
        activate(stage, check)
