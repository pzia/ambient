# Cache HTTP — API 1.23.0

API 1.23 laisse le navigateur amortir les représentations sûres sans rendre l’IHM obsolète.

## Politique

| Ressource | `Cache-Control` |
|---|---|
| OpenAPI | `public, max-age=300` |
| `/api/v1/storage` | `private, max-age=30, stale-while-revalidate=60` |
| `/api/v1/stt/models`, `/stt/comparison-targets` | `private, max-age=30, stale-while-revalidate=120` |
| `/api/v1/stt/backends`, `/diarization/backends` | `private, max-age=5, stale-while-revalidate=15` |
| GET métier mutable (sessions, transcript, speakers, historiques…) | `private, no-cache` + `ETag` |
| runtime (`health`, `status`, `metrics`, batch status, capture state, quotas…) | `no-store` |
| mutations / erreurs | `no-store` |

SSE reste `no-cache` et les previews audio restent `no-store`.

## Revalidation

Une réponse métier cacheable porte un validateur :

```http
ETag: "sha256-..."
```

Après expiration ou avec `private, no-cache`, le navigateur peut revalider :

```http
If-None-Match: "sha256-..."
```

Si le contenu sérialisé est identique, l’API répond :

```http
HTTP/1.1 304 Not Modified
Content-Length: 0
```

L’IHM réutilise alors son body local : aucun JSON n’est retéléchargé ou reparsé.

## Recommandation frontend

Ne pas forcer `cache: "no-store"` sur le wrapper HTTP global. Utiliser le comportement `fetch` normal et laisser `Cache-Control`/`ETag` piloter le navigateur.

Après un événement SSE indiquant une mutation, refaire le GET normalement. Une ressource `private, no-cache` sera revalidée avant réutilisation ; si elle a changé, le backend renvoie 200 + nouveau body/ETag.

## Limite

L’ETag de 1.23 porte sur la représentation sérialisée après calcul de la réponse. Un `304` économise surtout transfert réseau, allocation côté navigateur et parsing JSON. Les TTL courts des catalogues et de `/storage` évitent, eux, la requête serveur pendant leur durée de fraîcheur.
