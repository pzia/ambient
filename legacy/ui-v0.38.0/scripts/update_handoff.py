#!/usr/bin/env python3
"""Importe un handoff de bootstrap.

Depuis Contract Workflow v1, le handoff n'est plus le canal des évolutions
contractuelles. Par défaut ce script ne fait qu'archiver/remplacer le contexte
handoff/. L'option explicite --activate-bootstrap permet uniquement de réamorcer
contracts/current/ depuis l'OpenAPI du handoff (cas de bootstrap/migration).
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "handoff"
CURRENT = ROOT / "contracts" / "current"
REQUIRED = {
    "bundle.json",
    "contracts/openapi.json",
    "contracts/openapi.yaml",
    "docs/FRONTEND_HANDOFF.md",
    "docs/HOSTING_CONTRACT.md",
}


from project_utils import fail, safe_extract_zip


def detect_root(extracted: Path) -> Path:
    valid = []
    for bundle in extracted.rglob("bundle.json"):
        base = bundle.parent
        if all((base / rel).is_file() for rel in REQUIRED):
            valid.append(base)
    if len(valid) != 1:
        fail(f"ZIP invalide: une racine de handoff attendue, trouvé {len(valid)}")
    return valid[0]


def major(v: str) -> int:
    try:
        return int(v.split(".", 1)[0])
    except Exception:
        fail(f"version API invalide: {v}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Importe un handoff de bootstrap (pas une évolution de contrat).")
    parser.add_argument("zip", type=Path)
    parser.add_argument(
        "--activate-bootstrap",
        action="store_true",
        help="réamorce explicitement contracts/current depuis l'OpenAPI du handoff",
    )
    args = parser.parse_args()
    zip_path = args.zip.expanduser().resolve()
    if not zip_path.is_file():
        fail(f"ZIP introuvable: {zip_path}")

    with tempfile.TemporaryDirectory(prefix="ambient-handoff-") as tmp:
        tmp_path = Path(tmp)
        safe_extract_zip(zip_path, tmp_path)
        source = detect_root(tmp_path)
        bundle = json.loads((source / "bundle.json").read_text(encoding="utf-8"))
        spec = json.loads((source / "contracts/openapi.json").read_text(encoding="utf-8"))
        manifest = json.loads((ROOT / "ambient-ui-manifest.template.json").read_text(encoding="utf-8"))
        new_api = str(spec.get("info", {}).get("version", ""))
        if major(new_api) != int(manifest["api"]["major"]):
            fail(f"major API incompatible: UI={manifest['api']['major']} handoff={new_api}")

        stage = ROOT / f".handoff-stage-{os.getpid()}"
        backup = ROOT / ".handoff-previous"
        shutil.rmtree(stage, ignore_errors=True)
        shutil.copytree(source, stage)
        shutil.rmtree(backup, ignore_errors=True)
        if TARGET.exists():
            TARGET.replace(backup)
        stage.replace(TARGET)
        shutil.rmtree(backup, ignore_errors=True)
        print(f"Handoff {bundle.get('bundle_version', '?')} importé comme contexte de bootstrap (API {new_api}).")

        if args.activate_bootstrap:
            current_stage = CURRENT.parent / f".current-bootstrap-stage-{os.getpid()}"
            current_backup = CURRENT.parent / f".current-bootstrap-backup-{os.getpid()}"
            shutil.rmtree(current_stage, ignore_errors=True)
            shutil.rmtree(current_backup, ignore_errors=True)
            current_stage.mkdir(parents=True)
            shutil.copy2(source / "contracts/openapi.json", current_stage / "openapi.json")
            shutil.copy2(source / "contracts/openapi.yaml", current_stage / "openapi.yaml")
            (current_stage / "source.json").write_text(
                json.dumps(
                    {
                        "api_version": new_api,
                        "source_kind": "bootstrap-handoff",
                        "handoff_bundle_version": bundle.get("bundle_version"),
                        "workflow_version": "1",
                        "note": "Explicit bootstrap activation. Future updates must come from published Contract Releases.",
                    },
                    indent=2,
                    ensure_ascii=False,
                ) + "\n",
                encoding="utf-8",
            )
            if CURRENT.exists():
                CURRENT.replace(current_backup)
            current_stage.replace(CURRENT)
            shutil.rmtree(current_backup, ignore_errors=True)
            subprocess.run(["node", str(ROOT / "scripts/generate-contracts.mjs")], check=True, cwd=ROOT)
            print("Bootstrap activé dans contracts/current/.")
        else:
            print("Contrat actif inchangé. Pour une évolution normale, utilisez `npm run update:contract -- <contract-release.zip>`. ")


if __name__ == "__main__":
    main()
