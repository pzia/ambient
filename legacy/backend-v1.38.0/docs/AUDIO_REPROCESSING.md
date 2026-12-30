# Retained-audio reprocessing — API 1.11.0

Backend minimal : Ambient Transcriber 1.18.0. SQLite v15.

Le backend retraite directement les WAV retenus. Il ne rejoue pas l'audio dans la capture et ne demande pas au frontend de réimporter le média.

## 1. Prévisualiser l'impact

```http
POST /api/v1/sessions/{session_id}/audio/reprocess
Content-Type: application/json
```

```json
{
  "archive_ids": [12],
  "range_start_ms": 15000,
  "range_end_ms": 45000,
  "processing": "full",
  "strategy": "replace",
  "dry_run": true
}
```

Toujours faire un `dry_run` avant `replace` ou `revision`. Le plan expose notamment les archives, la plage effective, `affected_segment_ids`, `affected_segment_count` et `destructive`.

## 2. Déclencher

Renvoyer la même requête avec `dry_run:false` et, idéalement, un `idempotency_key` stable pour l'action UI.

Modes :

- `stt` : retranscription sans identité speaker native conservée ;
- `diarization` : met à jour les speakers des segments existants ;
- `full` : STT + diarisation disponible + pipeline voiceprints/identité speaker lorsque cette couche est activée.

Stratégies :

- `append` : ajoute les nouveaux segments ; les doublons détectés sont explicitement marqués et masqués du transcript normal ;
- `replace` : supersede les segments visibles dans la plage puis ajoute le nouveau transcript ;
- `revision` : même remplacement contrôlé avec révision incrémentée pour les nouveaux segments.

## 3. Suivre le job

```http
GET /api/v1/audio-reprocess-jobs/{job_id}
GET /api/v1/sessions/{session_id}/audio/reprocess-jobs
```

États : `pending | running | completed | failed`. Utiliser `progress`, `result`, `last_error` et `completed_at`.

Les nouveaux segments exposent `reprocess_job_id` et `source_audio_archive_id`, ce qui relie le transcript au job et au média retenu. Les archives utilisées par un job `pending/running` sont protégées de la rétention automatique.

Après succès, `transcript.changed` et `speakers.changed` invalident les caches UI ; recharger les ressources REST.
