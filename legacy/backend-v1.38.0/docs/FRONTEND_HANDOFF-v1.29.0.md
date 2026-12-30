# Frontend handoff — API 1.29.0 / backend 1.38.0

## Génération de documents

Le `POST /api/v1/sessions/{session_id}/documents` est désormais **asynchrone**.

Requête :

```json
{"mode":"summary","force":false}
```

Réponse : **HTTP 202** avec un `DocumentGenerationJob`.

États possibles : `pending`, `running`, `retry_wait`, `completed`, `failed`, `cancelled`.

L'UI doit afficher immédiatement l'état du job puis interroger :

- `GET /api/v1/document-jobs/{job_id}` ;
- ou `GET /api/v1/sessions/{session_id}/document-jobs`.

Quand `state=completed`, `document_id` référence le document final. Un double clic équivalent peut retourner le même job avec `deduplicated=true`. Si le document existait déjà pour exactement la même source, le job peut déjà être `completed` avec `reused=true`.

## Post-batch

Après un batch finalisé par la 1.38.0, le backend planifie automatiquement les documents manquants `conversation` et `summary` lorsque `[batch.documents]` les active. Ils peuvent donc apparaître quelques secondes après le transcript batch sans action utilisateur.

La migration ne déclenche **aucun backfill massif** des anciens batchs déjà terminés avant la 1.38.0.

Le backend attend le transcript nettoyé lorsque `batch.transcript_cleanup` est en cours. Si le cleanup est désactivé ou en échec terminal, le transcript brut sert de fallback.

## Configuration

```toml
[documents.jobs]
enabled = true
retry_initial_seconds = 60
retry_max_seconds = 3600
max_attempts = 0
poll_seconds = 1.0

[batch.documents]
generate_conversation = true
generate_summary = true
only_if_missing = true
```

## Point frontend distinct

Le `ReferenceError: relativeTimestamp is not defined` observé dans la fiche locuteur est un défaut du bundle UI et n'est pas corrigé par le backend 1.38.0. Le frontend doit importer/définir le helper utilisé par cette vue.
