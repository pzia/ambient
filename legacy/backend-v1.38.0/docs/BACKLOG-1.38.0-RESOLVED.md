# Backlog Ambient Transcriber 1.38.0 — résolu

Backend **1.38.0** / API **1.29.0** / SQLite **v25**.

- **CCR-063 — Documents automatiques après batch** : après transcript final, création asynchrone de `conversation` et `summary` s'ils n'existent pas déjà. Réconciliation après redémarrage incluse, sans backfill automatique des batchs historiques lors de la migration.
- **CCR-064 — Génération documentaire transactionnelle asynchrone** : le clic HTTP persiste un job et retourne `202`; aucun appel provider n'est requis pour accepter la demande. Retry/backoff, déduplication et reprise après restart.
- **CCR-065 — Cycle de vie des checkpoints batch** : purge des `batch_transcription_chunks` dans la transaction de finalisation. Les snapshots `cluster_state_json` ne restent plus après `completed`.
- **Maintenance historique** : `ambient-transcriber batch-checkpoints-prune --dry-run` puis suppression par petits lots ; le WAL est tronqué entre les lots.

Restent ouverts dans le backlog général : routage STT multi-backends explicite, routage LLM multi-providers/par tâche et modernisation du transport HTTP provider.
