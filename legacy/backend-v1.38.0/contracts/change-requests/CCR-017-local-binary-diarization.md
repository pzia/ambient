# CCR-017 — Diarisation locale binaire et runtime MOSS C++

Status: resolved  
Requested by: backend / local-first runtime  
Created: 2026-08-29  
API target: v1.10.0  
Backend target: v1.17.0  
Breaking requested: no  
Priority: P0

## Need

Fournir une diarisation multi-locuteurs locale sans imposer Python/PyTorch, et réduire le coût d'exploitation de MOSS à un binaire autonome lorsque possible.

## Resolved capability

- backend de diarisation externe `sherpa_onnx`, exécuté par subprocess via `sherpa-onnx-offline-speaker-diarization` ;
- segmentation pyannote ONNX + embedding speaker ONNX configurables ;
- fusion temporelle avec les segments STT ; lorsqu'un backend STT fournit des timestamps mot, les segments sont découpés aux frontières de mots lors d'un changement de speaker ;
- les labels speaker natifs d'un backend STT (notamment MOSS) ont toujours priorité sur la diarisation externe ;
- `local_moss` supporte `moss-transcribe.cpp` + GGUF comme runtime binaire recommandé ;
- compatibilité maintenue avec le serveur OpenAI-compatible MOSS introduit en 1.16.

## Configuration

```toml
[speaker.diarization]
backend = "sherpa_onnx"
required = false

[speaker.diarization.sherpa_onnx]
binary = "sherpa-onnx-offline-speaker-diarization"
segmentation_model = "/path/to/segmentation/model.onnx"
embedding_model = "/path/to/3dspeaker.onnx"
num_clusters = 0
cluster_threshold = 0.90

[speech]
backend = "local_moss"

[speech.local_moss]
runtime = "moss-transcribe.cpp"
binary = "moss-transcribe"
model_path = "/path/to/moss.gguf"
threads = 8
device = "auto"
```

## API contract

```http
GET /api/v1/diarization/backends
GET /api/v1/diarization/status
```

`GET /api/v1/health` expose également `diarization_backend` et `diarization_backend_status`.

`GET /api/v1/stt/backends` conserve `local_moss` comme identifiant stable mais expose son runtime effectif (`moss-transcribe.cpp` ou serveur local compatible 1.16).

## Safety / acceptance

- aucun audio n'est envoyé hors machine par le backend de diarisation ;
- l'échec de diarisation est best-effort par défaut et ne détruit pas le résultat STT ; `required=true` permet de rendre cette étape bloquante ;
- la diarisation native du STT n'est jamais écrasée silencieusement ;
- aucune dépendance Python lourde n'est ajoutée aux dépendances obligatoires du daemon ;
- aucun changement de schéma SQLite requis.
