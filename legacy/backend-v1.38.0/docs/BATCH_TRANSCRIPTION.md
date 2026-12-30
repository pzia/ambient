# Transcription batch offline — 1.28

Le batch retranscrit l'audio retenu des sessions fermées avec une configuration STT indépendante du live. Chaque version garde ses propres segments et publie un Markdown dans Documents/PJ.

## Planification et statut

```toml
[batch]
enabled = true
guarded_windows = ["19:00-23:00", "07:00-09:00"]
unrestricted_windows = ["23:00-07:00"]
timezone = "local"
pause_when_live_session_open = true
require_idle_processing_queue = true
```

Une fenêtre peut traverser minuit. `guarded_windows` respecte les deux garde-fous live/queue ; `unrestricted_windows` les ignore. Si les deux se chevauchent, le mode unrestricted gagne. L'enqueue reste possible hors fenêtre ; seule l'exécution attend.

`GET /api/v1/batch/status` expose `schedule.guarded_windows`, `schedule.unrestricted_windows`, `schedule.active_mode` et `schedule.block_reason`, ainsi que `window_open` et `config_source`. Le champ racine `windows` est conservé pour compatibilité API 1.18 et reflète la plage guarded effective.

Compatibilité : si `guarded_windows` est absente, l'ancienne clé `windows` est utilisée comme plage protégée. Si `config_source.stale=true`, le fichier a changé depuis le démarrage du processus API.

## STT batch

```toml
[batch.stt]
backend = "local_whisper"
language = "fr"

[batch.stt.local_whisper]
model = "small"
compute_type = "int8"
beam_size = 3
word_timestamps = true
```

La clé logique `session_id + source_hash + config_hash` évite les doublons identiques. Un autre modèle/config crée une version distincte ; `force=true` en crée volontairement une nouvelle.

Le profil batch peut aussi être changé sans éditer le TOML :

```bash
ambient-transcriber stt-list
ambient-transcriber stt-set --scope batch whisper-small
ambient-transcriber restart
```

L'API équivalente est `GET /api/v1/stt/models` puis `PATCH /api/v1/stt` avec `scope=batch`.

## UI / historique

Chaque objet `BatchTranscription` expose `display_name`, destiné au titre de carte UI. Le hash reste un détail technique. Un job `pending` peut être retiré avec :

```http
DELETE /api/v1/batch-transcriptions/{batch_id}
```

## Titrage de session

À la completion, une session dont le titre est absent/vide/`Sans titre` reçoit un titre local déterministe issu du transcript batch complet. Un titre existant n'est jamais écrasé. Une erreur de titrage ne fait pas échouer le batch.

## Documents/PJ

À completion, un document `mode=batch_transcript` est créé et téléchargeable via `/api/v1/session-documents/{document_id}/download` en Markdown.

## Comparaison / promotion

Le batch reste indépendant du transcript principal tant que l'utilisateur ne demande rien.

```http
GET /api/v1/batch-transcriptions/{batch_id}/comparison
```

retourne une comparaison textuelle normalisée. Pour promouvoir :

```http
POST /api/v1/batch-transcriptions/{batch_id}/promote
{"dry_run": true}
```

puis, après confirmation explicite :

```http
POST /api/v1/batch-transcriptions/{batch_id}/promote
{"dry_run": false}
```

La promotion supersède les segments live visibles et crée une nouvelle révision depuis les segments batch. Les anciennes révisions restent stockées.

## CLI

```bash
ambient-transcriber batch-status
ambient-transcriber batch-enqueue --all
ambient-transcriber batch-enqueue --session 42 [--force]
ambient-transcriber batch-delete <batch_id>
ambient-transcriber batch-compare <batch_id>
ambient-transcriber batch-promote <batch_id> --dry-run
ambient-transcriber batch-promote <batch_id>
```

## Nettoyage LLM et variantes documentaires (1.37.0)

Le STT batch termine et publie toujours une variante `raw` avant tout nettoyage LLM. Lorsque `[batch.transcript_cleanup].enabled = true` (défaut), un worker distinct nettoie ensuite le transcript par blocs compatibles avec la fenêtre du modèle. Les erreurs provider ne font pas échouer le STT : l'état repasse `pending` avec backoff et la progression déjà réussie est conservée pour reprise, y compris après restart.

`[batch.transcript].include_speakers` pilote uniquement le rendu final. Les speakers restent associés aux segments en base. Lorsque `use_context_documents = true`, les documents de contexte servent uniquement à fiabiliser noms propres, acronymes et vocabulaire.

Le batch expose `raw_document_id`, `cleanup_document_id` et `cleanup_state`; `document_id` désigne la variante courante.
