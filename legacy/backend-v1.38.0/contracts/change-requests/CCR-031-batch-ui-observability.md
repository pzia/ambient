# CCR-031 — Batch UI & observability

Status: **resolved**  
API target: **v1.18.0**  
Backend target: **v1.27.0**

## Decision

L'API batch devient la source de vérité de l'UI pour l'état et la planification.

- `BatchTranscription.display_name` fournit un libellé lisible (`Whisper small`, `Whisper large-v3-turbo`, …). Le `config_hash` reste disponible dans les détails techniques.
- `GET /api/v1/batch/status` expose `windows`, `timezone`, `window_open` et `config_source`.
- `config_source` contient le chemin réellement chargé par le processus API, l'instant de chargement, le mtime chargé, le mtime actuel et `stale`.
- L'UI ne réordonne jamais une fenêtre traversant minuit : `19:00-09:00` s'affiche dans cet ordre.
- `DELETE /api/v1/batch-transcriptions/{batch_id}` supprime uniquement un job `pending`; il ne touche ni à la session, ni au transcript live, ni aux autres batchs/PJ.

## UI rule

Aucune valeur de fenêtre batch par défaut ne doit être maintenue côté UI lorsque l'API est joignable.
