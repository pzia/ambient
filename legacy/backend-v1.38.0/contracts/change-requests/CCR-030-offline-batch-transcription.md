# CCR-030 — Offline scheduled batch transcription

Status: **resolved**  
API target: **v1.17.0**  
Backend target: **v1.26.0**  
SQLite: **v19**

## Problem

La transcription live privilégie la latence et sa segmentation devient un état métier éditable. Une retranscription offline de meilleure qualité doit pouvoir repartir de l'audio complet avec un moteur différent, sans casser les corrections live ni imposer un alignement artificiel des segments. Le traitement peut être coûteux et doit pouvoir être réservé à une plage nocturne. Enfin, son résultat doit être visible dans les Documents/PJ de la session comme un fichier Markdown.

## Decision

Créer un sous-système batch indépendant.

### Isolation du transcript live

Le batch persiste ses résultats dans `batch_transcriptions` et `batch_transcription_segments`. Il **ne crée, ne remplace et ne modifie aucune ligne de `segments`**. Il peut donc resegmenter librement l'audio.

Une future action explicite de comparaison/promotion pourra faire le pont ; elle n'appartient pas à CCR-030.

### Éligibilité / enqueue

Seules les sessions `closed` avec audio retenu disponible sont éligibles. Le daemon peut auto-enfiler les sessions fermées (`auto_enqueue_closed_sessions=true`) ; CLI/API permettent aussi un enqueue ciblé ou global.

Dès l'enqueue, un lease de rétention protège l'audio contre la purge rolling jusqu'à la completion/fin du traitement.

### Configuration STT séparée

`[batch.stt]` est indépendant de `[speech]`. Le profil par défaut est `local_whisper`, modèle `small`, `int8`, avec timestamps mot. Le routage batch est fixe : aucun overflow provider implicite.

### Fenêtres horaires

`batch.windows` contient des intervalles `HH:MM-HH:MM`. Une fenêtre peut traverser minuit (`22:00-04:00`). Plusieurs fenêtres sont permises ; une liste vide ou `start == end` signifie 24/7. `batch.timezone` accepte `local` ou une timezone IANA.

L'enqueue est autorisé hors fenêtre ; seule l'exécution est reportée.

### Priorité et cession

Le batch est basse priorité. Par défaut, une session live ouverte ou un `processing_job` live pending/running empêche d'engager une tranche. Les conditions sont réévaluées entre les tranches audio `batch.chunk_seconds`. Une inférence STT en cours n'est pas tuée au milieu d'une tranche.

### Speakers

La diarisation sert aux frontières de tours. L'identité S1/S2 est ensuite reconstruite acoustiquement sur les segments batch ; les labels natifs du STT restent de la provenance/prior. Le matching vers des profils globaux connus est best-effort. Le batch n'écrit pas ses clusters dans les segments live et n'apprend pas silencieusement de nouveaux embeddings de profil.

### Idempotence et historique

La combinaison `session_id + source_hash + config_hash` identifie une version logique. Sans `force`, un job pending/running/completed identique est réutilisé. Un changement d'audio/configuration ou `force=true` crée une nouvelle version. Les documents historiques restent accessibles.

### Publication Document/PJ

À completion, le backend crée un `session_documents` avec :

- `mode = batch_transcript`;
- le Markdown complet ;
- `filename` se terminant en `.md`;
- `batch_transcription_id`.

`GET /api/v1/sessions/{session_id}/documents` expose `download_url`. `GET /api/v1/session-documents/{document_id}/download` sert le contenu en `text/markdown` avec `Content-Disposition: attachment`.

## API additions

```http
GET  /api/v1/batch/status
POST /api/v1/batch/enqueue
GET  /api/v1/sessions/{session_id}/batch-transcriptions
POST /api/v1/sessions/{session_id}/batch-transcriptions
GET  /api/v1/batch-transcriptions/{batch_id}?include_segments=true
GET  /api/v1/session-documents/{document_id}/download
```

`SessionDocumentMode` ajoute `batch_transcript`. Le POST historique de génération LLM reste `conversation|summary` seulement.

## CLI

```bash
ambient-transcriber batch-status
ambient-transcriber batch-enqueue --all
ambient-transcriber batch-enqueue --session 42 [--force]
```

## Non-goals

- promotion automatique du batch en transcript live ;
- alignement ou merge automatique des segmentations live/batch ;
- suppression automatique des anciens batchs ;
- interruption préemptive au milieu d'une inférence STT ;
- modification de la configuration live STT depuis l'API.

## UI guidance

Dans la vue session, traiter `mode=batch_transcript` comme un document/PJ généré. Afficher au minimum nom, date, moteur/modèle, statut du batch associé et action Télécharger/Ouvrir. Une vue avancée peut lister l'historique via `/batch-transcriptions`, mais ne doit jamais présenter un batch comme ayant remplacé le transcript live sans action utilisateur explicite.
