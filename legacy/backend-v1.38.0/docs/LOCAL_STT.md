# STT local — Ambient Transcriber 1.17

Ambient 1.17 conserve l'abstraction STT de 1.16 et privilégie désormais les runtimes locaux simples : `faster-whisper` pour Whisper et `moss-transcribe.cpp` pour MOSS-Transcribe-Diarize.

## Architecture

```text
PipeWire -> VAD -> ASRBuffer -> STTBackend
                              |- provider
                              |- local_whisper ---------+
                              `- local_moss             |
                                   |- moss-transcribe.cpp| (recommandé)
                                   `- server loopback    | (compat 1.16)
                                                        v
                                           diarization externe
                                           sherpa-onnx (optionnelle)
                                                        |
                                  dedup -> speakers -> SQLite
```

Le cœur n'impose aucune dépendance ML lourde. `provider` reste le backend par défaut pour les configurations existantes. SQLite reste en schéma v14.

## Découvrir l'état

```bash
ambient-transcriber stt-backends
ambient-transcriber stt-status
ambient-transcriber diarization-backends
ambient-transcriber diarization-status
```

API équivalente :

```http
GET /api/v1/stt/backends
GET /api/v1/stt/status
GET /api/v1/diarization/backends
GET /api/v1/diarization/status
```

## local_whisper — faster-whisper / large-v3-turbo

Installation explicite du runtime dans le venv Ambient :

```bash
ambient-transcriber stt-whisper-install
```

Configuration CPU typique :

```toml
[speech]
backend = "local_whisper"
model = ""
language = "fr"

[speech.local_whisper]
model = "large-v3-turbo"
device = "cpu"
compute_type = "int8"
allow_download = false
beam_size = 5
word_timestamps = true
```

Ambient ne télécharge pas le modèle par défaut. Le VAD `faster-whisper` est désactivé : Ambient conserve son propre VAD/ASRBuffer.

Whisper ne fournit pas de diarisation native. En 1.17, il peut être combiné à `speaker.diarization.backend="sherpa_onnx"`. Les timestamps mot permettent alors de scinder un segment Whisper au changement de speaker sans inventer une frontière au milieu d'un mot.

## local_moss — moss-transcribe.cpp recommandé

Le runtime recommandé en 1.17 est le port C++17/ggml de MOSS-Transcribe-Diarize. À l'inférence, Ambient n'a besoin que du binaire `moss-transcribe` et d'un GGUF local.

Build upstream :

```bash
git clone --recursive https://github.com/localai-org/moss-transcribe.cpp
cd moss-transcribe.cpp
cmake -B build
cmake --build build -j
```

Le projet upstream documente également des builds ggml CUDA/Metal/Vulkan/HIP. Le GPU est auto-sélectionné lorsqu'il est présent dans le build ; `MTD_DEVICE=cpu` force le CPU.

Un GGUF peut être produit depuis le checkpoint officiel ou téléchargé depuis les GGUF publiés par l'écosystème upstream. Pour la production locale, préférer F16/Q8/Q6/Q5 selon RAM et précision recherchée.

Configuration Ambient :

```toml
[speech]
backend = "local_moss"
model = ""
language = "fr"

[speech.local_moss]
runtime = "moss-transcribe.cpp"
binary = "/opt/ambient/bin/moss-transcribe"
model_path = "/opt/ambient/models/moss/moss-transcribe-q5_k.gguf"
threads = 8
device = "auto"
max_new_tokens = 8192
max_concurrency = 1
```

Ambient lance :

```text
moss-transcribe transcribe MODEL.gguf AUDIO.wav --format json --max-new N
```

et normalise le JSON `{start,end,speaker,text}` vers le contrat de segments Ambient. Les labels `[S01]`, `[S02]`, ... sont conservés comme provenance/prior natif. Depuis la 1.25, une diarisation externe peut encore raffiner les frontières et la reconnaissance acoustique segmentaire décide ensuite du `speaker_cluster` final.

Provenance typique :

```text
local_moss:moss-transcribe.cpp:moss-transcribe-q5_k.gguf
```

## Compatibilité MOSS 1.16 — serveur loopback

Une configuration 1.16 continue de fonctionner : si `runtime="auto"` et qu'aucun `model_path` n'est fourni, `local_moss` utilise le serveur OpenAI-compatible loopback historique.

```toml
[speech.local_moss]
runtime = "auto"
model_path = ""
base_url = "http://127.0.0.1:8000"
model = "OpenMOSS-Team/MOSS-Transcribe-Diarize"
health_path = "/health"
```

Les URLs non-loopback restent interdites pour un backend déclaré `local_moss`.

## Diarisation externe

Voir `docs/LOCAL_DIARIZATION.md`. Le backend sherpa-onnx est indépendant du STT : il peut enrichir Whisper, un provider sans speakers **ou un STT speaker-aware**. Dans ce dernier cas, il n’écrase pas le label natif mais peut scinder le segment aux frontières détectées.

## Résilience

- `record-only` reste commun à tous les backends ;
- la queue SQLite protège la capture d'une panne STT ;
- `provider_block`/quota concerne uniquement le backend `provider` ;
- un binaire/modèle local absent ne consomme pas silencieusement les jobs ;
- la diarisation est best-effort par défaut : son échec conserve le transcript STT ; `speaker.diarization.required=true` rend l'étape bloquante.

## Références upstream

- faster-whisper : https://github.com/SYSTRAN/faster-whisper
- MOSS-Transcribe-Diarize : https://huggingface.co/OpenMOSS-Team/MOSS-Transcribe-Diarize
- moss-transcribe.cpp : https://github.com/localai-org/moss-transcribe.cpp
- sherpa-onnx diarization : https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html


### Réactivité sous charge (1.19)

`local_moss` sérialise par défaut ses inférences C++ (`max_concurrency=1`), même si
`daemon.processing_workers` est supérieur à 1. Deux décodages ggml CPU simultanés
peuvent se disputer la bande passante mémoire et dégrader fortement la latence de
l'API/UI. Le probe `ready` exécute aussi réellement `moss-transcribe  # probe racine sans argument` afin de
détecter les dépendances dynamiques manquantes avant de réclamer un job.

## Sélection de profil sans édition TOML (1.28 / API 1.19)

Les profils déclarés dans `[speech.models.*]` et les cibles STT configurées sont maintenant sélectionnables via CLI/API :

```bash
ambient-transcriber stt-list
ambient-transcriber stt-set --scope live whisper-turbo
ambient-transcriber stt-set --scope batch whisper-small
ambient-transcriber restart
```

Le changement est persistant et limité au scope demandé. L'API UI équivalente est `GET /api/v1/stt/models` puis `PATCH /api/v1/stt`. Voir `docs/STT_SELECTION-v1.19.0.md`.
