---
name: ambient-release
description: Packaging, release, SBOM, checksums, attestations, processus de mise à jour et rollback.
---

# Release Ambient

Utiliser ce skill lorsqu'une tâche concerne le packaging, la release, le SBOM, les checksums, l'update ou le rollback.

## Packaging

`deploy/package.sh` produit `ambient-linux-x86_64.tar.gz` contenant :
- Code Python (`ambient/`)
- Frontend compilé (`frontend/dist/`)
- Contrat OpenAPI (`contracts/`)
- SBOM CycloneDX (`sbom.cdx.json`)
- Scripts de déploiement (`deploy/`)
- Manifestes (`pyproject.toml`, `uv.lock`, `package-lock.json`)

## SBOM

`deploy/generate_sbom.py` génère un SBOM CycloneDX depuis :
- `uv.lock` (dépendances Python)
- `frontend/package-lock.json` (dépendances Node)
- `deploy/Tiny.lock` (utilitaires natifs)

## Update

`ambient update` suit le processus dans `ambient/update.py` :
1. Télécharge la dernière release depuis GitHub
2. Vérifie checksum et attestation
3. Extrait dans un staging directory
4. Migre transactionnellement la version de schéma (`store.migrate_to_current`, ex. v1 → v2 #186) puis les ajouts additifs de tables/index (#142), avec snapshot avant écriture et DDL `workers` centralisé dans `store.py`. Si le code installé est plus ancien que le schéma source (saut de version), la migration est déléguée au code du stage via sa commande interne `migrate` (#243) — sinon l'updater installé ne pourrait jamais installer une release à schéma plus récent
5. Bascule le symlink `current` atomiquement
6. Redémarre les services
7. Rollback du code en cas d'échec ; les ajouts de schéma rétrocompatibles sont conservés

## Contraintes

- Ne jamais exécuter de mise à jour sur le poste réel sans validation du mainteneur
- Tests d'update/rollback dans des racines XDG isolées uniquement
- SBOM et checksums doivent être vérifiables
- Attestation de provenance GitHub pour les releases
