# Release verification — Ambient Transcriber 1.38.0

- Backend : **1.38.0**
- API : **1.29.0**
- SQLite : **v25**

## Vérifications fonctionnelles

- migration/création de `document_generation_jobs` ;
- `POST /sessions/{id}/documents` retourne `202` sans appel LLM immédiat ;
- déduplication d'une demande documentaire active équivalente ;
- retry/backoff et reprise des jobs `running` après redémarrage ;
- génération automatique `conversation` + `summary` après batch final ;
- pas de backfill automatique des batchs historiques lors de la migration v24 → v25 ;
- fallback batch brut si cleanup désactivé/échec terminal ;
- suppression transactionnelle des checkpoints à la finalisation batch ;
- commande `batch-checkpoints-prune` bornée pour les anciennes bases ;
- contrat OpenAPI JSON/YAML synchronisé en 1.29.0.

## Tests

La suite complète contient **315 tests**. Elle est validée en trois groupes dans l'environnement de release pour éviter le timeout d'exécution global : **130 + 116 + 69 = 315 tests OK**.

- OpenAPI JSON == YAML : **OK**.
- OpenAPI : **94 paths / 128 schemas**.

## Migration

La migration SQLite **v24 → v25 est automatique** et ne lance volontairement pas de suppression massive des anciens checkpoints. Cela évite un WAL temporaire de plusieurs Go sur une machine presque pleine. Pour une ancienne base affectée :

```bash
ambient-transcriber batch-checkpoints-prune --dry-run
ambient-transcriber batch-checkpoints-prune --all --limit 10
```

Cette commande libère des pages SQLite réutilisables. Un `VACUUM`/`VACUUM INTO` reste nécessaire si l'on veut réduire physiquement la taille du fichier historique.
