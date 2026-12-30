# Annulation des retraitements audio — API 1.13.0

`POST /api/v1/audio-reprocess-jobs/{job_id}/cancel` demande un arrêt coopératif.

États :

```text
pending -> cancelled
running -> cancelling -> cancelled
```

`completed`, `failed` et `cancelled` sont terminaux. Une répétition sur `cancelled` est idempotente.

Le worker ne tue jamais le daemon ni un moteur partagé. Lorsqu'une inférence STT/diarisation est déjà en cours, elle est autorisée à terminer; le job vérifie ensuite le drapeau d'annulation avant toute nouvelle unité de travail et avant la transaction de publication du transcript.

Pour `replace`/`revision`, la mise en superseded et la création des remplacements sont dans la même transaction SQLite. Une annulation avant cette transaction ne publie rien. Si l'annulation arrive après une transaction déjà durable, les identifiants réellement conservés sont renvoyés dans `result` avec `job_cancelled_by_user`.

Champs observables : `cancel_requested_at`, `cancelled_at`, `result.created_segment_ids`, `duplicate_segment_ids`, `superseded_segment_ids`, `updated_segment_ids`, `warnings`.
