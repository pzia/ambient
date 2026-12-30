# CCR-013 — Quota et consommation des providers externes

Status: resolved  
Requested by: UI / Status convergence  
Created: 2026-08-29  
API target: 1.11.0  
Backend target: 1.18.0  
Breaking requested: no  
Priority: P1

## UX need

La vue `Status` doit permettre de comprendre immédiatement si une dégradation STT/LLM vient d'un quota provider, sans interpréter un objet `provider_block` opaque ni consulter un portail externe.

## Current limitation

API 1.8.0 expose `provider_block` et `provider_network_route`, mais ne contracte pas la consommation, la limite, le restant ni la date de reset d'un quota provider.

## Requested capability

Exposer une vue normalisée, en lecture seule, par provider/capacité lorsque l'information est disponible :

- provider et service/capacité (`stt`, `llm`, etc.) ;
- période de quota ;
- `used`, `limit`, `remaining` et unité ;
- `resets_at` si connu ;
- état `ok | warning | exhausted | unknown` ;
- provenance de l'information et fraîcheur ;
- absence explicite d'une métrique plutôt qu'une valeur inventée.

## Proposed contract shape

Option A : enrichir `GET /api/v1/status` avec `provider_quotas`.

Option B, préférable pour isoler la responsabilité :

```http
GET /api/v1/provider-quotas
```

La réponse doit rester utile quand un provider ne publie pas de quota exploitable : `status=unknown` et champs numériques `null`.

## Safety / acceptance

- aucune clé API ou secret ne doit être exposé ;
- l'UI ne doit jamais extrapoler un quota absent ;
- un quota épuisé doit pouvoir être corrélé à `provider_block` ;
- l'endpoint est strictement en lecture.


## Resolution 1.18.0

Implémenté dans Ambient Transcriber 1.18.0 / API 1.11.0. Voir les release notes du contrat 1.11.0 pour les routes finales.
