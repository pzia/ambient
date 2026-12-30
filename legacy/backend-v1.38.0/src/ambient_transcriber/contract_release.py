from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from . import __version__
from .api_version import API_VERSION


def _project_root() -> Path:
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "VERSION").is_file() and (parent / "contracts" / "openapi.yaml").is_file():
            return parent
    raise RuntimeError("Racine projet/contrat introuvable")


def build_contract_release(output: Path | None = None) -> dict[str, Any]:
    root = _project_root()
    contracts = root / "contracts"
    release_notes = contracts / "releases" / API_VERSION / "release-notes.md"
    if not release_notes.is_file():
        raise RuntimeError(f"Release notes contrat absentes: {release_notes}")

    output = (output or (Path.cwd() / f"ambient-transcriber-api-contract-v{API_VERSION}.zip")).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    manifest = {
        "schema_version": 1,
        "name": "ambient-transcriber-api-contract",
        "api_version": API_VERSION,
        "backend_version": __version__,
        "minimum_backend_version": __version__,
        "source_of_truth": "openapi.yaml",
        "workflow": "OpenAPI + CCR + Contract Release",
    }

    with tempfile.TemporaryDirectory(prefix="ambient-contract-") as td:
        stage = Path(td) / f"ambient-transcriber-api-contract-v{API_VERSION}"
        stage.mkdir()
        shutil.copy2(contracts / "openapi.yaml", stage / "openapi.yaml")
        shutil.copy2(contracts / "openapi.json", stage / "openapi.json")
        shutil.copy2(contracts / "CHANGELOG.md", stage / "CHANGELOG.md")
        shutil.copy2(release_notes, stage / "release-notes.md")
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for dirname in ["examples", "typescript", "workflow", "change-requests"]:
            source = contracts / dirname
            if source.is_dir():
                shutil.copytree(source, stage / dirname)
        hosting = contracts / "HOSTING.md"
        if hosting.is_file():
            shutil.copy2(hosting, stage / "HOSTING.md")

        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(stage.parent))

    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    sha_path = output.with_suffix(output.suffix + ".sha256")
    sha_path.write_text(f"{digest}  {output.name}\n", encoding="utf-8")
    return {
        "ok": True,
        "api_version": API_VERSION,
        "backend_version": __version__,
        "zip": str(output),
        "sha256": digest,
        "sha256_file": str(sha_path),
    }
