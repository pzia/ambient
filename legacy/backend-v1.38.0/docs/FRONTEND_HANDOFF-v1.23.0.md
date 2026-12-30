# Frontend handoff — API 1.23.0 / backend 1.32.0

## Priorité UI : respecter le cache HTTP natif

API 1.23 publie désormais des politiques `Cache-Control` adaptées et des `ETag` sur les GET revalidables.

### À faire

- Supprimer tout `cache: "no-store"` appliqué globalement aux appels API GET.
- Laisser `fetch`/le navigateur gérer le cache normalement.
- Accepter les réponses `304 Not Modified` via le cache navigateur ; aucun traitement spécifique n’est nécessaire avec le fetch standard.
- Si l’UI gère elle-même les validateurs, `ETag` est exposé CORS et `If-None-Match` est autorisé.
- Conserver la pagination cursor-based API 1.22 du transcript (`limit` + `page.next_cursor`).

### TTL utiles

- OpenAPI : 5 min.
- `/storage` : 30 s (+ stale-while-revalidate 60 s).
- `/stt/models` et `/stt/comparison-targets` : 30 s.
- backends STT/diarisation probés : 5 s.

Les endpoints runtime (`status`, `health`, `metrics`, routing, quotas, batch status, capture state…) restent strictement `no-store`.

## Collections métier

Sessions, transcript, speakers et historiques sont `private, no-cache` avec `ETag` : le navigateur peut conserver le body mais doit le revalider avant de le réutiliser. Une représentation inchangée produit `304` sans body.

Après une invalidation SSE, refaire le GET normalement ; ne pas utiliser un cache applicatif qui contourne la revalidation HTTP.

## Contrat

OpenAPI expose `x-ambient-cache-control` sur chaque GET et documente les réponses `304` des ressources revalidables. Aucun nouveau type métier JSON n’est requis.
