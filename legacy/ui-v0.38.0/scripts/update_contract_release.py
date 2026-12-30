#!/usr/bin/env python3
"""Importe une Contract Release backend publiée et active son OpenAPI.

Le workflow officiel impose qu'une capacité backend ne soit consommée par l'UI
qu'après publication d'une Contract Release. Ce script valide l'archive,
archive la release reçue, remplace atomiquement contracts/current/ puis
régénère les types/metadata client.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
CURRENT = ROOT / "contracts" / "current"
RELEASES = ROOT / "contracts" / "releases"
UI_MANIFEST = ROOT / "ambient-ui-manifest.template.json"
REQUIRED_FILES = {
    "manifest.json",
    "openapi.json",
    "openapi.yaml",
    "CHANGELOG.md",
    "release-notes.md",
}
REQUIRED_DIRS = {"examples"}
TYPE_DIR_ALTERNATIVES = {"types", "typescript"}


from project_utils import fail, safe_extract_zip


def detect_release_root(extracted: Path) -> Path:
    candidates: list[Path] = []
    for manifest in extracted.rglob("manifest.json"):
        base = manifest.parent
        if (
            all((base / rel).is_file() for rel in REQUIRED_FILES)
            and all((base / rel).is_dir() for rel in REQUIRED_DIRS)
            and any((base / rel).is_dir() for rel in TYPE_DIR_ALTERNATIVES)
        ):
            candidates.append(base)
    if len(candidates) != 1:
        fail(f"Contract Release invalide: une racine attendue, trouvé {len(candidates)}")
    return candidates[0]


def semver_tuple(value: str) -> tuple[int, int, int]:
    core = value.strip().split("-", 1)[0]
    parts = core.split(".")
    if len(parts) != 3:
        fail(f"version SemVer invalide: {value!r}")
    try:
        return tuple(int(part) for part in parts)  # type: ignore[return-value]
    except ValueError:
        fail(f"version SemVer invalide: {value!r}")


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix().encode()
        h.update(len(rel).to_bytes(4, "big"))
        h.update(rel)
        h.update(path.read_bytes())
    return h.hexdigest()


def current_version() -> str:
    spec = json.loads((CURRENT / "openapi.json").read_text(encoding="utf-8"))
    return str(spec.get("info", {}).get("version", "")).strip()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Importe une Contract Release backend publiée et active son OpenAPI."
    )
    parser.add_argument("zip", type=Path, help="ambient-transcriber-api-contract-vX.Y.Z.zip")
    parser.add_argument(
        "--allow-downgrade",
        action="store_true",
        help="autorise explicitement une version de contrat inférieure (diagnostic uniquement)",
    )
    args = parser.parse_args()

    zip_path = args.zip.expanduser().resolve()
    if not zip_path.is_file():
        fail(f"ZIP introuvable: {zip_path}")

    with tempfile.TemporaryDirectory(prefix="ambient-contract-") as tmp:
        tmp_path = Path(tmp)
        safe_extract_zip(zip_path, tmp_path)
        source = detect_release_root(tmp_path)

        try:
            manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
            spec = json.loads((source / "openapi.json").read_text(encoding="utf-8"))
        except Exception as exc:
            fail(f"manifest/OpenAPI JSON invalide: {exc}")

        if manifest.get("schema_version") != 1:
            fail(f"schema manifest non supporté: {manifest.get('schema_version')!r}")
        if manifest.get("name") != "ambient-transcriber-api-contract":
            fail(f"nom de Contract Release inattendu: {manifest.get('name')!r}")
        if manifest.get("source_of_truth") != "openapi.yaml":
            fail("manifest invalide: source_of_truth doit être openapi.yaml")

        api_version = str(manifest.get("api_version", "")).strip()
        openapi_version = str(spec.get("info", {}).get("version", "")).strip()
        if api_version != openapi_version:
            fail(f"version incohérente: manifest={api_version!r}, OpenAPI={openapi_version!r}")

        incoming = semver_tuple(api_version)
        active_version = current_version()
        active = semver_tuple(active_version)
        ui_manifest = json.loads(UI_MANIFEST.read_text(encoding="utf-8"))
        ui_major = int(ui_manifest["api"]["major"])
        if incoming[0] != ui_major:
            fail(f"major API incompatible: UI={ui_major}, Contract Release={api_version}")
        if incoming < active and not args.allow_downgrade:
            fail(
                f"downgrade de contrat refusé: {active_version} -> {api_version}. "
                "Utilisez --allow-downgrade uniquement pour un diagnostic explicite."
            )

        RELEASES.mkdir(parents=True, exist_ok=True)
        archived = RELEASES / api_version
        if archived.exists():
            if tree_digest(archived) != tree_digest(source):
                fail(f"la Contract Release {api_version} est déjà archivée avec un contenu différent")
        else:
            shutil.copytree(source, archived)

        stage = CURRENT.parent / f".current-stage-{os.getpid()}"
        backup = CURRENT.parent / f".current-backup-{os.getpid()}"
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)
        shutil.copytree(source, stage)

        swapped = False
        try:
            if CURRENT.exists():
                CURRENT.replace(backup)
            stage.replace(CURRENT)
            swapped = True
            subprocess.run(
                ["node", str(ROOT / "scripts" / "generate-contracts.mjs")],
                cwd=ROOT,
                check=True,
            )
        except BaseException:
            if swapped and backup.exists():
                shutil.rmtree(CURRENT, ignore_errors=True)
                backup.replace(CURRENT)
            raise
        finally:
            shutil.rmtree(stage, ignore_errors=True)

        shutil.rmtree(backup, ignore_errors=True)
        resolved = manifest.get("resolved_ccrs") or []
        print(f"OK — Contract Release API {api_version} activée (précédente: {active_version}).")
        print(f"Source de vérité: {CURRENT / 'openapi.yaml'}")
        print(f"Release archivée: {archived}")
        print(f"Release notes: {CURRENT / 'release-notes.md'}")
        if resolved:
            print("CCR déclarées résolues par le backend: " + ", ".join(map(str, resolved)))
        print("Lancez `npm run check` puis implémentez uniquement les capacités publiées dans cet OpenAPI.")


if __name__ == "__main__":
    main()
