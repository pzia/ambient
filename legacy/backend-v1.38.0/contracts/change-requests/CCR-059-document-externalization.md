# CCR-059 — Externalisation durable des documents

Statut : **Released** — backend 1.37.0.

## Besoin

Permettre de déposer automatiquement les documents produits par Ambient dans un répertoire arbitraire, indépendant du cycle de vie SQLite des sessions.

## Décision

Ajout de `[documents.export]` avec une racine, un pattern d'arborescence (`{YYYY}/{MM}/{DD}` ou `{YYYY}/{MM}`) et un pattern de nom de fichier stable. Les écritures sont atomiques et une nouvelle génération du même type remplace la précédente. La suppression d'une session ne supprime jamais les fichiers externalisés.

Types initiaux : `summary`, `conversation`, `batch_transcript`, `raw_transcript`.

## Compatibilité

Désactivé par défaut. Aucun changement d'API requis.
