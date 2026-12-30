# Frontend handoff — API 1.26.0 / backend 1.35.0

SQLite : **v23 inchangé**.

## CCR-056 — restart sans changement de Record / Live

Aucun changement de schéma JSON : `GET /api/v1/capture/state` continue d'exposer :

```json
{
  "recording_enabled": false,
  "live_transcription_preference": true,
  "live_transcription_active": false
}
```

La différence est sémantique : après restart/crash/reboot, ces intentions sont restaurées. L'UI ne doit plus supposer que Record repasse ON après redémarrage.

## CCR-057 — Vosk

`local_vosk` est une nouvelle valeur additive de `SttBackendId`. L'UI doit le traiter comme un backend local sélectionnable lorsque `configured/selectable` le permettent.

Nom recommandé : **Vosk**. Capacités initiales : timestamps + timestamps mots, sans diarisation, sans détection de langue et sans streaming Ambient.

Les profils déclarés dans `[speech.models.*]`, par exemple `vosk-refined`, apparaissent dans `GET /api/v1/stt/models` et peuvent être utilisés par les parcours de comparaison existants. Aucun écran spécifique Vosk n'est requis.
