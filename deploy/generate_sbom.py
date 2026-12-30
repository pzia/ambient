#!/usr/bin/env python3
"""Génère un SBOM CycloneDX pour l'archive de release Ambient.

Couvre les dépendances Python (uv.lock), Node (package-lock.json)
et les utilitaires natifs (Tiny.lock).

Usage: generate_sbom.py <racine_du_depot> <sortie.json>
"""

import json
import sys
import tomllib
from pathlib import Path

SBOM_VERSION = "1.5"
COMPONENT_TYPE = {
    "python": "library",
    "npm": "library",
    "native": "library",
}


def load_uv_lock(path: Path) -> list[dict]:
    """Parse uv.lock et extrait les dépendances Python."""
    if not path.exists():
        return []
    with path.open("rb") as f:
        data = tomllib.load(f)
    components = []
    for package in data.get("package", []):
        name = package.get("name", "")
        version = package.get("version", "")
        if not name or not version:
            continue
        components.append(
            {
                "type": "library",
                "name": name,
                "version": version,
                "scope": "required",
                "hashes": [],
            }
        )
    return components


def load_npm_lock(path: Path) -> list[dict]:
    """Parse package-lock.json et extrait les dépendances Node."""
    if not path.exists():
        return []
    with path.open() as f:
        data = json.load(f)
    components = []
    packages = data.get("packages", {})
    for pkg_path, pkg_info in packages.items():
        if not pkg_path or pkg_path == "":
            continue  # Skip root
        name = pkg_info.get("name", "")
        version = pkg_info.get("version", "")
        if not name:
            # Extraire le nom depuis le path
            name = pkg_path.split("node_modules/")[-1]
        if not version:
            continue
        components.append(
            {
                "type": "library",
                "name": name,
                "version": version,
                "scope": "required",
                "hashes": [],
            }
        )
    return components


def load_tiny_lock(path: Path) -> list[dict]:
    """Parse Tiny.lock et extrait les utilitaires natifs."""
    if not path.exists():
        return []
    components = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            # Format attendu: nom version url sha256
            parts = line.split()
            if len(parts) >= 2:
                name, version = parts[0], parts[1]
                components.append(
                    {
                        "type": "library",
                        "name": name,
                        "version": version,
                        "scope": "required",
                        "hashes": [],
                    }
                )
    return components


def generate_sbom(root: Path) -> dict:
    """Génère le SBOM CycloneDX complet."""
    components = []

    # Dépendances Python
    py_components = load_uv_lock(root / "uv.lock")
    for c in py_components:
        c["pedigree"] = {"source": "uv.lock"}
    components.extend(py_components)

    # Dépendances Node
    node_components = load_npm_lock(root / "frontend/package-lock.json")
    for c in node_components:
        c["pedigree"] = {"source": "frontend/package-lock.json"}
    components.extend(node_components)

    # Utilitaires natifs
    native_components = load_tiny_lock(root / "deploy/Tiny.lock")
    for c in native_components:
        c["pedigree"] = {"source": "deploy/Tiny.lock"}
    components.extend(native_components)

    contract = root / "contracts/openapi.json"
    app_version = (
        json.loads(contract.read_text())["info"]["version"]
        if contract.is_file()
        else "unknown"
    )
    return {
        "bomFormat": "CycloneDX",
        "specVersion": SBOM_VERSION,
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "ambient",
                "version": app_version,
            },
            "timestamp": "2026-12-30T00:00:00Z",
        },
        "components": components,
    }


def main():
    if len(sys.argv) != 3:
        print(
            "Usage: generate_sbom.py <racine_du_depot> <sortie.json>", file=sys.stderr
        )
        sys.exit(2)

    root = Path(sys.argv[1])
    output = Path(sys.argv[2])

    sbom = generate_sbom(root)
    output.write_text(json.dumps(sbom, indent=2))
    print(f"SBOM généré : {len(sbom['components'])} composants → {output}")


if __name__ == "__main__":
    main()
