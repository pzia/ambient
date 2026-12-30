# Frontend handoff — API 1.24.0 / backend 1.33.0

SQLite : **v22** (migration automatique depuis v21).

## Changement UI utile

Les objets `BatchTranscription` ajoutent :

- `logical_key` ;
- `recovered_after_restart` ;
- `recovery_count` ;
- `recovered_at`.

Lorsqu’un batch récupéré après restart revient en `pending` puis `running`, l’IHM doit le présenter comme **le même traitement repris**, et non comme une nouvelle version batch. Un libellé temporaire « Reprise après redémarrage » peut être affiché quand `recovered_after_restart` est vrai.

Aucune route existante ne change. Les optimisations internes CCR-048/049/050 ne nécessitent pas d’adaptation frontend.
