#!/usr/bin/env python3
"""Installe atomiquement un ZIP de build UI selon le contrat d'hébergement."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile

from project_utils import safe_extract_zip

DEFAULT_TARGET = Path.home() / ".local/share/ambient-transcriber/ui"


def tree_signature(base: Path) -> list[tuple[str, bytes]]:
    return [
        (path.relative_to(base).as_posix(), path.read_bytes())
        for path in sorted(base.rglob("*"))
        if path.is_file()
    ]


def validate_bundle(bundle: Path) -> tuple[dict, str]:
    manifest_path = bundle / "ambient-ui-manifest.json"
    if not manifest_path.is_file() or not (bundle / "index.html").is_file() or not (bundle / "assets").is_dir():
        raise SystemExit("Bundle UI invalide: manifest, index.html ou assets/ absent")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or manifest.get("name") != "ambient-transcriber-ui":
        raise SystemExit("Manifest UI invalide ou non supporté")

    version = str(manifest.get("ui_version", "")).strip()
    if not version or "/" in version or ".." in version:
        raise SystemExit("ui_version invalide")
    return manifest, version


def install_release(bundle: Path, target: Path, version: str, *, reuse_existing: bool) -> Path:
    releases = target / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    release = releases / version

    if release.exists():
        if not reuse_existing:
            raise SystemExit(f"Release déjà installée (immuable): {release}")
        if tree_signature(release) != tree_signature(bundle):
            raise SystemExit(f"Release {version} déjà installée mais contenu différent: {release}")
        print(f"Release {version} déjà présente et identique; réactivation autorisée.")
        return release

    stage = releases / f".{version}.stage-{os.getpid()}"
    shutil.copytree(bundle, stage)
    stage.replace(release)
    return release


def activate_release(target: Path, version: str) -> None:
    current = target / "current"
    next_link = target / f".current-{os.getpid()}"
    try:
        next_link.symlink_to(Path("releases") / version, target_is_directory=True)
        next_link.replace(current)
    finally:
        if next_link.exists() or next_link.is_symlink():
            next_link.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("zip", type=Path, help="ambient-transcriber-ui-vX.Y.Z.zip")
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET)
    parser.add_argument(
        "--reuse-existing",
        action="store_true",
        help="réutilise une release existante si son contenu est strictement identique",
    )
    args = parser.parse_args()

    zip_path = args.zip.expanduser().resolve()
    target = args.target.expanduser().resolve()
    if not zip_path.is_file():
        raise SystemExit(f"ZIP introuvable: {zip_path}")

    with tempfile.TemporaryDirectory(prefix="ambient-ui-install-") as tmp:
        bundle = Path(tmp)
        safe_extract_zip(zip_path, bundle)
        _, version = validate_bundle(bundle)
        release = install_release(bundle, target, version, reuse_existing=args.reuse_existing)
        activate_release(target, version)

    print(f"UI {version} installée dans {release}")
    print(f"current -> releases/{version}")


if __name__ == "__main__":
    main()
