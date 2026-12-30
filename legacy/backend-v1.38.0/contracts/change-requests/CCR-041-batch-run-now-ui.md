# CCR-041 — Exécution batch ponctuelle immédiate (« Run now »)

Status: **resolved**  
Requested by: **UI**  
Created: **2026-09-08**  
API target: **v1.21.0**  
Backend target: **v1.30.0**  
Breaking requested: **no**  
Priority: **P1**

## 1. UX need

L’utilisateur doit pouvoir lancer explicitement un traitement batch **immédiatement**, sans modifier temporairement `config.toml`, même lorsque :

- la plage batch courante est fermée ;
- le mode courant est `guarded` ;
- une session live est ouverte ;
- la queue de traitement prioritaire n’est pas idle.

L’action doit être **ponctuelle** et ne doit pas modifier les règles de planification des autres jobs batch.

## 2. Current limitation

Aujourd’hui :

```bash
ambient-transcriber batch-enqueue --session <id> --force
```

ne force pas l’exécution immédiate. `--force` signifie uniquement qu’une nouvelle version batch peut être créée malgré l’idempotence existante.

Le worker continue de respecter :

- `guarded_windows` / `unrestricted_windows` ;
- `pause_when_live_session_open` ;
- `require_idle_processing_queue`.

Pour exécuter immédiatement, l’utilisateur doit actuellement modifier les fenêtres batch, redémarrer les services, puis restaurer la configuration. Ce parcours est inadapté à l’UI et risque de laisser une configuration temporaire active.

## 3. Decision requested

Ajouter une opération backend explicite de type **Run now** pour un job/session batch.

Cette opération doit :

1. être additive et capability-gated ;
2. ne pas modifier `config.toml` ;
3. ne s’appliquer qu’au job demandé ;
4. bypasser explicitement les contraintes de scheduling demandées ;
5. conserver toutes les autres règles de sécurité et d’intégrité batch ;
6. être observable et auditée ;
7. ne pas réutiliser l’option `force` existante avec une nouvelle sémantique ambiguë.

## 4. Semantics

### 4.1 Bypass ponctuel

Pour le job explicitement lancé, `run_now` peut ignorer :

- fermeture de la fenêtre batch ;
- `pause_when_live_session_open` ;
- `require_idle_processing_queue`.

En revanche, restent applicables :

- `batch.enabled = true` ;
- session fermée ;
- audio/source disponible ;
- absence de mutation incompatible ;
- règles de retries ;
- limites de concurrence STT ;
- intégrité SQLite ;
- politique de rétention ;
- règles d’idempotence sauf demande distincte de nouvelle version.

### 4.2 Pas de mutation globale

`run_now` ne doit pas :

- transformer une fenêtre `guarded` en `unrestricted` ;
- modifier les fenêtres configurées ;
- changer les garde-fous des autres jobs ;
- persister un état « unrestricted » global.

## 5. Proposed API contract

### 5.1 Lancer immédiatement une session

```http
POST /api/v1/batch/run-now
Content-Type: application/json
```

```json
{
  "session_id": 42,
  "force_new_version": false
}
```

Réponse proposée :

```json
{
  "session_id": 42,
  "job_id": 123,
  "accepted": true,
  "run_now": true,
  "force_new_version": false,
  "bypassed_guards": [
    "schedule_window",
    "live_session_open",
    "processing_queue_busy"
  ],
  "state": "pending"
}
```

Le backend peut choisir un endpoint centré job plutôt que session si cela correspond mieux au modèle interne, mais la sémantique observable doit rester la même.

### 5.2 État / audit

Le statut d’un job lancé ainsi doit exposer au minimum :

```json
{
  "run_now": true,
  "bypassed_guards": [
    "schedule_window",
    "live_session_open",
    "processing_queue_busy"
  ],
  "requested_at": "2026-09-08T10:15:00+02:00"
}
```

Cela permet à l’UI de distinguer une exécution normale d’une exécution forcée ponctuellement.

## 6. Proposed CLI

Nouvelle commande explicite :

```bash
ambient-transcriber batch-run-now --session 42
```

Option séparée pour demander une nouvelle version :

```bash
ambient-transcriber batch-run-now --session 42 --force-new-version
```

Éviter :

```bash
ambient-transcriber batch-enqueue --force
```

pour cette nouvelle sémantique, car `--force` signifie déjà autre chose.

## 7. UX expectations

Surface recommandée :

**Session → Batch → Lancer maintenant**

Comportement UI :

1. afficher l’état courant du scheduler (`closed`, `guarded`, `unrestricted`) ;
2. si le job serait normalement bloqué, expliquer brièvement pourquoi ;
3. proposer **Lancer maintenant** ;
4. afficher une confirmation explicite du bypass ponctuel ;
5. ne jamais modifier la configuration batch globale ;
6. afficher un badge ou libellé **Exécution forcée** sur le job ;
7. rafraîchir automatiquement le statut du job.

Exemple de confirmation :

> Ce traitement sera lancé immédiatement et ignorera ponctuellement la fenêtre batch et les garde-fous d’activité. Les autres jobs conserveront leur planification normale.

## 8. Expected errors proposed

```text
400 invalid_batch_run_now_request
404 session_not_found
409 session_not_closed
409 batch_disabled
409 batch_job_conflict
409 batch_source_unavailable
409 batch_capacity_unavailable
```

Un refus ne doit modifier ni la configuration ni l’état des autres jobs.

## 9. Acceptance criteria

- [ ] Une session fermée peut être lancée immédiatement hors fenêtre batch.
- [ ] Le job peut être lancé malgré `live_session_open`.
- [ ] Le job peut être lancé malgré `processing_queue_busy`.
- [ ] Aucun changement n’est écrit dans `config.toml`.
- [ ] Les autres jobs continuent de suivre les règles normales.
- [ ] `--force` historique conserve sa sémantique d’idempotence/version.
- [ ] Le job forcé est identifiable dans l’API et l’UI.
- [ ] L’action est disponible uniquement si la capability backend existe.
- [ ] Une erreur ne laisse aucun état de scheduling global modifié.
- [ ] Les limites de concurrence et règles d’intégrité restent appliquées.

## 10. Compatibility

Évolution additive. Une UI 1.20 continue de fonctionner sans cette capacité.

L’UI compatible doit masquer l’action **Lancer maintenant** si la route/capability n’est pas publiée par le backend.


## Backend decision

Resolved in Ambient Transcriber **1.30.0 / API 1.21.0 / SQLite v21**.
