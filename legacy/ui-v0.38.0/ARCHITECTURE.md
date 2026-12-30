# Architecture — Ambient Transcriber UI v0.35.0

## Baseline

- UI : **0.35.0**
- API minimum : **1.26.0**
- Backend minimum : **1.35.0**
- SQLite backend : **v23**
- Catalogue embarqué : **106 opérations OpenAPI**
- Runtime : navigateur moderne, ES modules, HTML/CSS/JS statiques
- Outillage : Node >= 18 et Python >= 3.9, sans dépendance npm tierce

## 1. Sources de vérité

Les artefacts ont des responsabilités différentes et ne doivent plus être confondus.

```text
Contract Release backend
        │
        ├── contracts/current/openapi.yaml        ← HTTP normatif
        ├── contracts/current/change-requests/    ← décisions CCR publiées
        │
        └── handoff/current/                      ← guide frontend, non normatif
                         │
                         └── src/ + tests/         ← implémentation UI
```

Le build lit `contracts/current/openapi.json|yaml`. Il ne lit jamais le handoff pour décider quelles routes existent.

`CCR_BACKLOG.md` décrit la couverture frontend des CCR publiées ; `BACKLOG.md` contient les travaux UI réellement ouverts.

## 2. Runtime

### `src/app.js`

Coordinateur, pas couche métier :

- bootstrap et compatibilité API ;
- routeur History API ;
- shell/navigation ;
- chargement progressif des ressources de page Session (chemin critique + onglets différés) ;
- orchestration des features Session ;
- coordination SSE et invalidations REST ;
- cycle de vie global des previews/interactions.

La règle de maintenance reste : **ne pas remettre un nouveau domaine métier dans `app.js`** si une feature peut en être propriétaire.

### `src/api.js`

Unique façade REST applicative. Les features appellent `api.*` et ne construisent pas de `fetch()` direct.

Les URLs restent relatives à `/api/v1` afin que le serveur local/proxy reste l'unique point de routage réseau.

### `src/capabilities.js`

Les fonctions optionnelles sont activées avec la présence de l'opération dans le catalogue OpenAPI généré :

```text
OpenAPI → generate-contracts → API_CATALOG → has(method, path) → UI
```

Une feature n'invente jamais un endpoint pour satisfaire un CCR backend/CLI-only.

### `src/state.js`

État transversal minimal : santé/runtime, statut SSE, invalidations, interactions en cours et timers qui doivent survivre au rendu d'une feature.

## 3. Features

### Session

- `session-transcript.js` — transcript, identité speaker, split/rematch/réaffectation, historique/undo, mutations optimistes.
- `session-processing.js` — archives audio, preview protégée, rétention, retraitement, comparaison STT et continuation.
- `session-documents.js` — pièces jointes, documents LLM, documents `batch_transcript`.
- `session-batch.js` — enqueue/versioning batch, Run now, annulation coopérative, retraitement explicite, reprise après restart (CCR-054), progression/ETA backend (CCR-055), comparaison et promotion.
- `session-structure.js` — CCR-038 : dry-run, split/merge backend et historique structurel.

`bindSession()` ne doit être qu'un orchestrateur de ces bindings.

### Autres domaines

- `speakers.js` — profils globaux, doublons, reconnaissance, opérations speaker.
- `search.js` — recherche plein texte.
- `status.js` — projection lisible des diagnostics et métriques, avec chargement par sous-onglet.
- `admin.js` — outils administratifs, explorateur API, console SSE.

## 4. STT sélectionnable et Batch — API 1.19

Le batch reste un sous-système distinct du transcript live tant qu'une promotion explicite n'a pas été exécutée.

### Supervision

`Status → STT` utilise uniquement les trois opérations CCR-036 :
- `GET /api/v1/stt` pour l'état Live/Batch et `restart_required` ;
- `GET /api/v1/stt/models` pour le catalogue sélectionnable ;
- `PATCH /api/v1/stt` avec uniquement `scope` + `model_id`.

`Status → Batch` utilise uniquement `GET /api/v1/batch/status` pour :

- `enabled`, `timezone` et `schedule.active_mode` ;
- `schedule.guarded_windows`, `schedule.unrestricted_windows` et `schedule.block_reason` ;
- pression live et compteurs batch ;
- STT batch effectif ;
- jobs récents avec progression CCR-055 lorsque disponible.

**Filtrage URL v0.35** : la liste des jobs récents est multi-sélectionnable par état, avec `pending + running` par défaut. `batch_status` est relu à chaque rendu de `Status → Batch` et mis à jour avec `history.replaceState()` ; le filtre ne change pas la source REST et n’introduit pas de requête supplémentaire.
- jobs récents ;
- `config_source` et son indicateur `stale`.

L'ordre des fenêtres reçu n'est jamais réécrit côté UI.

API 1.25 contracte désormais la progression par job via CCR-055. L’UI n’affiche une barre que si `progress != null`, masque l’ETA si `eta_seconds == null` et ne calcule aucune estimation locale.

### Session batch

`session-batch.js` applique la séquence :

```text
completed batch
   ├── GET comparison
   └── POST promote {dry_run:true}
               │
               ├── confirmation utilisateur
               │
               └── POST promote {dry_run:false}
                         └── refresh session + transcript
```

La suppression via `DELETE /batch-transcriptions/{id}` n'est proposée que pour un job `pending`.

