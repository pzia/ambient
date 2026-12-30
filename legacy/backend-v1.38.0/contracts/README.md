# Ambient Transcriber API contract — v1.29.0

Ce répertoire est conçu pour être copié tel quel dans un projet frontend indépendant.

## Source de vérité

- `openapi.yaml` : contrat OpenAPI 3.1 lisible et versionnable.
- `openapi.json` : même contrat en JSON, également servi par `GET /api/v1/openapi.json`.
- `typescript/ambient-api.ts` : types manuels de référence ; pour la production, générer les types depuis OpenAPI.
- `examples/` : exemples réalistes de payloads.

Le contrat public est uniquement sous `/api/v1`. Les routes historiques (`/sessions`, `/status`, etc.) sont de compatibilité et peuvent disparaître dans une future version majeure.

## Génération frontend suggérée

Exemples d'outils compatibles OpenAPI (à choisir dans le projet UI) : `openapi-typescript`, `orval`, `openapi-generator`.
Le backend n'impose aucun framework JS.

## Temps réel

`GET /api/v1/events` utilise Server-Sent Events. Les événements sont des **invalidation hints** : après `transcript.changed`, le frontend recharge le transcript concerné ou la vue courante. Le flux ne transporte volontairement pas le transcript complet.

## CORS

Par défaut, les origines localhost usuelles des dev servers (`5173`, `3000`) sont autorisées. La liste est configurable dans `[api].cors_origins`.


## Cache HTTP

API 1.23 documente `Cache-Control` sur les GET via `x-ambient-cache-control`. Les représentations revalidables portent `ETag` et peuvent répondre `304 Not Modified` à `If-None-Match`. Le guide détaillé `HTTP_CACHING-v1.23.0.md` est fourni dans le bundle backend et le handoff UI.

## Swagger

Une documentation Swagger UI est exposée sur `http://127.0.0.1:8766/docs`. Le renderer Swagger charge ses assets depuis un CDN ; le contrat lui-même et l'API restent locaux. Pour un environnement entièrement offline, utiliser directement `openapi.yaml` dans l'outil de documentation du projet frontend.

## Workflow d'évolution

Le handoff complet n'est plus le canal d'évolution courant. Une demande UI -> backend se formalise en CCR (`change-requests/CCR-TEMPLATE.md`). Le backend publie ensuite une Contract Release.

```bash
ambient-transcriber contract-release
```

La source de vérité après publication reste `openapi.yaml`. Contract Release courante : **1.29.0**, backend minimal **1.38.0**.

## Hébergement UI

Le contrat statique de production est documenté dans `HOSTING.md`. Il ne modifie pas la sémantique des endpoints `/api/v1`.
