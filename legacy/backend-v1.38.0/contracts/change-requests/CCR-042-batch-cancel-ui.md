# CCR-042 — Arrêt / annulation d’un batch en cours

Status: **resolved**
Requested by: **UI**
Created: **2026-09-08**
API target: **v1.21.0**
Backend target: **v1.30.0**
Breaking requested: **no**
Priority: **P1**

## 1. UX need

L’utilisateur doit pouvoir arrêter explicitement un traitement batch déjà lancé, depuis la CLI et l’UI.

L’action doit distinguer :
- l’annulation d’un job `pending` ;
- l’arrêt demandé d’un job `running`.

## 2. Requested behavior

Ajouter une opération backend explicite d’annulation/arrêt de job batch.

Sémantique proposée :
- `pending` -> passage à `cancelled` sans démarrage du STT ;
- `running` -> demande d’arrêt coopératif du traitement en cours ;
- l’état final doit être explicite ;
- aucun résultat partiel ne doit être publié comme transcription batch complète ;
- les versions batch déjà terminées restent intactes ;
- l’arrêt d’un job ne modifie pas le scheduler global ni les autres jobs.

## 3. Proposed API

```http
POST /api/v1/batch/jobs/{job_id}/cancel
```

## 4. Proposed CLI

```bash
ambient-transcriber batch-cancel --job 123
```

## 5. UI

Surface recommandée : **Session -> Batch -> Arrêter**

Le bouton est visible pour un job `pending` ou `running`, avec confirmation pour un job en cours et rafraîchissement jusqu’à l’état terminal.

## 6. Acceptance criteria

- [ ] Un job `pending` peut être annulé.
- [ ] Un job `running` peut recevoir une demande d’arrêt.
- [ ] Aucun résultat partiel n’est présenté comme `completed`.
- [ ] Les jobs terminés restent intacts.
- [ ] L’arrêt n’affecte pas les autres jobs.
- [ ] L’action est disponible dans l’UI si la capability backend existe.
- [ ] L’état d’annulation est observable dans l’API.


## Backend decision

Resolved in Ambient Transcriber **1.30.0 / API 1.21.0 / SQLite v21**.
