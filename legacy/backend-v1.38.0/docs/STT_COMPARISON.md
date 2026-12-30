# Comparaison multi-modèles STT — v1.20

Ambient peut exécuter tous les modèles STT configurés sur exactement le même audio sans modifier le transcript courant.

## Cibles

Les cibles sont découvertes depuis les backends configurés et depuis le registre optionnel `[speech.models.*]`.

```toml
[speech]
backend = "local_whisper"
provider = "main"
provider_model = "openai/whisper-large-v3"

[speech.local_whisper]
model = "/media/.../models/whisper/large-v3-turbo"

[speech.local_moss]
model_path = "/opt/ambient/models/moss/moss-transcribe-q5_k.gguf"

[speech.models.albert]
backend = "provider"
provider = "main"
model = "openai/whisper-large-v3"
response_format = "json"

[speech.models.whisper-local]
backend = "local_whisper"
model = "/media/.../models/whisper/large-v3-turbo"

[speech.models.moss]
backend = "local_moss"
model = "/opt/ambient/models/moss/moss-transcribe-q5_k.gguf"
```

Un profil nommé remplace l'ID auto-détecté lorsqu'il décrit exactement la même cible.

## CLI

```bash
ambient-transcriber stt-comparison-targets
ambient-transcriber stt-compare ./audio.wav --output /tmp/compare.json
ambient-transcriber stt-compare ./audio.wav --reference ./reference.txt
```

Sans référence humaine, `word_agreement` et `word_edit_distance` mesurent seulement le désaccord entre modèles. Ils ne permettent pas d'affirmer lequel est correct.

Avec une référence humaine, chaque résultat contient `wer` et `cer`.

## API / audio retenu

```http
POST /api/v1/sessions/42/stt-comparisons
Content-Type: application/json

{
  "audio_archive_id": 17,
  "range_start_ms": 60000,
  "range_end_ms": 120000,
  "target_ids": null,
  "reference_text": null
}
```

Le POST retourne 202. Le daemon exécute les modèles séquentiellement afin d'éviter de comparer des résultats sous des conditions de concurrence CPU différentes.

```http
GET /api/v1/stt-comparison-jobs/{job_id}
```

Le résultat conserve transcript, latence, RTF, nombre de mots, labels speakers natifs éventuels, erreurs par cible et comparaison pairwise. Aucune ligne de `segments` n'est créée/modifiée.
