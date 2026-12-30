# CCR-049 — Modularisation de la persistance SQLite

Status: **resolved**
Created: **2026-09-08**
Breaking requested: **no**
Priority: **P1**
Depends on: **CCR-048**

Objectif : réduire le hotspot `storage.py` (4 326 lignes, importé par 28 modules) sans modifier SQLite v21 ni les contrats publics.

Découpage cible :
- `persistence/db.py` ;
- `persistence/schema.py` ;
- `persistence/migrations/` ;
- repositories sessions/jobs/speakers/batch/audio/documents/runtime.

`storage.py` reste temporairement une façade de compatibilité réexportant les fonctions historiques.

Les modules métier ne doivent plus ouvrir directement `connection()` à terme ; les transactions multi-domaines passent par une unité de travail/repository explicite.


## Backend decision

Status: **resolved — phase 1**

Le schéma, les migrations et les primitives de connexion ont été extraits vers `ambient_transcriber.persistence.schema` et `ambient_transcriber.persistence.db`. `storage.py` reste la façade de compatibilité et passe d’environ 4 326 à moins de 3 500 lignes. Les repositories métier seront poursuivis par les CCR suivants sans casser les imports historiques.

## Released in backend

Ambient Transcriber **1.33.0 / API 1.24.0 / SQLite v22**.
