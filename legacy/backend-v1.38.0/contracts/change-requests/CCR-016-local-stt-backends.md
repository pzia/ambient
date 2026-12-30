# CCR-016 — Backends STT locaux prioritaires

Status: resolved  
Requested by: backend / local-first  
Created: 2026-08-29  
API target: 1.9.0  
Backend target: 1.16.0  
Breaking requested: no  
Priority: P0

## Need

Ambient doit pouvoir transcrire sans provider externe tout en conservant le pipeline métier existant, la capture PipeWire, le buffering ASR, la déduplication et les voiceprints.

## Implemented capability

Deux backends locaux officiels sont ajoutés derrière une interface STT normalisée :

- `local_whisper`, basé sur `faster-whisper`, modèle par défaut `large-v3-turbo` ;
- `local_moss`, basé sur MOSS-Transcribe-Diarize servi localement via `/v1/audio/transcriptions`.

Le backend historique devient explicitement `provider` et reste le défaut pour préserver les configurations existantes.

## Contract

```http
GET /api/v1/stt/backends
GET /api/v1/stt/status
```

Le catalogue expose le backend sélectionné, le modèle effectif, l'état de configuration/disponibilité et les capacités normalisées (`timestamps`, `word_timestamps`, `diarization`, `language_detection`, `streaming`, `hotwords`).

La sélection du backend reste dans `config.toml`; aucune mutation HTTP n'est ajoutée en v1.9.0.

## Safety / acceptance

- aucune dépendance STT lourde obligatoire dans le cœur ;
- installation `faster-whisper` explicite dans le venv Ambient ;
- téléchargement de modèle Whisper désactivé par défaut ;
- `local_moss` refuse tout endpoint non-loopback ;
- la réponse MOSS `verbose_json` est normalisée vers `segment.speaker` sans modifier le contrat de stockage ;
- aucune migration SQLite ;
- les providers distants existants restent compatibles.
