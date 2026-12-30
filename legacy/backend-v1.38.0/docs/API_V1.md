# API métier v1

## Objectif

L'API v1 est la frontière stable entre Ambient Transcriber et une IHM indépendante. Le frontend ne doit connaître ni le schéma SQLite, ni PipeWire, ni FFmpeg, ni les formats bruts des providers.

```text
ambient-transcriber-ui
        │ HTTP JSON + SSE
        ▼
  /api/v1 (ce contrat)
        │
        ├── services de domaine / vues consolidées
        ├── SQLite / FTS5
        └── commandes de traitement existantes
```

L'API reste dans le dépôt/backend `ambient-transcriber`; le frontend peut vivre dans un dépôt séparé.

## Compatibilité

- Version de contrat : `1.14.0`.
- Préfixe stable : `/api/v1`.
- Header de réponse : `X-Ambient-API-Version: 1.14.0`.
- `X-Request-ID` est renvoyé sur chaque réponse et inclus dans les erreurs.
- Les champs peuvent être ajoutés de manière rétrocompatible pendant v1 ; un retrait/renommage nécessite `/api/v2`.

## Modèle de transcript

Les segments STT restent la source de vérité. La vue `utterances` est une consolidation de lecture calculée à la volée : segments visibles, même speaker et même source, séparés de moins de `max_gap_ms` (1600 ms par défaut).

```text
chunks audio -> segments STT -> déduplication -> utterances API -> UI
```

Une utterance fournit toujours `segment_ids`, de sorte que l'IHM puisse revenir au niveau brut pour le diagnostic ou une future édition.

## Speakers

Trois identités sont volontairement distinguées :

- `speaker_raw` : label retourné par un appel diarized STT (`chunk_123:SPEAKER_00`).
- `speaker_cluster` : speaker réconcilié dans une session (`S1`).
- `speaker_profile_id` : profil global inter-session.

L'endpoint `POST /api/v1/sessions/{id}/speaker-matches` représente une confirmation humaine. Il associe tout un cluster de session à un profil global existant ou en crée un nouveau. Les embeddings acoustiques provenant des segments concernés sont réaffectés au profil confirmé afin que les futures sessions bénéficient de la correction humaine.

## SSE

`GET /api/v1/events` émet :

- `ready`
- `sessions.changed`
- `transcript.changed`
- `speakers.changed`

Ce sont des notifications d'invalidation, pas un event sourcing complet. Le frontend recharge ensuite la ressource REST correspondante.

## Erreurs

Format unique :

```json
{
  "error": {
    "code": "session_not_found",
    "message": "Session introuvable",
    "request_id": "...",
    "details": {}
  }
}
```

Le frontend doit piloter ses branches sur `error.code`, pas sur le texte français.

## Documentation interactive

- Swagger UI : `/docs`
- OpenAPI JSON : `/api/v1/openapi.json`
- Contrat distribuable : `contracts/openapi.yaml`

Swagger UI utilise des assets CDN uniquement pour son renderer. Aucun asset externe n'est requis pour appeler l'API.

## Hébergement du frontend en production

Depuis le backend 1.6.0, le même serveur HTTP peut servir un build frontend installé. Le contrat d'hébergement est distinct du contrat métier OpenAPI ; voir `UI_HOSTING.md` et `../contracts/HOSTING.md`.

Origine locale par défaut : `http://127.0.0.1:8766`.


## Désidentifier un speaker de session (API 1.1.0)

```http
DELETE /api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}
```

L'opération est idempotente, ne supprime jamais le profil global et persiste le rejet humain afin de bloquer une reproposition automatique immédiate. Voir `contracts/openapi.yaml` et `contracts/change-requests/CCR-001-unidentify-session-speaker.md` pour la sémantique normative.


## Préécoute speaker sans réingestion (API 1.2.0)

CCR-002 ajoute un workflow de préécoute locale de samples déjà capturés sans les réinjecter dans STT, diarisation ou voiceprints.

```http
GET /api/v1/sessions/{session_id}/speakers/{speaker_cluster}/samples
POST /api/v1/sessions/{session_id}/speaker-samples/{sample_id}/preview
GET /api/v1/audio-previews/{preview_id}/media
DELETE /api/v1/audio-previews/{preview_id}
```

Le `POST` ne rend le média disponible qu'après ACK du daemon indiquant que la gate globale d'ingestion est active et que les buffers VAD/ASR ont été abandonnés. La lecture média supporte HTTP Range. Le `DELETE` est idempotent et applique une marge post-playback avant réouverture de l'ingestion.

En V1, toute parole humaine réellement prononcée pendant une preview est volontairement ignorée avec le playback : Ambient privilégie la garantie de non-réingestion. Une seule preview globale peut être active à la fois.

Les erreurs spécifiques incluent `speaker_sample_not_found`, `sample_not_previewable`, `preview_conflict`, `preview_not_found`, `preview_not_active`, `preview_expired` et `capture_coordination_unavailable`. La sémantique normative est dans `contracts/openapi.yaml` et la CCR résolue.


