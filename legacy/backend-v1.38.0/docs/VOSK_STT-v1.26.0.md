# Vosk STT — API 1.26 / backend 1.35

## Installation

```bash
python -m pip install 'ambient-transcriber[stt-vosk]'
```

Le modèle est chargé localement ; aucun téléchargement implicite n'est effectué par Ambient.

## Configuration correspondant au pipeline de tuning fourni

Le pipeline `sttloop` publie le modèle raffiné courant dans :

```text
/media/hbernard/KDATAS/Work/sttloop-models/refined/latest
```

Configuration Ambient recommandée :

```toml
[speech.local_vosk]
model_path = "/media/hbernard/KDATAS/Work/sttloop-models/refined/latest"
word_timestamps = true
max_alternatives = 0
sample_rate = 16000

[speech.models.vosk-refined]
backend = "local_vosk"
model = "/media/hbernard/KDATAS/Work/sttloop-models/refined/latest"
language = "fr"

# Facultatif : conserver aussi le modèle de base comme cible de benchmark.
[speech.models.vosk-base]
backend = "local_vosk"
model = "/media/hbernard/KDATAS/Work/sttloop-models/vosk-model-small-fr-0.22"
language = "fr"

[batch.stt.local_vosk]
model_path = "/media/hbernard/KDATAS/Work/sttloop-models/refined/latest"
word_timestamps = true
max_alternatives = 0
sample_rate = 16000
```

Ne changer `[batch.stt].backend` que si Vosk doit devenir le moteur batch actif :

```toml
[batch.stt]
backend = "local_vosk"
language = "fr"
response_format = "json"
```

Sinon, les profils Vosk restent disponibles pour comparaison sans remplacer Whisper batch.

## Comparaison

```bash
ambient-transcriber stt-compare ./sample.wav \
  --target vosk-base \
  --target vosk-refined \
  --target whisper-small \
  --target whisper-turbo \
  --runs 3 --warmup
```

Avec une référence humaine, le comparateur publie aussi WER/CER :

```bash
ambient-transcriber stt-compare ./sample.wav \
  --target vosk-refined \
  --target whisper-small \
  --reference ./reference.txt \
  --runs 3 --warmup
```

Le benchmark de référence utilise le même registre de modèles et peut donc inclure Vosk sans protocole spécifique.

## Audio

Vosk reçoit du PCM16 mono 16 kHz. Les WAV Ambient déjà compatibles sont lus directement. Les autres entrées sont normalisées temporairement via `ffmpeg` avant inférence.
