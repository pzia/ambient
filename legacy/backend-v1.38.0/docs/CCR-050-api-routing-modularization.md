# CCR-050 — Modularisation du routage API

Status: **resolved**
Created: **2026-09-08**
Breaking requested: **no**
Priority: **P1**
Depends on: **CCR-048**

Objectif : remplacer progressivement `ApiApplication.dispatch()` (~1 074 lignes) par des handlers/routes par domaine tout en conservant strictement OpenAPI et la sémantique HTTP existante.

Familles proposées : sessions/transcript, speakers, STT/diarisation, batch, audio, documents/PJ, runtime/admin.

Le serveur HTTP stdlib peut être conservé ; aucun framework externe n'est requis.


## Backend decision

Status: **resolved — phase 1**

Un registre `api_routes/` extrait les familles `runtime`, `stt/diarization` et `batch`. Les routes sessions/speakers/documents restent dans le dispatcher historique pour migration progressive. Les points de monkey-patch historiques de `ambient_transcriber.api` sont préservés via `route_dependency()`. Aucun endpoint public ne change.

## Released in backend

Ambient Transcriber **1.33.0 / API 1.24.0 / SQLite v22**.
