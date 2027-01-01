---
name: ambient-db
description: Migrations SQLite, repositories, transactions, schéma de base de données Ambient.
---

# Base de données Ambient

Utiliser ce skill lorsqu'une tâche modifie le schéma SQLite, les repositories ou les transactions.

## Schéma

Initialisé dans `ambient/store.py` (`init()`). Version : `user_version=1`.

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

- **user_version doit rester à 1** : l'updater (`ambient/update.py`) refuse toute version différente
- **Schéma identique après migration** : l'updater compare `sqlite_master` et n'automatise que les ajouts de tables et d'index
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
- Tests de schéma incompatible (user_version ≠ 1)
