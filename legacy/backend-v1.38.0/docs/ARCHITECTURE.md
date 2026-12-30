# Architecture 1.35 — graphe audio, persistance, API, STT et reconnaissance speaker

## Découverte

Ambient n'encode aucun périphérique ni application. Il observe :

1. les sources/sinks disponibles ;
2. **tous les microphones matériels** ALSA/BlueZ, même non-default/SUSPENDED ;
3. les `source-outputs` et `sink-inputs` ouverts ;
4. les liens PipeWire natifs `Stream/Input/Audio` / `Stream/Output/Audio` ;
5. le default output comme fallback de capture de ce que joue le poste.

```text
PipeWire / PipeWire-Pulse
        │
        ├── microphones physiques ──────────────┐
        ├── defaults                            │
        ├── clients Pulse/PipeWire-Pulse        │
        └── streams/liens PipeWire natifs       │
                                                ▼
                                      Stream discovery
                                                │
                                      dédup Pulse/native
                                                │
                                                ▼
                                       CaptureManager (N)
                                                │
                                     VAD indépendant/stream
                                                │
                         overlap forcé + ancre speaker naturelle
                                                │
                                                ▼
                                      Session correlation
                                                │
                                          queue SQLite
                                                │
                                          STTBackend
                                  ┌─────────────┼─────────────┐
                                  │             │             │
                              provider   local_whisper   local_moss   local_vosk
                                  └─────────────┼─────────────┘
                                                │
                                  diarisation = frontières
                                                │
                                  dédup overlap + cross-source
                                                │
                                  embeddings par segment
                                                │
                                  speaker cluster S1/S2
```

## Identités

- **Physical device** : clé stable par propriétés matérielles/adresse Bluetooth/serial/bus path.
- **Endpoint** : input/output logique exposé par PipeWire.
- **Client stream** : flux applicatif observé ; les vues Pulse et natives sont fusionnées par `object.serial` lorsque possible.
- **Capture stream** : instance Ambient sur un endpoint.
- **Session** : continuité conversationnelle, indépendante des périphériques.

## Multi-mic

Ouvrir plusieurs micros ne crée pas plusieurs sessions par défaut. Chaque VAD travaille indépendamment. La session n'est touchée que lorsqu'un stream produit un segment de parole. Deux micros qui entendent la même intervention sont rattachés à la même continuité puis la déduplication cross-source masque l'écho/duplicat textuel.

## Segmentation VAD puis buffer ASR

Depuis la 1.7, deux niveaux sont explicitement séparés :

```text
PCM continu
   ↓
VAD par stream
   ↓ régions de parole
ASRBuffer par stream
   ↓ chunks 8–30 s (cible 18 s)
STTBackend sélectionné
   ↓
provider | local_whisper | local_moss
```

Une pause naturelle ferme une **région VAD** après `vad_end_silence_ms`. Une parole continue est forcée à `vad_max_segment_seconds`. Sur coupure forcée, `stt_chunk_overlap_ms` reste conservé pour ne pas perdre un mot au bord ; le buffer ASR retire ensuite cette duplication avant d'agréger les régions.

Le buffer utilise `asr_min_chunk_seconds`, `asr_target_chunk_seconds` et `asr_max_chunk_seconds`. Une région courte n'est donc plus automatiquement un appel provider. Le timer `asr_short_flush_idle_seconds` garantit toutefois qu'une courte phrase isolée n'attend pas indéfiniment.

Sur coupure naturelle, le VAD peut encore garder une queue `speaker_context_overlap_ms` afin de préserver la continuité acoustique et le silence réel. Cette ancre est retirée du contenu frais lors de l'agrégation. Le vrai contexte inter-appels est ensuite ajouté **une seule fois** par le buffer ASR avec `asr_context_overlap_ms`, si la reprise est dans `asr_context_max_gap_ms`.

