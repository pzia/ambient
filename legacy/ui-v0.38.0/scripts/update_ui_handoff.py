#!/usr/bin/env python3
"""Importe un handoff frontend moderne sans modifier le contrat actif.

La Contract Release reste la source de vérité. Ce script accepte uniquement un
bundle UI contenant l'OpenAPI de référence et les guides d'intégration, vérifie
qu'il correspond exactement à la version API active, l'archive puis remplace
atomiquement handoff/current/.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import shutil
import tempfile

from project_utils import fail, safe_extract_zip

ROOT = Path(__file__).resolve().parent.parent
HANDOFF_ROOT = ROOT / "handoff"
CURRENT = HANDOFF_ROOT / "current"
RELEASES = HANDOFF_ROOT / "releases"
CONTRACT = ROOT / "contracts" / "current" / "openapi.json"
CONTRACT_MANIFEST = ROOT / "contracts" / "current" / "manifest.json"
def detect_handoff_root(extracted: Path) -> Path:
    """Retourne la racine logique du bundle de handoff.

    Deux layouts sont acceptés :
    - legacy 1.18 : OpenAPI + guides directement à la racine logique ;
    - moderne 1.19+ : manifest.json à la racine, contrat sous contracts/ et
      guides sous docs/.

    Le bundle est archivé tel quel. Contrairement à une Contract Release,
    aucun fichier de handoff n'est copié dans contracts/current/.
    """
    candidates: list[Path] = []
    for manifest_path in extracted.rglob("manifest.json"):
        base = manifest_path.parent
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if manifest.get("name") != "ambient-transcriber-ui-handoff":
            continue
        if handoff_openapi_path(base).is_file():
            candidates.append(base)

    if not candidates:
        # Bundle compact 1.28+ : guide à la racine et contrat sous contracts/,
        # sans manifest de handoff dédié.
        for guide in extracted.rglob("FRONTEND_HANDOFF*.md"):
            base = guide.parent
            if (
                (base / "contracts" / "openapi.json").is_file()
                and (base / "contracts" / "openapi.yaml").is_file()
                and (base / "contracts" / "release-notes.md").is_file()
            ):
                candidates.append(base)

    if not candidates:
        # Compatibilité avec le bundle 1.18 historique sans manifest dédié.
        for openapi in extracted.rglob("openapi.json"):
            base = openapi.parent
            if (
                (base / "openapi.yaml").is_file()
                and (base / "release-notes.md").is_file()
                and any(base.glob("FRONTEND_HANDOFF*.md"))
            ):
                candidates.append(base)

    unique: list[Path] = []
    for candidate in sorted(set(candidates), key=lambda item: len(item.parts)):
        if not any(parent in candidate.parents for parent in unique):
            unique.append(candidate)
    if len(unique) != 1:
        fail(f"Handoff UI invalide: une racine attendue, trouvé {len(unique)}")
    return unique[0]


def handoff_openapi_path(root: Path) -> Path:
    direct = root / "openapi.json"
    if direct.is_file():
        return direct
    return root / "contracts" / "openapi.json"


def read_api_version(path: Path) -> str:
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        fail(f"OpenAPI JSON invalide ({path}): {exc}")
    version = str(spec.get("info", {}).get("version", "")).strip()
    if not version:
        fail(f"version API absente de {path}")
    return version


def ensure_handoff_manifest(root: Path, api_version: str) -> None:
    manifest_path = root / "manifest.json"
    if manifest_path.is_file():
        return
    backend_version = None
    try:
        contract_manifest = json.loads(CONTRACT_MANIFEST.read_text(encoding="utf-8"))
        backend_version = contract_manifest.get("backend_version")
    except Exception:
        pass
    sqlite_schema_version = None
    for guide in root.glob("FRONTEND_HANDOFF*.md"):
        match = re.search(r"SQLite\s*:\s*\*\*v(\d+)\*\*", guide.read_text(encoding="utf-8"))
        if match:
            sqlite_schema_version = int(match.group(1))
            break
    if sqlite_schema_version is None:
        release_notes = root / "contracts" / "release-notes.md"
        if release_notes.is_file():
            match = re.search(r"SQLite(?:\s+passe\s+à)?[^\n]*?v(\d+)", release_notes.read_text(encoding="utf-8"), re.IGNORECASE)
            if match:
                sqlite_schema_version = int(match.group(1))
    payload = {
        "schema_version": 1,
        "name": "ambient-transcriber-ui-handoff",
        "api_version": api_version,
        "backend_version": backend_version,
        "sqlite_schema_version": sqlite_schema_version,
        "source_layout": "compact",
    }
    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Archive/active un handoff frontend correspondant au contrat API actif."
    )
    parser.add_argument("zip", type=Path, help="ambient-transcriber-ui-handoff-vX.Y.Z.zip")
    args = parser.parse_args()

    zip_path = args.zip.expanduser().resolve()
    if not zip_path.is_file():
        fail(f"ZIP introuvable: {zip_path}")
    if not CONTRACT.is_file():
        fail("contrat actif introuvable; importer d'abord une Contract Release")

    active_api = read_api_version(CONTRACT)
    with tempfile.TemporaryDirectory(prefix="ambient-ui-handoff-") as tmp:
        extracted = Path(tmp)
        safe_extract_zip(zip_path, extracted)
        source = detect_handoff_root(extracted)
        handoff_api = read_api_version(handoff_openapi_path(source))
        if handoff_api != active_api:
            fail(
                f"handoff API {handoff_api} != contrat actif {active_api}. "
                "Importer d'abord la Contract Release correspondante avec update:contract."
            )

        RELEASES.mkdir(parents=True, exist_ok=True)
        archived = RELEASES / handoff_api
        if archived.exists():
            shutil.rmtree(archived)
        shutil.copytree(source, archived)
        ensure_handoff_manifest(archived, active_api)

        stage = HANDOFF_ROOT / f".current-stage-{os.getpid()}"
        backup = HANDOFF_ROOT / f".current-backup-{os.getpid()}"
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)
        shutil.copytree(source, stage)
        ensure_handoff_manifest(stage, active_api)
        if CURRENT.exists():
            CURRENT.replace(backup)
        stage.replace(CURRENT)
        shutil.rmtree(backup, ignore_errors=True)

    print(f"OK — handoff frontend API {active_api} importé.")
    print(f"Actif: {CURRENT}")
    print(f"Archivé: {archived}")
    print("Contrat actif inchangé: contracts/current/openapi.yaml reste la source normative.")


if __name__ == "__main__":
    main()
