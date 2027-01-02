---
name: ambient-db
description: Migrations SQLite, repositories, transactions, schéma de base de données Ambient.
---

# Base de données Ambient

Utiliser ce skill lorsqu'une tâche modifie le schéma SQLite, les repositories ou les transactions.

## Schéma

Initialisé dans `ambient/store.py` (`init()`). Version : `user_version=2` (#186, `jobs.created`).

Tables principales :
- `config` : settings JSON (record, live, sources, profiles, etc.)
- `sessions` : conversations (id, title, body, rev, pin, active, created)
- `search` : FTS5 virtual table sur le body des sessions
- `ops` : journal des opérations d'édition (sid, rev, origin, payload, oid)
- `assets` : pistes audio (id, sid, source, start, ms, sha, volume, done)
- `jobs` : queue de travaux persistants (asset, profile, state, tries, due, result)
- `runtime` : état d'exécution (clé/valeur JSON) — utilisé pour clients MCP, attachments
- `documents` : documents générés (sid, rev, kind, source, value)
- `speakers` : profils locuteurs (alias, name)
- `workers` : heartbeats et retries (#122), DDL centralisé dans `WORKERS_DDL`

## Contraintes critiques

- **Versions de schéma gérées par l'updater** (`ambient/update.py`) : migration de version via `store.migrate_to_current` (ex. v1 → v2, #186) puis ajouts additifs de tables/index (#142), transactionnels avec snapshot avant écriture ; toute version plus récente que le binaire est refusée
- **Schéma identique après migration** : l'updater compare `sqlite_master` (texte normalisé, `ALTER TABLE` réécrit le DDL) et n'automatise que les migrations de version connues et les ajouts de tables et d'index, y compris après un bump de version
- Réutiliser `WORKERS_DDL` pour `workers`, ne pas dupliquer son DDL dans un module métier
- Toute modification, suppression, vue, trigger ou table virtuelle nouvelle reste refusée sans migration explicite
- Pour ajouter des données sans changer le schéma : utiliser la table `runtime` en JSON
- Migrations transactionnelles, rétrocompatibles, testées ; snapshot avant écriture
- Connexions avec WAL, foreign keys, transactions courtes

## Repositories

Pas de repository monolithique. Séparer par domaine dans les modules métier (`core.py`, `store.py`, etc.).

## Tests

- Tests de migration avec fixtures SQLite
- Tests de transaction et concurrence
- Tests de schéma incompatible (version plus récente que le binaire refusée)