Le chunk final transporte notamment `leading_overlap_ms`, `asr_fresh_duration_ms`, `asr_input_duration_ms`, `asr_vad_region_count`, `asr_buffer_wait_ms` et `asr_flush_reason`. Après transcription, les segments identiques du même stream ne sont dédupliqués que dans la fenêtre d'overlap connue.

Le choix 1.7 est volontairement **single-pass** : Ambient ne retranscrit pas plusieurs fois un buffer croissant pour produire un texte provisoire, afin de ne pas multiplier les inférences/appels sur le même audio.

## Abstraction STT et diarisation 1.17

Le daemon instancie un unique backend STT partagé par les workers. Tous les backends renvoient une forme normalisée `text/language/segments[{start,end,text,speaker}]`, afin que stockage, déduplication, réconciliation speaker et voiceprints restent indépendants du moteur.

`local_whisper` charge `faster-whisper` de façon lazy et conserve le VAD Ambient (`vad_filter=false`). L'accès concurrent au même modèle est borné par `num_workers`. Le téléchargement du modèle est interdit par défaut.

`local_moss` reste hors-processus. Le chemin recommandé est désormais `moss-transcribe.cpp` + un GGUF local : Ambient exécute le CLI en `--format json` et récupère directement `{start,end,speaker,text}`. Le serveur OpenAI-compatible strictement loopback de 1.16 reste disponible en compatibilité.

Après STT, une couche `DiarizationBackend` optionnelle peut exécuter `sherpa-onnx-offline-speaker-diarization`. Depuis la 1.25 elle peut être utilisée même si le STT possède déjà des speakers natifs (MOSS) : son rôle principal est de proposer des **frontières de tours**. Avec des timestamps mot, les intervalles sherpa sont projetés au niveau du mot et le segment est scindé aux changements ; sans timestamps mot, le recouvrement dominant reste un indice plus grossier. Un `segment.speaker` natif est conservé comme prior/provenance et n'est pas remplacé par sherpa.

## Corrélation de session

Pour chaque premier segment utile d'un stream : continuité temporelle, même device, direction complémentaire, application partagée et default contribuent au score. La 1.3 conserve encore une seule session live courante par poste ; les conversations concurrentes indépendantes restent un chantier ultérieur.

## STT et résilience

Le STT ne bloque jamais la capture. Pour `provider`, circuit breaker et `Retry-After` restent actifs. Pour les backends locaux, la readiness empêche de retirer un job tant que le runtime n’est pas prêt. Dans tous les cas, queue SQLite, rétention et quota spool permettent le rattrapage après panne. Les pertes bornées créent `audio_gap`.

## Raffinement

Le provider texte est séparé du STT. Le raffinement utilise un structured output JSON Schema si disponible, puis `json_object`, puis prompt simple. Les lots invalides/tronqués sont scindés et aucune écriture partielle n'est effectuée avant validation exacte des IDs.

## Speakers de session — autorité acoustique 1.25

`session_speaker` reste le label brut namespacé de l'appel STT (`chunk_N:SPEAKER_XX`) et sert uniquement de provenance/bootstrap. `speaker_cluster` (`S1`, `S2`, ...) est désormais l'identité **intra-session** matérialisée au niveau du segment.

Pour chaque segment assez long/propre, Ambient extrait les voiceprints portable et/ou neural puis les compare aux références Sx déjà observées dans la session. Un match fort rattache le segment au cluster correspondant. Si le cluster suggéré par le provider possède déjà des références acoustiquement incompatibles, Ambient crée un nouveau Sx (`acoustic-session-split`). Si le signal est ambigu, il s'abstient et conserve temporairement le prior provider avec une confiance non autoritaire.

Conséquence importante : deux segments partageant exactement le même `chunk_N:SPEAKER_00` peuvent finir dans S1 et S2. Inversement, deux labels STT différents peuvent converger vers S1. Les anciennes tables `session_speaker_members` restent utiles pour le bootstrap et la compatibilité, mais ne sont plus autorisées à écraser un cluster dont la raison est acoustique ou manuelle.