## Backends STT locaux (API 1.9.0)

```http
GET /api/v1/stt/backends
GET /api/v1/stt/status
```

`/stt/backends` est une vue read-only des moteurs connus. Chaque item expose notamment `id`, `kind`, `selected`, `configured`, `available`, `ready`, `model` et `capabilities`. Les IDs contractuels sont `provider`, `local_whisper` et `local_moss`.

Les capacités normalisées sont : `timestamps`, `word_timestamps`, `diarization`, `language_detection`, `streaming`, `hotwords`. Une capacité n'est déclarée vraie que si le backend Ambient l'exploite réellement dans cette release.

La sélection n'est **pas** une mutation HTTP : elle se fait dans `[speech].backend` puis par redémarrage du daemon. Cela évite qu'une UI puisse déclencher un téléchargement de modèle ou changer la destination audio sans action locale explicite.

`/stt/status` conserve `stt_mode`, `provider_block` et `queue`, et ajoute `backend` / `backend_status`. `provider_block` vaut `null` pour un backend local.


## Diarisation locale (API 1.10.0)

```http
GET /api/v1/diarization/backends
GET /api/v1/diarization/status
```

`/diarization/backends` publie les IDs contractuels `off` et `sherpa_onnx`, leurs chemins/configuration et les capacités normalisées `offline`, `speaker_intervals`, `confidence`. La sélection reste locale dans `[speaker.diarization].backend`.

`/diarization/status` expose `backend`, `required` et le snapshot runtime. `/api/v1/health` ajoute `diarization_backend` / `diarization_backend_status`.

Depuis la 1.25, la diarisation externe peut aussi raffiner les frontières quand un STT fournit déjà `segment.speaker`, sans écraser ce label natif. `local_moss` conserve son ID contractuel mais peut maintenant exposer `runtime="moss-transcribe.cpp"` ainsi que `binary`, `model_path`, `threads` et `last_duration_ms`.


## API 1.11.0

Ajoute quotas provider, affectations complètes des profils speaker, retraitement de l'audio retenu avec jobs observables, et réaffectation ciblée de segments speaker avec undo. Voir `contracts/releases/1.11.0/release-notes.md`.

## API 1.12.0

Ajoute la comparaison non destructive de tous les modèles STT configurés, la désidentification atomique d'un profil sur une session (CCR-019), et garantit l'extraction locale des `.eml` / `message/rfc822` comme contexte documentaire (CCR-020). Voir `contracts/releases/1.12.0/release-notes.md`.


## API 1.13.0

Ajoute l'annulation coopérative des jobs de retraitement audio (`pending|running|cancelling|cancelled|completed|failed`) et la continuation coordonnée d'une session live fermée avec conservation du `session_id` et de la timeline historique. Voir `contracts/releases/1.13.0/release-notes.md`.

## API 1.14.0

Ajoute les tiers de stockage hot/cold, la sélection persistante des sources de capture/retraitement, le routage STT hybride local/provider piloté par le backlog et les mesures répétées/warmup du comparateur multi-modèles. Voir `contracts/releases/1.14.0/release-notes.md`.

## API 1.15.0

### Garde anti-hallucination Whisper

```http
GET /api/v1/stt/hallucination-guard?session_id=42&limit=20
```

Lecture read-only de la politique effective et des événements `stt_segment_discarded`. Le filtre agit avant diarisation/persistance et expose `discarded_reason`, `pattern_id` et les signaux faibles ayant motivé la suppression.


## API 1.16 — statistiques du routage STT

```http
GET /api/v1/stt/routing/stats?session_id={id}&limit=20
```

Expose la part `local`/`overflow-provider` en chunks, secondes audio et texte. La métrique principale de délestage est `percentages.overflow_audio`; vérifier `text_metrics.complete` avant de considérer `overflow_words` comme exhaustif sur un historique pré-1.24.


## API 1.17.0 — transcription batch offline (CCR-030)

Nouveaux endpoints :

- `GET /api/v1/batch/status` ;
- `POST /api/v1/batch/enqueue` ;
- `GET /api/v1/sessions/{session_id}/batch-transcriptions` ;
- `POST /api/v1/sessions/{session_id}/batch-transcriptions` ;
- `GET /api/v1/batch-transcriptions/{batch_id}?include_segments=false|true` ;
- `GET /api/v1/session-documents/{document_id}/download` (`text/markdown`).

`SessionDocument.mode` accepte désormais `batch_transcript` et un document batch peut exposer `filename`, `batch_transcription_id` et `download_url`. La génération manuelle `POST /sessions/{id}/documents` reste limitée aux modes `conversation|summary`.

Une transcription batch est non destructive : ses segments sont dans un espace distinct et l'API ne promet aucune correspondance 1:1 avec les segments du transcript live.


## API 1.18.0 — batch UI, comparaison et promotion (CCR-031/035)

