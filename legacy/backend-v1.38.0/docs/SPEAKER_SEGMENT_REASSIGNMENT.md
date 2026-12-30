# Targeted speaker segment reassignment — API 1.11.0

Backend minimal : Ambient Transcriber 1.18.0. SQLite v15.

Cette mutation corrige seulement les segments explicitement sélectionnés. Elle ne remplace pas le split intra-segment.

## Réaffecter

```http
POST /api/v1/sessions/{session_id}/speaker-segment-reassignments
```

```json
{
  "segment_ids": [1234, 1235],
  "target_speaker_cluster": null,
  "target_profile_id": 42
}
```

Sémantique :

- cluster existant fourni : rattachement à ce speaker de session ;
- `target_speaker_cluster=null` : création d'un cluster manuel stable `M1`, `M2`, ... ;
- `target_profile_id` fourni : confirmation humaine de l'identité ;
- profil absent : speaker local non identifié.

Le texte et les timestamps ne changent pas. Les autres segments du cluster source ne changent pas. Aucune fusion automatique de profils globaux n'est déclenchée.

La réponse fournit un `operation_id` et `undo_available`.

## Historique / undo

```http
GET /api/v1/sessions/{session_id}/speaker-segment-reassignments
POST /api/v1/speaker-segment-reassignment-operations/{operation_id}/undo
```

L'undo est idempotent. Il retourne `speaker_reassignment_conflict` si une correction ultérieure rend le retour à l'état antérieur ambigu.

Erreurs métier notables : `invalid_segment_ids`, `mixed_session_segments`, `segment_not_found`, `speaker_cluster_not_found`, `speaker_profile_not_found`, `segment_superseded`, `speaker_reassignment_conflict`.

Après mutation/undo, `transcript.changed` et `speakers.changed` servent d'invalidation SSE.