L'identification globale (`speaker_profile_id`) est ensuite évaluée à partir du même segment acoustique. La propagation historique `same-local-speaker = 1.0` a été supprimée. Une identité confirmée par l'utilisateur peut se propager dans la session seulement après un match acoustique du segment avec son cluster confirmé.

## API, SQLite et priorité CPU — 1.19

Le daemon et l'API restent deux processus séparés. Le daemon peut saturer le CPU avec un backend local sans bloquer directement les threads HTTP, mais les deux processus partagent le scheduler et SQLite. La 1.19 protège donc le plan de contrôle :

- migration SQLite une fois au démarrage via `ensure_database_ready`, sans `integrity_check` sur les lectures ;
- connexions `query_only` pour les lectures UI/SSE chaudes ;
- `/status` basé en priorité sur le snapshot daemon déjà produit périodiquement ;
- pagination des sessions avant agrégation ;
- daemon systemd en `Nice=5`, API en priorité normale ;
- MOSS C++ sérialisé par backend (`max_concurrency=1` par défaut).

`initialize_database()` reste réservé aux diagnostics explicites et aux migrations contrôlées.


## Pipeline batch offline — 1.26

Le batch est un pipeline **parallèle** au transcript live :

```text
session closed + audio retained
          ↓ enqueue + retention lease
     fenêtre horaire ? ── non → pending
          ↓ oui
     priorité live libre ? ── non → pending/yield
          ↓ oui
  STT batch indépendant, par tranches
          ↓
 diarisation = frontières de tours
          ↓
 embeddings / clusters S1/S2 batch
          ↓
 batch_transcription_segments
          ↓
 Markdown complet
          ↓
 session_documents(mode=batch_transcript)
```

`batch_transcription_segments` est volontairement disjoint de `segments`. La frontière de segmentation peut donc différer librement du live. Le document Markdown est un artefact de session accessible via l'API Documents ; une éventuelle promotion/diff vers le live est laissée à une évolution ultérieure.


## Découpage interne 1.33

La couche SQLite est désormais structurée en deux niveaux :

```text
modules métier
   │
   ├── storage.py              # façade de compatibilité / services de persistance
   │      │
   │      └── persistence/
   │             ├── db.py     # connexions / context managers
   │             └── schema.py # schéma v22 + migrations
```

Le routage HTTP est également extrait progressivement :

```text
ApiApplication.dispatch
   ├── api_routes/runtime.py
   ├── api_routes/stt.py
   ├── api_routes/batch.py
   └── routes legacy restantes (sessions/speakers/documents…)
```

Les tests `test_architecture.py` empêchent la ré-accumulation immédiate des hotspots et l’introduction de nouveaux accès SQLite directs hors frontières autorisées.

### Reprise batch

Après acquisition du verrou exclusif du daemon, les jobs batch `running` laissés par un processus précédent sont remis `pending` sur la même identité logique. L’auto-enqueue ne crée pas de second travail tant qu’une session possède un batch actif.
## Découpage des composants 1.34

Le daemon principal est un **composition root**. Les classes historiques restent réexportées depuis `daemon.py`, mais leur implémentation vit désormais dans `daemon_capture.py`, `daemon_sessions.py`, `daemon_processing.py`, `daemon_batch.py` et `daemon_state.py`.

La persistance conserve `storage.py` comme façade de compatibilité, avec les primitives DB/schéma/migrations dans `persistence/`; la progression batch est isolée dans `persistence/batch_progress.py`.

Les opérations WAV communes sont centralisées dans `media.py`. Les types et opérations vectorielles speaker neutres sont dans `speaker_vectors.py`, ce qui évite un cycle entre `voiceprints.py` et `speaker_neural.py`.

Le CLI conserve ses commandes publiques mais les déclarations de sous-commandes sont regroupées par domaine dans `cli_registry.py`. Les nouveaux tests structurels sont nommés par domaine ; les fichiers `test_v*` restent un filet historique de compatibilité.

