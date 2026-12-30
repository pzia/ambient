#!/usr/bin/env python3
"""Independent, fail-closed export for the documented v1 database."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import zipfile
from pathlib import Path


def fingerprint(p):
    s = p.lstat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def transcripts(conn):
    if conn.execute("pragma integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Base corrompue")
    tables = {
        r[0] for r in conn.execute("select name from sqlite_master where type='table'")
    }
    if not {"sessions", "segments"} <= tables:
        raise ValueError("Schéma inconnu")
    for sid, i, *values in conn.execute(
        "select session_id,id,raw_text,final_text,refined_text from segments order by session_id,id"
    ):
        for name, value in zip(("raw", "final", "refined"), values, strict=True):
            if value:
                yield int(sid), int(i), name, value.encode()
    if "session_documents" in tables:
        for sid, i, text in conn.execute(
            "select session_id,id,markdown from session_documents where mode in ('conversation','batch_transcript')"
        ):
            if text:
                yield int(sid), int(i), "document", text.encode()
    if "batch_transcriptions" in tables:
        for sid, i, md, raw in conn.execute(
            "select session_id,rowid,markdown,raw_markdown from batch_transcriptions"
        ):
            if md:
                yield int(sid), int(i), "markdown", md.encode()
            if raw:
                yield int(sid), int(i), "raw_markdown", raw.encode()
    if "batch_transcription_segments" in tables:
        for sid, i, text in conn.execute(
            "select b.session_id,s.id,s.text from batch_transcription_segments s left join batch_transcriptions b on s.batch_transcription_id=b.id"
        ):
            if text:
                yield int(sid), int(i), "batch", text.encode()
    if "batch_transcription_chunks" in tables:
        for sid, i, blob in conn.execute(
            "select b.session_id,c.rowid,c.segments_json from batch_transcription_chunks c left join batch_transcriptions b on c.batch_transcription_id=b.id"
        ):
            for n, item in enumerate(json.loads(blob)):
                yield int(sid), int(i), f"checkpoint-{n}", item["text"].encode()


def cleanup(out, purge=False):
    home = Path.home().resolve()
    base = (
        Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
        / "ambient-transcriber"
    )
    path = base / "hot/transcriber.sqlite3"
    if (
        not base.is_absolute()
        or path.resolve() != path
        or not base.is_relative_to(home)
        or ".." in base.parts
    ):
        raise ValueError("Racine ambiguë")
    if not path.exists():
        print("Base standard absente. Aucun effacement.")
        return
    files = [Path(str(path) + suffix) for suffix in ("", "-wal", "-shm", "-journal")]
    if any(
        p.is_symlink()
        or (
            p.exists()
            and (not p.is_file() or p.owner() != home.owner() or p.stat().st_nlink != 1)
        )
        for p in files
    ):
        raise ValueError("Propriété ambiguë")
    print(
        "Inventaire",
        path,
        "seule base standard prise en charge. Autres fichiers conservés.",
    )
    if not out:
        if purge:
            raise ValueError("ZIP obligatoire")
        return
    if out.resolve().is_relative_to(base):
        raise ValueError("Destination interne")
    if purge and Path("/run/systemd/system").exists():
        for unit in ("ambient-transcriber.service", "ambient-transcriber-api.service"):
            result = subprocess.run(
                ["systemctl", "--user", "show", unit, "-p", "LoadState", "--value"],
                capture_output=True,
                text=True,
            )
            if result.stdout.strip() == "loaded":
                subprocess.run(
                    ["systemctl", "--user", "disable", "--now", unit], check=True
                )
            elif result.stdout.strip() != "not-found":
                raise RuntimeError("État service inconnu")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        conn.execute("begin")
        conn.execute("select count(*) from sqlite_master").fetchone()
        initial = {p: fingerprint(p) for p in files if p.exists()}
        entries = list(transcripts(conn))
    finally:
        conn.close()
    if not entries:
        raise ValueError("Aucun texte, purge refusée")
    manifest = []
    with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED) as z:
        for sid, i, version, data in entries:
            name = f"{sid}/{i}-{version}.txt"
            z.writestr(name, data)
            manifest.append(
                dict(
                    session=sid,
                    version=version,
                    name=name,
                    sha256=hashlib.sha256(data).hexdigest(),
                )
            )
        z.writestr(
            "manifest.json",
            json.dumps(
                dict(source="transcriber.sqlite3", count=len(entries), files=manifest)
            ),
        )
    with zipfile.ZipFile(out) as z:
        if (
            z.testzip()
            or len(set(z.namelist())) != len(entries) + 1
            or json.loads(z.read("manifest.json"))["files"] != manifest
        ):
            raise ValueError
        for item in manifest:
            data = z.read(item["name"])
            data.decode()
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError
    with out.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        os.fsync(f.fileno())
    with Path(str(out) + ".sha256").open("x") as f:
        f.write(digest + "  " + out.name + "\n")
        f.flush()
        os.fsync(f.fileno())
    print(len(entries), "textes vérifiés")
    if purge:
        if not out.is_file() or hashlib.sha256(out.read_bytes()).hexdigest() != digest:
            raise ValueError
        if path.resolve() != path or initial != {
            p: fingerprint(p) for p in files if p.exists()
        }:
            raise RuntimeError("Base modifiée")
        for p in initial:
            p.unlink()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", type=Path)
    parser.add_argument("--purge", action="store_true")
    args = parser.parse_args()
    cleanup(args.zip, args.purge)
