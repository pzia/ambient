# CCR-019 — Désidentifier atomiquement un profil de toute une session

Status: resolved  
Delivered: Ambient Transcriber 1.20.0 / API 1.12.0  
Priority: P1  
Breaking: no

## Capability

`DELETE /api/v1/sessions/{session_id}/speaker-profile-assignments/{profile_id}` retire dans une transaction unique toutes les affectations actives du profil dans la session. Le profil global et les autres sessions restent inchangés.

La mutation conserve une contrainte négative `(session, cluster, profile)` pour chaque cluster concerné, désactive pour le matching positif les embeddings issus des segments désidentifiés, est idempotente et émet les invalidations transcript/speakers.

## Response

```json
{
  "session_id": 42,
  "speaker_profile_id": 7,
  "speaker_clusters": ["S1", "S4", "M2"],
  "updated_segments": 63,
  "deactivated_embeddings": 11,
  "already_absent": false
}
```

## Errors

- `400 invalid_session_id`
- `400 invalid_profile_id`
- `404 session_not_found`
- `404 speaker_profile_not_found`
- `409 session_speaker_assignment_conflict`