- `GET /api/v1/batch/status` ajoute `config_source`.
- `BatchTranscription` ajoute `display_name`.
- `DELETE /api/v1/batch-transcriptions/{batch_id}` supprime un job pending.
- `GET /api/v1/batch-transcriptions/{batch_id}/comparison` compare batch/live.
- `POST /api/v1/batch-transcriptions/{batch_id}/promote` prévisualise (`dry_run`) ou promeut explicitement le batch en nouvelle révision.

Le titrage automatique des sessions sans titre est reflété par les endpoints session existants.

## API 1.19.0 — sélection STT et planning batch dual (CCR-036/037)

### Sélection STT

- `GET /api/v1/stt` : sélection active `live` / `batch` et indicateur `restart_required` ;
- `GET /api/v1/stt/models` : profils sélectionnables, libellés UI, backend/modèle, disponibilité et flags actifs ;
- `PATCH /api/v1/stt` : persiste `{ "scope": "live|batch", "model_id": "..." }`.

Le frontend ne fournit jamais un chemin de modèle arbitraire : il choisit un `model_id` retourné par le catalogue. Le changement d'un scope n'affecte pas l'autre. Un profil inconnu retourne `400`; un profil connu mais non disponible retourne `409`.

### Planning batch

`GET /api/v1/batch/status` ajoute `schedule` :

- `guarded_windows` : fenêtres respectant session live et queue prioritaire ;
- `unrestricted_windows` : fenêtres autorisant le batch malgré ces deux signaux ;
- `active_mode` : `closed|guarded|unrestricted` ;
- `block_reason` : `none|outside_window|live_session_open|processing_queue_busy` ;
- `legacy_windows_in_use` : indique que la clé historique `windows` fournit la plage guarded.

Le champ racine `windows` reste présent pour compatibilité API 1.18.


## API 1.20.0 — édition structurelle et reset speaker

- `POST /api/v1/sessions/{session_id}/split`
- `POST /api/v1/sessions/merge`
- `GET /api/v1/session-structure-operations`
- `GET /api/v1/session-structure-operations/{operation_id}`
- `POST /api/v1/speaker-recognition/reset`

SQLite v20. Contrat additif ; voir `contracts/releases/1.20.0/release-notes.md`.


## API 1.21.0 — batch control, Record/Live et performances

- `GET|PATCH /api/v1/capture/state` : Record et préférence STT live indépendants ;
- `POST /api/v1/batch/run-now` : exécution batch immédiate ponctuelle ;
- `POST /api/v1/batch-transcriptions/{batch_id}/cancel` : annulation/arrêt coopératif ;
- `GET /api/v1/batch/status` expose `auto_reprocess_completed_sessions` ;
- le merge tolère les batchs source `pending`, les annule et ré-enfile le résultat si l’audio est complet ;
- `session_structure_busy` expose les blockers pour les jobs réellement incompatibles.

SQLite v21. Contrat additif ; voir `contracts/releases/1.21.0/release-notes.md`.


## API 1.22.0 — pagination scalable

Le transcript accepte `limit/cursor` avec `CursorPage`; les collections historiques retenues acceptent `limit/offset` et retournent `Page`. Sans pagination explicite sur les collections auparavant non bornées, la compatibilité 1.21 est conservée. Voir `PAGINATION-v1.22.0.md`.

## API 1.23.0 — cache HTTP conditionnel

- Les GET métier revalidables utilisent `private, no-cache` avec `ETag`.
- `If-None-Match` peut produire `304 Not Modified` sans body.
- `/storage` et les catalogues exposent des TTL courts.
- Les snapshots runtime, mutations et erreurs restent `no-store`; SSE reste `no-cache`.
- CORS expose `ETag` et autorise `If-None-Match`.

Voir `HTTP_CACHING-v1.23.0.md`.


## API 1.24.0 — reprise batch après restart

`BatchTranscription` expose `logical_key`, `recovered_after_restart`, `recovery_count` et `recovered_at`. Un job récupéré conserve son `id`; aucune nouvelle version n’est créée par le restart. SQLite v22.

## API 1.25.0 — progression batch et ETA

`BatchTranscription` ajoute `progress`, `audio_total_seconds`, `audio_processed_seconds`, `audio_remaining_seconds`, `eta_seconds`, `current_chunk`, `chunk_count`, `effective_rtf` et `processing_elapsed_seconds`.

La progression est calculée côté backend à partir des chunks terminés/persistés. `eta_seconds` peut être `null`; l’UI ne doit pas fabriquer son propre ETA. Après restart, les checkpoints SQLite v23 conservent la progression et évitent de retranscrire les chunks déjà validés. Voir `BATCH_PROGRESS-v1.25.0.md`.


## API 1.26.0 — persistance Record / Live et Vosk

CCR-056 rend `recording_enabled` durable dans SQLite. `GET|PATCH /api/v1/capture/state` garde le même schéma, mais l'état est désormais restauré avant la reprise des captures après restart/crash/reboot.

CCR-057 ajoute `local_vosk` aux backends STT publics. Les profils Vosk apparaissent dans le catalogue des modèles, peuvent être sélectionnés pour le live/batch et sont réutilisés par les comparaisons/benchmarks existants. Voir `VOSK_STT-v1.26.0.md`.
