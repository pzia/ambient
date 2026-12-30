# Frontend handoff — API 1.13.0

Source de vérité : `contracts/openapi.yaml`.

## Session continue

Afficher l'action uniquement pour une session `live_capture` fermée dont `audio.audio_retained=true`. Appeler `POST /api/v1/sessions/{id}/continue`. En cas de `active_session_conflict`, demander une confirmation avant `replace_active=true`. Après succès, rester sur le même `session_id`.

## Reprocess cancel

Afficher **Arrêter** pour `pending` et `running`. Après ACK 202, traiter `cancelling` comme transitoire. `cancelled` est terminal. Ne jamais substituer un arrêt du daemon. Recharger le job après ACK afin d'afficher les effets conservés dans `result`.

## Enum

Régénérer les clients stricts : `AudioReprocessJob.state` contient désormais `cancelling` et `cancelled`.
