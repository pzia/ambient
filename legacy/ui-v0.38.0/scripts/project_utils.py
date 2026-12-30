"""Primitives partagées par les scripts de packaging et de mise à jour.

Ce module reste volontairement limité à la bibliothèque standard afin de
préserver le caractère offline et sans dépendance du projet.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import stat
import sys
import zipfile


def fail(message: str, code: int = 2) -> None:
    print(f"ERREUR: {message}", file=sys.stderr)
    raise SystemExit(code)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def safe_extract_zip(zip_path: Path, destination: Path) -> None:
    """Extrait un ZIP après rejet des traversées de chemin et des symlinks."""
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            member = PurePosixPath(info.filename)
            if member.is_absolute() or ".." in member.parts:
                fail(f"chemin ZIP dangereux: {info.filename}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                fail(f"lien symbolique interdit dans le ZIP: {info.filename}")
            archive.extract(info, destination)
