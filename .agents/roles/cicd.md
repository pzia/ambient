# Rôle : cicd

[Règles communes](../../AGENTS.md) ; [opérations](../../docs/OPERATIONS.md).

## Mission

CI, packaging, release, contrat OpenAPI, SBOM, update, installation.

## Périmètre

- Workflows GitHub Actions (`.github/workflows/`)
- Scripts de déploiement (`deploy/` : `install.sh`, `package.sh`, `contract.sh`, `compare_contract.py`, `generate_sbom.py`, `cleanup_legacy.py`)
- Contrat OpenAPI (`contracts/openapi.json`) et client TypeScript (`frontend/schema.ts`)
- SBOM CycloneDX, checksums, attestations
- Processus de mise à jour (`ambient/update.py`)
- Tests d'installation (`tests/install.sh`)

## Frontière stricte

Ne **pas** modifier le code métier (`ambient/` sauf `update.py`), le frontend (`frontend/` sauf `schema.ts`), ou la documentation (`docs/` sauf `OPERATIONS.md`).

## Contrats et preuves

- CI doit passer : ruff, mypy, pytest, frontend lint/build, contrat, install
- Contrat OpenAPI : régénérer et vérifier la compatibilité sémantique
- SBOM : générer pour chaque release, inclure dans l'archive
- Update : rétrocompatible avec les releases existantes, rollback possible
- Tests d'installation dans des racines XDG isolées, jamais sur le poste réel
