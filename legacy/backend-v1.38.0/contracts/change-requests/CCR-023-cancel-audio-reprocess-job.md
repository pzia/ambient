# CCR-023 — Annulation coopérative d’un job de retraitement audio

Status: resolved  
Requested by: UI / recovery workflow  
Created: 2026-09-03  
API target: 1.13.0  
Priority: P1  
Breaking requested: no

## Need

Un retraitement depuis l’audio retenu peut être long ou avoir été lancé avec de mauvais paramètres. API 1.11.0 permet de créer et d’observer un job de retraitement, mais ne permet pas de demander son arrêt.

L’utilisateur doit pouvoir arrêter explicitement un job encore `pending` ou `running` depuis l’UI, sans tuer le daemon et sans laisser la session dans un état incohérent.

## Current contract

API 1.11.0 expose :

```http
POST /api/v1/sessions/{session_id}/audio/reprocess
GET  /api/v1/sessions/{session_id}/audio/reprocess-jobs
GET  /api/v1/audio-reprocess-jobs/{job_id}
```

Les états actuels sont `pending`, `running`, `completed`, `failed`. Aucun endpoint d’annulation n’est contracté.

## Requested capability

Mutation proposée :

```http
POST /api/v1/audio-reprocess-jobs/{job_id}/cancel
```

Aucun body n’est requis.

L’appel signifie « demander l’arrêt de ce job dès le prochain point sûr ». Il ne doit jamais arrêter brutalement le daemon, le moteur STT ou le moteur de diarisation pour les autres travaux.

### State model

Ajouter deux états observables au job :

- `cancelling` : annulation demandée, le worker termine/abandonne proprement l’unité de travail en cours ;
- `cancelled` : état terminal, aucun traitement supplémentaire ne sera lancé pour ce job.

Transitions attendues :

```text
pending -> cancelled
running -> cancelling -> cancelled
```

`completed`, `failed` et `cancelled` sont terminaux.

L’ajout de valeurs à l’enum des états doit être annoncé explicitement dans la Contract Release afin que les clients générés stricts soient régénérés.

## Proposed response

`202 Accepted` lorsque l’arrêt est demandé sur un job en cours :

```json
{
  "id": "arp_01J...",
  "session_id": 42,
  "state": "cancelling",
  "progress": 0.61,
  "cancel_requested_at": "2026-09-03T12:30:00Z",
  "cancelled_at": null
}
```

`200 OK` si le job est déjà `cancelled` : réponse idempotente avec son état courant.

## Consistency rules

L’annulation doit préserver les invariants de transcript et de provenance :

- aucun segment ne doit rester dans un état partiellement écrit ;
- un segment source ne doit jamais être superseded sans qu’un remplacement cohérent existe ;
- les transactions DB en cours doivent être terminées ou rollbackées avant `cancelled` ;
- les fichiers temporaires du job doivent être nettoyés ;
- les résultats déjà publiés avant le point d’annulation peuvent être conservés **uniquement si** le backend les considère comme des unités atomiques complètes ;
- le résultat final doit permettre à l’UI de savoir quels effets ont réellement été conservés.

Étendre le job avec des champs optionnels :

```json
{
  "cancel_requested_at": "2026-09-03T12:30:00Z",
  "cancelled_at": "2026-09-03T12:30:03Z",
  "result": {
    "created_segment_ids": [],
    "duplicate_segment_ids": [],
    "superseded_segment_ids": [],
    "updated_segment_ids": [],
    "warnings": ["job_cancelled_by_user"]
  }
}
```

La stratégie `replace` ne doit jamais laisser la session sans les segments source si l’annulation intervient entre la suppression logique et la publication du remplacement.

## Concurrency and idempotence

- deux demandes d’annulation concurrentes produisent le même résultat métier ;
- annuler un job `pending` doit empêcher son démarrage ;
- si le job devient `completed` ou `failed` avant la prise en compte de la demande, retourner `409 audio_reprocess_job_not_cancellable` avec l’état terminal dans `error.details` ;
- une demande répétée sur `cancelled` réussit de façon idempotente ;
- un job `cancelling` accepte une demande répétée sans créer une seconde opération.

## Events / observability

Les changements d’état doivent être visibles via les lectures de job existantes. Si le backend émet déjà des invalidations de jobs, elles doivent être émises pour `cancelling` puis `cancelled`; sinon le polling REST reste la source de vérité.

## Errors

- `400 invalid_job_id`
- `404 audio_reprocess_job_not_found`
- `409 audio_reprocess_job_not_cancellable`
- `409 audio_reprocess_job_cancel_conflict` si une opération concurrente empêche un arrêt sûr

Les erreurs conservent `error.code`, `error.message`, `request_id` et, si utile, `error.details.state`.

## UI acceptance

1. Un job `pending` ou `running` affiche l’action **Arrêter**.
2. Après clic, le bouton passe immédiatement à **Arrêt demandé…** et ne peut pas être double-cliqué.
3. `cancelling` est présenté comme un état transitoire, pas comme un échec.
4. `cancelled` est clairement terminal et le bouton disparaît.
5. L’UI recharge le job après l’ACK et affiche les éventuels effets conservés/warnings.
6. `completed` et `failed` n’affichent jamais l’action Arrêter.
7. Aucune action d’arrêt du daemon n’est utilisée comme substitut.

## UI compatibility

La v0.18.0 reste contractuellement sur API 1.11.0. Elle peut présenter l’absence de cette capacité dans le dialogue des jobs, mais ne doit appeler l’endpoint proposé que lorsqu’une future Contract Release le publie effectivement dans OpenAPI.


## Renumbering / resolution

The incoming request was numbered CCR-021. Contract Release 1.12.0 had already published CCR-021 for multi-model STT comparison, so this request is published as CCR-023 without changing its functional requirements. Resolved in Ambient Transcriber 1.21.0 / API 1.13.0.
