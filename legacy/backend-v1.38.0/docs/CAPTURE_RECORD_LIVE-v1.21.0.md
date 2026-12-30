# Record et transcription live — API 1.21.0

Deux états sont désormais indépendants :

- `recording_enabled` : capture/enregistrement audio ;
- `live_transcription_preference` : préférence persistante du STT live ;
- `live_transcription_active = recording_enabled && live_transcription_preference`.

CLI :

```bash
ambient-transcriber capture-state
ambient-transcriber record start
ambient-transcriber record stop
ambient-transcriber live-transcription on
ambient-transcriber live-transcription off
```

API :

```http
GET /api/v1/capture/state
PATCH /api/v1/capture/state
```

Exemple :

```json
{"recording_enabled":true,"live_transcription_preference":false}
```

Record ON + Live OFF conserve l’audio pour un éventuel traitement batch mais n’envoie pas les nouveaux segments au STT live. Réactiver Live en cours de session agit uniquement sur les nouveaux segments : aucun rétro-traitement silencieux de l’audio antérieur.
