import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from . import spool
from .audio import room
from .store import db, root, rows, settings


def volumes():
    try:
        devices = json.loads(
            subprocess.check_output(
                ["lsblk", "-J", "-l", "-o", "UUID,MOUNTPOINT,FSTYPE"], timeout=3
            )
        )["blockdevices"]
        return {
            r["uuid"]: Path(r["mountpoint"])
            for r in devices
            if r["uuid"]
            and r["mountpoint"]
            and r["fstype"] in ("ext4", "btrfs", "xfs", "exfat")
            and os.path.ismount(r["mountpoint"])
            and os.access(r["mountpoint"], os.W_OK)
        }
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def folder(volume):
    if not volume:
        return root() / "archive"
    p = volumes()[volume] / "Ambient-2"
    if p.is_symlink():
        raise OSError
    p.mkdir(mode=0o700, exist_ok=True)
    return p


def location(a):
    if a["volume"] == "purged":
        raise KeyError
    if not a["volume"]:
        return root() / "hot" / a["id"]
    return folder(a["volume"]) / (a["id"] + ".wav")


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp = Path(f.name)
    try:
        if tmp.read_bytes() != data:
            raise OSError
        tmp.replace(path)
        fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


def finish_purge(a):
    path = location(a)
    if path.is_symlink():
        raise OSError("Lien audio")
    path.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    with db(True) as d:
        d.execute("delete from runtime where key=?", ("purge:" + a["id"],))


def maintain():
    with db(True) as d:
        # Repair duplicates left by older builds. No job means no future completion.
        d.execute(
            "update assets set done=? where done is null and not exists(select 1 from jobs where asset=assets.id)",
            (time.time(),),
        )
        pending = rows(
            d,
            "select id,value as volume from assets join runtime on key='purge:'||assets.id where volume='purged'",
        )
    for item in pending:
        try:
            finish_purge(item)
        except (KeyError, OSError):
            continue
    with db() as d:
        c = settings(d)
        docs = rows(d, "select id,body,rev from sessions")
        items = rows(
            d,
            "select * from assets where done is not null and volume!='purged' and not exists(select 1 from jobs where asset=assets.id and state!='completed') order by done",
        )
    try:
        dest = folder(c.volume)
    except (KeyError, OSError):
        dest = folder("")
    for doc in docs:
        path = dest / f"session-{doc['id']}.md"
        data = doc["body"].encode()
        if not path.exists() or path.is_symlink() or path.read_bytes() != data:
            publish(path, data)
    for a in items:
        try:
            path = location(a)
            if path.is_symlink() or not path.is_file():
                continue
            if a["done"] < time.time() - 86400 * c.days or (
                not room() and not a["volume"]
            ):
                with db(True) as d:
                    if d.execute(
                        "select pin from sessions where id=?", (a["sid"],)
                    ).fetchone()[0]:
                        continue
                    d.execute(
                        "insert into runtime values(?,?)",
                        ("purge:" + a["id"], a["volume"]),
                    )
                    d.execute(
                        "update assets set volume='purged' where id=?", (a["id"],)
                    )
                finish_purge(a)
            elif c.volume and not a["volume"] and dest != folder(""):
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != a["sha"]:
                    continue
                publish(folder(c.volume) / (a["id"] + ".wav"), data)
                with db(True) as d:
                    d.execute(
                        "update assets set volume=? where id=?", (c.volume, a["id"])
                    )
                path.unlink()
        except (KeyError, OSError):
            continue


def run():
    while True:
        if spool.pending_count():
            spool.recover()
        maintain()
        time.sleep(10)
