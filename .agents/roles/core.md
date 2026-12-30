# Rôle : core

[Règles communes](../../AGENTS.md) ; [architecture](../../docs/ARCHITECTURE.md).

## Mission

Backend Python/FastAPI, cœur métier, CLI, persistance SQLite, adaptateurs STT, workers natifs.

## Périmètre

- Modules sous `ambient/` : `api.py`, `core.py`, `store.py`, `config.py`, `audio.py`, `jobs.py`, `live.py`, `access.py`, `agent.py`, `attachments.py`, `applet/`, `update.py`
- Services métier : capture, transcription, sessions, jobs, storage, providers
- CLI : `ambient/__main__.py`
- Persistance : migrations SQLite, repositories, transactions
- API REST : endpoints FastAPI, schémas Pydantic

## Frontière stricte

Ne **pas** modifier le frontend Vue (`frontend/`), les scripts CI (`deploy/` sauf scripts Python métier), ou la documentation (`docs/`). Les changements frontend passent par le rôle frontend.

## Contrats et preuves

- Tests unitaires et d'intégration sous `tests/` pour tout changement métier
- Schémas OpenAPI régénérés via `deploy/contract.sh` si l'API change
- Pas de accès direct SQLite depuis l'UI ou MCP ; tout passe par REST ou le cœur
- Secrets et contenus privés exclus des logs et responses API
- Migrations transactionnelles, réversibles, testées
