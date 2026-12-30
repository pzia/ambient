# API 1.21.0 — Ambient Transcriber 1.30.0

API MINOR additive. SQLite passe **v20 → v21** pour rendre les jobs batch `run_now` / `cancelling` / `cancelled` auditables.

## CCR-040 — performances API

- Nouvelle commande `ambient-transcriber api-benchmark`.
- Benchmark reproductible des endpoints GET chauds avec warmup, répétitions, taille du payload et latences `min/p50/p95/p99/max`.
- Le benchmark in-process isole le coût backend (SQLite, sérialisation métier, inventaires/status) du coût réseau HTTP.

## CCR-041 — Batch Run now

- `POST /api/v1/batch/run-now` et `ambient-transcriber batch-run-now --session <id>`.
- Le job demandé contourne ponctuellement fenêtre batch, `live_session_open` et `processing_queue_busy` sans modifier la configuration globale ni les autres jobs.
- Le job expose `run_now` et `bypassed_guards` pour l’UI/audit.

## CCR-042 — arrêt / annulation batch

- `POST /api/v1/batch-transcriptions/{batch_id}/cancel` et `ambient-transcriber batch-cancel --job <id>`.
- Un job `pending` passe immédiatement à `cancelled`.
- Un job `running` passe à `cancelling`, puis s’arrête coopérativement entre deux tranches STT et termine `cancelled`.
- Aucun résultat partiel n’est publié comme `completed`.

## CCR-043 — pas de retraitement automatique des sessions déjà batchées

- Nouveau défaut `[batch].auto_reprocess_completed_sessions = false`.
- `auto_enqueue_closed_sessions` ignore une session dès qu’elle possède au moins un batch `completed`, même si le modèle/configuration a changé.
- Le retraitement manuel explicite reste possible et conserve l’historique des versions.

## CCR-044 — merge + batch pending

- Un batch source `pending` ne bloque plus le merge.
- Les batchs pending des deux sessions sources sont annulés avec motif `superseded_by_merge` pendant l’opération.
- Si la session fusionnée possède une couverture audio complète, l’API enfile automatiquement un nouveau batch sur le résultat.
- Un batch `running` ou `cancelling` reste bloquant et le détail du blocker est renvoyé par `session_structure_busy`.

## CCR-045 — Record / transcription live séparés

- `GET|PATCH /api/v1/capture/state` expose `recording_enabled`, `live_transcription_preference` et `live_transcription_active`.
- CLI : `record start|stop`, `live-transcription on|off`, `capture-state`.
- `Record ON + Live OFF` continue la capture audio mais ne crée aucun nouvel appel STT live.
- La préférence live est persistée dans SQLite et reste indépendante des cycles Record OFF/ON et des restarts de service.

## Compatibilité

Les routes sont additives et une UI 1.20 continue de fonctionner. La migration SQLite v21 est automatique au premier démarrage du backend 1.30.0.
