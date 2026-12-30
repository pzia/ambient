# Sélection STT — API 1.19.0

## CLI

Lister les profils :

```bash
ambient-transcriber stt-list | jq
```

Changer le live :

```bash
ambient-transcriber stt-set --scope live whisper-turbo
```

Changer uniquement le batch :

```bash
ambient-transcriber stt-set --scope batch whisper-small
```

Puis appliquer aux processus longs :

```bash
ambient-transcriber restart
```

`stt-status` expose désormais aussi la sélection live/batch et peut signaler `restart_required=true` si le fichier et le runtime daemon divergent.

## API pour l'UI

Le frontend doit commencer par :

```http
GET /api/v1/stt/models
```

et ne proposer que les entrées `selectable=true`. Le frontend envoie ensuite uniquement l'ID logique :

```http
PATCH /api/v1/stt
Content-Type: application/json

{"scope":"live","model_id":"whisper-turbo"}
```

Ne jamais construire ni envoyer un chemin de modèle local depuis l'UI.

La réponse `restart_required` doit être rendue visible. Après restart, rafraîchir `GET /api/v1/stt` et `/api/v1/stt/status`.
