# CCR-048 — Garde-fous de maintenabilité et architecture

Status: **resolved**
Created: **2026-09-08**
Breaking requested: **no**
Priority: **P1**

Objectif : poser le filet de sécurité avant les extractions structurelles.

Livrables :
- configuration de lint/format en dépendances de développement uniquement ;
- test d'architecture interdisant de nouveaux accès SQLite directs hors couche persistance ;
- baseline de complexité/taille des hotspots ;
- politique d'exception : `except Exception` autorisé uniquement aux frontières de résilience documentées ;
- CI/smoke conservant tous les tests existants.

Aucun changement de contrat API/CLI/SQLite.


## Backend decision

Status: **resolved**

Livré en 1.33.0 : dépendance dev `ruff`, cibles Makefile `lint`/`architecture`, tests AST de frontières SQLite, plafonds de hotspots et baseline des exceptions larges. Aucun changement API/CLI.

## Released in backend

Ambient Transcriber **1.33.0 / API 1.24.0 / SQLite v22**. Le passage v22 est requis par CCR-054, pas par ce CCR.
