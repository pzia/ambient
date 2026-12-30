# Batch control — API 1.21.0

## Run now

```bash
ambient-transcriber batch-run-now --session 42
```

ou :

```http
POST /api/v1/batch/run-now
{"session_id":42,"force_new_version":false}
```

Le bypass est ponctuel au job : fenêtre, live ouvert et queue prioritaire occupée sont ignorés, sans mutation du scheduler global.

## Annuler / arrêter

```bash
ambient-transcriber batch-cancel --job <batch_id>
```

- `pending` → `cancelled` immédiatement ;
- `running` → `cancelling` puis `cancelled` entre deux tranches STT.

## Auto-enqueue

```toml
[batch]
auto_enqueue_closed_sessions = true
auto_reprocess_completed_sessions = false
```

Une session possédant déjà un batch `completed` n’est plus retraitée automatiquement. Une action manuelle explicite reste possible.
