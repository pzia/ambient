# CCR-047 — Cache HTTP et requêtes conditionnelles pour l’API

Status: **resolved**  
Requested by: **Backend/UI performance review**  
Created: **2026-09-08**  
API target: **v1.23.0**  
Backend target: **v1.32.0**  
Breaking requested: **no**  
Priority: **P1**

## 1. Problème

API 1.22 émet `Cache-Control: no-store` pour toutes les réponses JSON, y compris les référentiels et représentations qui peuvent être conservés ou revalidés sans risque métier. Cela force l’IHM à retélécharger et reparcourir des payloads inchangés et empêche le navigateur d’amortir certains endpoints coûteux, notamment le statut stockage.

## 2. Décision

API 1.23 introduit une politique de cache explicite par famille d’endpoint.

| Famille | Politique |
|---|---|
| OpenAPI | `public, max-age=300` |
| `/storage` | `private, max-age=30, stale-while-revalidate=60` |
| catalogues STT non-probés | `private, max-age=30, stale-while-revalidate=120` |
| catalogues STT/diarisation avec probe runtime | `private, max-age=5, stale-while-revalidate=15` |
| collections métier GET mutables | `private, no-cache` + `ETag` |
| snapshots runtime (`status`, `health`, `metrics`, routing, quotas, batch status, capture state…) | `no-store` |
| mutations et erreurs | `no-store` |
| SSE | `no-cache` inchangé |
| preview audio | `no-store` inchangé |

`private, no-cache` autorise le navigateur à conserver la représentation mais impose une revalidation avant réutilisation. Cela évite une donnée UI périmée tout en permettant une réponse `304 Not Modified` sans corps.

## 3. ETag / 304

Pour les GET/HEAD cacheables, le backend calcule un `ETag` fort sur la représentation sérialisée exacte.

Le client peut renvoyer :

```http
If-None-Match: "sha256-..."
```

Si la représentation est inchangée :

```http
HTTP/1.1 304 Not Modified
Cache-Control: private, no-cache
ETag: "sha256-..."
Content-Length: 0
```

Le `304` ne contient aucun body JSON.

## 4. CORS

Pour une UI servie depuis une origine autorisée :

```http
Access-Control-Allow-Headers: Content-Type, X-Request-ID, If-None-Match
Access-Control-Expose-Headers: X-Request-ID, X-Ambient-API-Version, ETag
```

L’UI peut donc lire `ETag` et, si nécessaire, gérer explicitement `If-None-Match`. Le cache HTTP natif du navigateur reste le chemin recommandé.

## 5. Compatibilité

Évolution additive :

- aucun payload JSON existant ne change ;
- aucun endpoint n’est supprimé ;
- les endpoints runtime/mutations restent `no-store` ;
- un ancien client ignorant le cache continue à recevoir des réponses 200 normales ;
- `304` n’est observable que lors d’une requête conditionnelle.

## 6. Recommandations UI

- Ne pas utiliser globalement `fetch(..., {cache: "no-store"})`.
- Laisser le navigateur appliquer les headers API par défaut.
- Garder le chargement paginé API 1.22 pour le transcript.
- Après invalidation SSE, recharger normalement la ressource ; `no-cache` forcera sa validation.
- Pour les catalogues TTL, accepter la courte durée de vie publiée par le backend.

## 7. Critères d’acceptation

- [x] `_send()` ne force plus `no-store` lorsqu’une politique plus adaptée est définie.
- [x] `/storage` dispose d’un TTL court.
- [x] OpenAPI et catalogues disposent de TTL adaptés.
- [x] Les collections métier mutables utilisent `private, no-cache` et `ETag`.
- [x] Les snapshots runtime restent `no-store`.
- [x] `If-None-Match` peut conduire à `304` sans body.
- [x] CORS autorise `If-None-Match` et expose `ETag`.
- [x] OpenAPI documente `Cache-Control`, `ETag` et les réponses `304`.
- [x] Aucun changement SQLite.

## Backend decision

Status: **resolved**

## Final contract

API **1.23.0**, additive. Les opérations GET publient `x-ambient-cache-control` dans OpenAPI. Les GET revalidables documentent `304` et `ETag`.

## Released in backend

Ambient Transcriber **1.32.0**, SQLite **v21 unchanged**.
