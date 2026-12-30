# Pagination API 1.22.0

## Transcript

Première page :

```http
GET /api/v1/sessions/42/transcript?view=utterances&limit=200
```

Suite :

```http
GET /api/v1/sessions/42/transcript?view=utterances&limit=200&cursor=<next_cursor>
```

Le curseur est opaque et doit être renvoyé inchangé. `page.has_more=false` termine le parcours. Après un événement SSE signalant une mutation du transcript, repartir de la première page est recommandé.

Une utterance n’est jamais coupée artificiellement par la pagination : le backend consomme le look-ahead nécessaire avant de positionner `next_cursor`.

Sans `limit` ni `cursor`, le transcript complet est toujours retourné pour compatibilité API 1.21.

## Historiques

Les collections historiquement croissantes utilisent `limit + offset` et retournent `page {limit,offset,total}`. Les nouveaux clients doivent incrémenter `offset` de la taille réellement consommée.

## Listes batch

Pour une liste légère :

```http
GET /api/v1/sessions/42/batch-transcriptions?limit=50&offset=0&include_content=false
```

Charger ensuite le détail d’une version batch pour obtenir son Markdown.

## Benchmark

```bash
ambient-transcriber api-benchmark --session-id 42 --iterations 25 --warmup 3
```

Le résultat contient le transcript complet et la première page pour comparer latence et `response_bytes`.
