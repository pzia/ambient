# CCR-044 — Merge : batch pending non bloquant et ré-enqueue sur la session fusionnée

Status: **resolved**  
Requested by: **User / UI**  
Created: **2026-09-08**  
API target: **v1.21.0**  
Backend target: **v1.30.0**  
Breaking requested: **no**  
Priority: **P1**

## 1. Règle de gestion

Un merge de deux sessions ne doit **pas être bloqué** uniquement parce qu’une ou les deux sessions possèdent un batch en état `pending`.

Lors de l’exécution réelle du merge :

1. tout batch `pending` attaché aux sessions sources est annulé ;
2. le merge est exécuté ;
3. un nouveau batch est automatiquement enfilé sur la session fusionnée ;
4. les batchs `completed` existants restent conservés sur les sessions sources pour audit ;
5. un batch `running` reste, lui, une opération incompatible et continue de bloquer le merge tant qu’il n’est pas arrêté/terminé.

## 2. Motivation

Un batch `pending` n’a encore produit aucun résultat actif et ne doit donc pas empêcher une correction structurelle de session.

Le conserver après merge serait incorrect, car il viserait une session source devenue historique. Il doit être annulé comme `superseded_by_merge`, puis remplacé par un batch portant sur la session résultante.

## 3. Dry-run attendu

Le dry-run du merge doit exposer explicitement les conséquences :

```json
{
  "compatible": true,
  "pending_batch_jobs_to_cancel": [
    {"session_id": 42, "job_id": 101},
    {"session_id": 43, "job_id": 102}
  ],
  "new_batch_will_be_enqueued": true
}
```

Un batch `pending` ne doit plus apparaître dans les blockers.

Un batch `running` reste un blocker explicite :

```json
{
  "compatible": false,
  "blockers": [
    {
      "kind": "batch_transcription",
      "session_id": 42,
      "job_id": 103,
      "state": "running"
    }
  ]
}
```

## 4. Exécution

Ordre logique recommandé :

- valider les préconditions du merge ;
- marquer/annuler les batchs `pending` des sources avec motif d’audit `superseded_by_merge` ;
- créer la session fusionnée ;
- finaliser l’audit source -> résultat ;
- créer exactement un nouveau batch `pending` pour la session fusionnée.

L’opération doit éviter un état observable où les batchs source sont annulés alors que le merge échoue définitivement.

## 5. UI

Dans le parcours **Regrouper**, l’UI doit présenter :

> Un batch en attente sur une session source sera annulé et remplacé par un nouveau batch sur la session fusionnée.

Aucune confirmation supplémentaire n’est requise au-delà de la confirmation du merge.

Si un batch est `running`, l’UI conserve le blocage et propose, lorsque CCR-042 est disponible, de l’arrêter avant de relancer le merge.

## 6. Acceptance criteria

- [ ] Un batch `pending` sur une session source ne bloque pas le dry-run du merge.
- [ ] Les batchs `pending` des deux sources sont annulés lors du merge.
- [ ] Le motif d’annulation est auditable (`superseded_by_merge` ou équivalent).
- [ ] Exactement un nouveau batch est enfilé sur la session fusionnée.
- [ ] Un batch `running` continue de bloquer le merge.
- [ ] Les batchs `completed` restent attachés aux sources historiques.
- [ ] Le dry-run expose les batchs pending qui seront annulés et le futur ré-enqueue.
- [ ] Aucun état partiel incohérent n’est observable en cas d’échec du merge.


## Backend decision

Resolved in Ambient Transcriber **1.30.0 / API 1.21.0 / SQLite v21**.
