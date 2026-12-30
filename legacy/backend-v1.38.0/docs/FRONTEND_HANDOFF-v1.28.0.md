# Frontend handoff — API 1.28.0 / backend 1.37.0

SQLite : **v24**.

## Batch transcript : brut et nettoyé

`BatchTranscription` expose désormais :

- `raw_markdown` / `raw_document_id` : version brute, toujours conservée ;
- `cleanup_document_id` : version nettoyée LLM lorsqu'elle existe ;
- `cleanup_state` : `disabled | pending | running | completed | failed` ;
- `cleanup_attempts`, `cleanup_provider`, `cleanup_model`, `cleanup_last_error`, `cleanup_next_attempt_at`, `cleanup_updated_at`.

`document_id` reste l'identifiant du document courant : brut tant que le nettoyage n'est pas terminé, puis nettoyé après succès.

Les documents de session exposent aussi `variant = generated | raw | cleaned`.

Le nettoyage LLM est asynchrone vis-à-vis du STT batch : un batch peut être `completed` avec `cleanup_state=pending` si le LLM est momentanément indisponible. L'UI ne doit donc pas assimiler `cleanup_pending` à un échec du STT.

## Locuteurs

`[batch.transcript].include_speakers` pilote le rendu du transcript batch. La donnée speaker reste conservée côté backend même si le document final masque les locuteurs.

## Externalisation

L'externalisation documentaire est une politique backend/config. Aucun chemin arbitraire n'est fourni par l'UI. Les fichiers externalisés ne sont pas supprimés quand une session Ambient est supprimée.

## Sessions après interruption longue

Aucun changement UI requis. Après un trou réel de capture supérieur ou égal à `session_idle_close_seconds`, y compris une suspension du PC, la reprise produit une nouvelle session.

## Benchmark CLI

Pas d'impact UI obligatoire : `reference-benchmark` accepte maintenant `--target` répétable.
