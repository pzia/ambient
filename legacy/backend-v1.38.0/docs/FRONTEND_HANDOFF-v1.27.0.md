# Frontend handoff — API 1.27.0 / backend 1.36.0

SQLite : **v23 inchangé**.

## Export Markdown brut

Ajouter une action **Exporter → Markdown brut** qui déclenche directement :

```http
GET /api/v1/sessions/{session_id}/transcript.md
```

Le navigateur reçoit un fichier `session-<id>-transcript.md` en `text/markdown`. Aucun appel LLM n'est réalisé et aucun document n'est créé dans l'historique Documents.

Option disponible :

```http
GET /api/v1/sessions/{session_id}/transcript.md?timestamps=false
```

Par défaut, les timestamps relatifs `HH:MM:SS` sont inclus.

Erreurs à gérer :

- `404 session_not_found` ;
- `409 empty_transcript` ;
- `400 invalid_query`.

## Résumé / conversation LLM

Aucun changement de payload UI. Le backend 1.36.0 corrige le fallback de configuration : si `[documents].provider` est vide/absent, il réutilise `refinement.provider` au lieu d'imposer le nom historique `main`.
