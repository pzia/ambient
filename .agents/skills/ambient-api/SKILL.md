---
name: ambient-api
description: Conception d'endpoints REST FastAPI, schémas Pydantic, contrats OpenAPI et client TypeScript.
---

# API Ambient

Utiliser ce skill lorsqu'une tâche ajoute ou modifie des endpoints REST, des schémas Pydantic ou le contrat OpenAPI.

## Principes

- Endpoints sous `/api/v1/` dans `ambient/api.py`
- Schémas Pydantic pour les modèles de requête/réponse
- Authentification via `ambient/access.py` (token principal, reader token, clients MCP)
- Guard middleware : Host/Origin check, autorisation, headers de sécurité
- OpenAPI généré automatiquement, client TS généré via `openapi-typescript`

## Contrats

- Régénérer `contracts/openapi.json` et `frontend/schema.ts` via `deploy/contract.sh`
- Vérifier la compatibilité sémantique avec `deploy/compare_contract.py`
- Pas de changement incompatible sans ADR et approbation explicite
- Erreurs structurées, codes HTTP appropri es (400, 401, 403, 404, 409, 422, 413, 415)

## Endpoints existants

- `/status`, `/settings`, `/devices` : configuration et diagnostic
- `/sessions` : CRUD sessions, transcript, operations, events (SSE)
- `/capture/record`, `/capture/live` : toggles indépendants
- `/jobs/{jid}/{action}` : cancel/retry jobs
- `/attachments` : upload, list, get, delete pièces jointes
- `/provider-key`, `/sessions/{sid}/stt/{aid}` : providers distants (consentement requis)

## Sécurité

- Loopback uniquement (127.0.0.1:8765)
- Host/Origin check obligatoire
- Token Bearer required pour toutes les requêtes API
- Reader token (MCP) : lecture seule sur paths spécifiques
- Clients MCP : tokens individuels, révocables
