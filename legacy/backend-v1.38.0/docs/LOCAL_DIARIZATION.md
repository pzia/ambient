# Diarisation locale — sherpa-onnx — Ambient Transcriber 1.25

Ambient 1.17 ajoute un backend de diarisation externe local et indépendant du moteur STT. L'objectif est de pouvoir obtenir des intervalles speakers sans PyTorch/Python au runtime et de combiner cette information avec Whisper ou tout STT fournissant des timestamps.

## Backend officiel

```text
speaker.diarization.backend = "sherpa_onnx"
```

Runtime :

```text
sherpa-onnx-offline-speaker-diarization
+ modèle de segmentation ONNX
+ modèle d'embedding speaker ONNX
```

Le CLI sherpa-onnx officiel accepte soit un nombre de speakers connu (`--clustering.num-clusters=N`), soit un seuil de clustering lorsqu'il est inconnu (`--clustering.cluster-threshold=...`).

## Modèles de référence

Les exemples officiels sherpa-onnx utilisent :

- segmentation : `sherpa-onnx-pyannote-segmentation-3-0/model.onnx` ;
- embedding : `3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx`.

Ils sont distribués via les releases speaker de sherpa-onnx. Ambient ne les télécharge pas implicitement.

## Configuration

```toml
[speaker.diarization]
backend = "sherpa_onnx"
required = false

[speaker.diarization.sherpa_onnx]
binary = "/opt/ambient/bin/sherpa-onnx-offline-speaker-diarization"
segmentation_model = "/opt/ambient/models/diarization/segmentation/model.onnx"
embedding_model = "/opt/ambient/models/diarization/3dspeaker.onnx"
num_clusters = 0
cluster_threshold = 0.90
timeout_seconds = 300
```

`num_clusters=0` signifie que le nombre de speakers n'est pas imposé ; Ambient passe alors `cluster_threshold`. Un seuil plus grand produit généralement moins de clusters, conformément au CLI upstream.

## Vérification

```bash
ambient-transcriber diarization-backends
ambient-transcriber diarization-status
ambient-transcriber diarize ./audio.wav
```

L'API expose la même observabilité :

```http
GET /api/v1/diarization/backends
GET /api/v1/diarization/status
```

## Fusion avec le STT

Le CLI sherpa produit des intervalles similaires à :

```text
0.000 -- 4.120 speaker_00
4.120 -- 8.930 speaker_01
```

Ambient les normalise en `S01`, `S02`, ... pour le chunk courant.

### Avec timestamps mot

Lorsque le STT expose `segments[].words[].start/end` (cas de `local_whisper`), chaque mot reçoit le speaker qui recouvre le mieux son intervalle. Les mots contigus de même speaker sont regroupés et le segment STT est découpé aux frontières de mots.

### Sans timestamps mot

Ambient choisit le speaker dominant par recouvrement temporel pour chaque segment STT. La précision des changements intra-segment est donc moins bonne.

### Speakers natifs depuis la 1.25

Si le STT renvoie déjà `segment.speaker` (MOSS), Ambient peut tout de même exécuter sherpa-onnx pour **raffiner les frontières de tours**. Le label natif n'est pas écrasé : il reste dans `segment.speaker` comme prior/provenance, tandis que le label sherpa est porté par `diarization_speaker`. Avec des timestamps mot, un segment natif peut donc être scindé en plusieurs sous-segments qui conservent tous le même prior STT.

L'identité finale `speaker_cluster` (`S1`, `S2`, ...) est ensuite décidée par reconnaissance acoustique segmentaire. Un même label natif peut donc être scindé en plusieurs Sx, et des labels natifs différents peuvent converger vers le même Sx sur match acoustique fort.

## Cohérence entre chunks

Les labels STT/sherpa restent locaux à chaque appel et sont namespacés avec l'identifiant du job (`chunk_<id>:S01`). Depuis la 1.25, cette valeur brute ne définit plus S1/S2 : elle sert seulement de bootstrap lorsque le segment n'a pas encore assez de preuve acoustique. Les embeddings du segment comparent ensuite la voix aux références Sx déjà observées dans la session.

## Mode best-effort

Par défaut :

```toml
required = false
```

Une panne du binaire/modèle sherpa ne détruit pas la transcription : le STT est persisté sans speaker externe.

Avec :

```toml
required = true
```

la diarisation devient une étape requise et le job suit la politique normale de retry/erreur si elle est indisponible.

## Sécurité

- aucun appel réseau n'est effectué par Ambient pour cette étape ;
- aucun téléchargement implicite de modèle ;
- subprocess borné par timeout ;
- stdout est parsé uniquement pour les lignes d'intervalles attendues ; les logs/progrès sont ignorés ;
- SQLite reste en schéma v18 pour la 1.25 ; aucun changement de schéma n’est requis par cette refonte.

## Références upstream

- documentation : https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html
- CLI : https://github.com/k2-fsa/sherpa-onnx/blob/master/sherpa-onnx/csrc/sherpa-onnx-offline-speaker-diarization.cc
