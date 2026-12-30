# Performance live — stockage, sources, routage et modèles (1.22)

## Ordre d'optimisation recommandé

1. Capturer une seule source micro utile (`capture-sources`, UI).
2. Mettre DB, staging et modèles sur SSD; conserver les WAV historiques sur USB.
3. Activer le routage hybride pour éviter l'accumulation de backlog.
4. Benchmarker `large-v3-turbo` et `small` sur le même corpus réel.

## Stockage hot/cold

```toml
[storage]
hot_root = "~/.local/share/ambient-transcriber/hot"
archive_root = "/media/user/ARCHIVE/AudioWork"
database_path = "~/.local/share/ambient-transcriber/hot/transcriber.sqlite3"
event_log_path = "~/.local/share/ambient-transcriber/hot/pipewire-events.jsonl"
retained_audio_path = "/media/user/ARCHIVE/AudioWork/retained-audio"
retained_audio_staging_path = "~/.local/share/ambient-transcriber/hot/retained-audio-staging"
archive_on_close = true
```

Automatisation (dry-run par défaut):

```bash
scripts/configure_hot_cold_storage.sh --archive-root /media/user/ARCHIVE/AudioWork
scripts/configure_hot_cold_storage.sh --archive-root /media/user/ARCHIVE/AudioWork --apply
```

## Sources

```bash
ambient-transcriber capture-sources
ambient-transcriber capture-source-set 'input:alsa_input....' off
```

L'UI doit utiliser `/api/v1/capture-sources` et le PATCH de préférences. Le retraitement peut fournir `source_keys` pour ne rejouer qu'un micro.

## Routage hybride

```toml
[speech.routing]
mode = "hybrid"
overflow_provider = "main"
overflow_model = ""
offload_after_audio_seconds = 45.0
offload_after_oldest_seconds = 30.0
recover_below_audio_seconds = 10.0
max_overflow_concurrency = 1
```

Activation automatisée (le script détecte le modèle provider depuis `speech.provider_model` ou `[speech.models.*]`; sinon utiliser `--model`):

```bash
scripts/enable_hybrid_stt.sh
ambient-transcriber stt-routing-status
```

## Turbo + small

```bash
scripts/setup_whisper_small.sh --copy-turbo-hot
# ou installation + benchmark isolé en une commande
scripts/setup_whisper_small.sh --copy-turbo-hot --bench conversation-45s.wav
```

Benchmark vitesse local (médiane de 2 runs après warmup):

```bash
ambient-transcriber stt-compare conversation-45s.wav \
  --target whisper-turbo --target whisper-small \
  --warmup --runs 2 --output /tmp/bench-local.json
```

Benchmark qualité avec vérité humaine:

```bash
ambient-transcriber stt-compare conversation-45s.wav \
  --reference conversation-45s.txt \
  --warmup --runs 2 --output /tmp/bench-quality.json
```

Pour choisir le modèle live, viser d'abord `RTF < 1`, puis vérifier le WER sur un corpus français représentatif. Sans référence, `pairwise.word_agreement` décrit seulement le désaccord entre moteurs.