Lorsqu'un job `pending/running` change d'état, le polling déclenche un refresh REST complet de la Session. Cela récupère notamment un titre calculé côté backend après completion.



## 4.1 Pagination secondaire — API 1.22 / v0.34

Les collections `limit + offset + page` de cardinalité croissante sont chargées par pages : Documents, pièces jointes, historique batch Session, opérations structurelles et audit speaker global. Les lignes sont appendées et leurs bindings sont réappliqués de façon idempotente. Le transcript conserve son mécanisme distinct par curseur opaque.

## 4.2 API 1.26 — état Capture durable et Vosk

CCR-056 ne change pas la forme HTTP de `/capture/state`. Le bootstrap charge l’état backend avant le rendu du shell ; `false` reste une valeur métier valide et n’est jamais remplacé par un défaut frontend.

CCR-057 étend les enums STT avec `local_vosk`. `status.js` centralise le libellé **Vosk** et les vues STT continuent de se fonder sur les propriétés contractuelles `configured`, `available`, `ready`, `selectable` et `scopes`. Aucun module Vosk spécifique n’est introduit.

## 5. Batch Run now, annulation et Capture — API 1.21

### CCR-041 / CCR-042 / CCR-043

`session-batch.js` garde les opérations batch sous responsabilité backend :

```text
session closed + audio
  ├── enqueue/retraiter explicite
  ├── run-now {session_id, force_new_version}
  │       └── job.run_now + bypassed_guards (audit)
  └── cancel job
          ├── pending → cancelled
          └── running → cancelling → cancelled
```

Le frontend ne modifie jamais les fenêtres pour produire un Run now. Une version `completed` rend le retraitement explicite : un changement de sélection STT n'est pas interprété comme une demande de retraitement.

### CCR-044

Le dry-run de merge peut annoncer des `pending_batch_jobs_to_cancel` sans rendre le merge incompatible. Les jobs `running|cancelling` restent des blockers backend. L'UI peut demander leur annulation, mais doit ensuite **relancer le dry-run** avant toute confirmation de merge.

### CCR-045

`GET|PATCH /api/v1/capture/state` remplace toute déduction UI de la préférence Live :

- `recording_enabled` = volonté de capturer l'audio ;
- `live_transcription_preference` = préférence persistée de transcription ;
- `live_transcription_active` = état effectif calculé, jamais une préférence.

Chaque toggle envoie un PATCH partiel contenant **un seul champ**.

## 6. Édition structurelle et reset speaker — API 1.20

### CCR-038

`session-structure.js` est propriétaire des parcours structurants. Le frontend choisit une frontière ou une seconde session, mais **ne transforme jamais les données localement**.

```text
intention utilisateur
  → POST dry_run:true
  → rendu impact/warnings
  → confirmation
  → POST dry_run:false
  → navigation vers la session résultante
```

Les sessions sources marquées `superseded_by_operation_id` restent accessibles et sont traitées comme historiques. L’audit global utilise `GET /session-structure-operations`.

### CCR-039

`Interlocuteurs → Maintenance` sépare deux scopes :

- `acoustic` : conserve profils/noms/affectations humaines et avance la génération d’apprentissage ;
- `full` : inclut le reset acoustique puis retire les identités/affectations actives.

Le reindex neural n’est jamais présenté comme équivalent d’un reset. Les anciennes preuves restent auditables mais deviennent inéligibles au reindex standard après changement de génération.

## 7. SSE et REST

SSE reste un mécanisme d'**invalidation** ; REST reste la source de vérité.

Les refresh peuvent être différés ou coalescés pendant les interactions sensibles afin de préserver :

- saisie utilisateur ;
- scroll du transcript ;
- preview audio ;
- dialogues de correction ;
- mutations optimistes speaker.

Les événements SSE acquittant une mutation locale récente peuvent être brièvement absorbés pour éviter un rendu redondant.

## 8. Sécurité et UX

- HTML dynamique échappé via `esc()` sauf contenu explicitement maîtrisé.
- Mutations destructives/structurantes confirmées.
- Retraitement audio : dry-run avant exécution.
- Promotion batch : dry-run avant confirmation et exécution.
- Preview audio : lease backend et gate anti-réingestion ; pas de capture micro navigateur.
- Status : projection structurée, jamais dump JSON brut.

## 9. Outillage

### Build

`npm run build` :

1. génère les métadonnées UI ;
2. génère le catalogue OpenAPI ;
3. fingerprint les assets par SHA-256 ;
4. produit `dist/` et ses manifests reproductibles.

### Contrat backend

`scripts/update_contract_release.py` valide/importe une Contract Release, archive la version, bascule atomiquement `contracts/current/` puis régénère le catalogue.

### Handoff frontend

`scripts/update_ui_handoff.py` vérifie que le handoff correspond à l'API active, l'archive et remplace `handoff/current/`. Il ne modifie pas le contrat.

`scripts/update_handoff.py` est conservé uniquement pour l'ancien format bootstrap.

### Packaging / upgrade

Les scripts Python partagent la validation/extraction ZIP sûre via `scripts/project_utils.py`. Les packages projet excluent secrets, fichiers locaux, caches et dépendances générées.

## 9. Prochains axes de maintenance

- extraire le chargement/normalisation des ressources de `renderSession()` ;
- isoler davantage la coordination SSE ;
- augmenter les tests runtime/DOM autour des factories ;
- conserver la progression batch comme donnée backend (CCR-055) et ne jamais dériver localement une ETA ou un faux 100 %.
