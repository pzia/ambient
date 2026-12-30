# Frontend handoff — API 1.22.0 / backend 1.31.0

## Priorité UI : transcript progressif

Pour ouvrir une session, ne plus demander le transcript complet. Utiliser :

```http
GET /api/v1/sessions/{id}/transcript?view=utterances&limit=200
```

Puis demander la suite avec `cursor=page.next_cursor`. Le curseur est **opaque** : ne pas le parser, le reconstruire ou le modifier. Arrêter lorsque `page.has_more=false`.

La consolidation `utterances` reste sémantiquement stable : une utterance peut dépasser la limite physique de lecture et n’est jamais coupée uniquement à cause d’une frontière de page.

Après une invalidation SSE/transcript changed, le parcours simple recommandé est de jeter les curseurs locaux et recharger la première page.

## Compatibilité

Sans `limit` ni `cursor`, le backend conserve le mode complet API 1.21. L’UI 1.22 doit néanmoins toujours fournir `limit` sur la vue transcript.

## Historiques secondaires

Utiliser `limit + offset` et `page.total` pour les collections historiques : `/search`, samples speaker, opérations speaker, opérations structurelles, reprocess jobs, speaker reassignments et comparaisons STT.

PJ, documents, segment-splits et batch-transcriptions acceptent aussi `limit/offset`. Charger ces panneaux à la demande plutôt qu’à l’ouverture initiale de la session.

Pour la liste des batchs, utiliser :

```http
GET /api/v1/sessions/{id}/batch-transcriptions?limit=50&offset=0&include_content=false
```

Le Markdown complet doit être chargé uniquement via le détail de la version choisie.

## Types

Nouveaux types principaux : `CursorPage`, `TranscriptPageResponse`, `OffsetCollection<T>`, `SessionCollectionPage<T>`.
