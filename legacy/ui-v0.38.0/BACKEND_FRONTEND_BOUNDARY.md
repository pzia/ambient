# Frontière backend / frontend — UI 0.38.0

Baseline : UI **0.38.0**, API **1.29.0**, backend minimum **1.38.0**, SQLite **v25**.

## Sources et autorité

| Source | Autorité | Usage UI |
|---|---|---|
| `contracts/current/openapi.yaml` | Norme HTTP | routes, méthodes, schémas, capability gating |
| `contracts/current/change-requests/` | Décisions backend/métier | invariants et non-objectifs |
| `handoff/current/` | Guide d’intégration versionné importé | parcours UX, libellés, erreurs attendues |
| `docs/backend/FRONTEND_HANDOFF-v1.21.0.md` | Handoff 1.21 fourni séparément | guide d'intégration, non normatif |
| `CCR_BACKLOG.md` | Projet UI | couverture effective des CCR |
| `BACKLOG.md` | Projet UI | travaux encore ouverts |

Le build ne consomme jamais le handoff pour décider qu’un endpoint existe. Pour v1.21, le ZIP de Contract Release officiel est la source de vérité ; le handoff Markdown fourni séparément est archivé comme documentation.

## API 1.29 — responsabilités

| CCR | Backend 1.38 | Frontend 0.38 |
|---|---|---|
| CCR-063 — documents post-batch | réconcilie et planifie conversation/résumé manquants après transcript exploitable | affiche les jobs automatiques et laisse apparaître les documents finalisés |
| CCR-064 — jobs documentaires | persiste, déduplique, retry et reprend les jobs ; POST retourne 202 | affiche immédiatement le job, poll son état et ne bloque pas sur le LLM |
| CCR-065 — checkpoints batch | supprime les checkpoints temporaires au commit final | aucune logique ni donnée de checkpoint côté UI |

Les deux demandes batch encore ouvertes (inhibition après arrêt jusqu’à la prochaine plage unrestricted, et réutilisation/découpage du batch lors d’un split) restent backend/contrat : aucun comportement local n’est simulé.

## API 1.28 — responsabilités

| CCR | Backend 1.36 | Frontend 0.36 |
|---|---|---|
| CCR-058 — export Markdown brut | sérialise le transcript visible en `text/markdown`, timestamps optionnels, sans LLM ni document | expose Exporter → Markdown brut, télécharge le fichier et rend les erreurs API dans l’UI |
| Robustesse provider Documents | fait hériter un `documents.provider` vide de `refinement.provider` | aucun changement de payload ni de sélecteur provider |

Le backlog speaker sans cluster est une correction frontend fondée sur l’opération déjà publiée `speaker-segment-reassignments`; elle n’ajoute aucun contrat backend. API 1.28 contient **107 opérations**.

## API 1.26 — responsabilités

| CCR | Backend 1.35 | Frontend 0.35 |
|---|---|---|
| CCR-056 — persistance Record/Live | restaure durablement `recording_enabled` et `live_transcription_preference` avant ouverture des captures | relit `/capture/state`, ne force aucune valeur au restart et affiche l’état réellement restauré |
| CCR-057 — Vosk | ajoute `local_vosk` aux catalogues/sélections STT existants | affiche « Vosk » et réutilise le parcours `model_id` selon `configured/selectable`; aucun écran dédié |

Le handoff 1.26 est un guide d’intégration. `contracts/current/openapi.yaml` reste la seule autorité pour les enums, schémas et opérations HTTP. API 1.26 conserve **106 opérations**.

### État UI bookmarkable

Le filtre `Status → Batch` est un état purement frontend et est encodé dans `batch_status`. Ce paramètre n’est jamais envoyé au backend comme filtre de `/batch/status`; il sert uniquement à restaurer la projection locale après F5 ou partage d’URL.

## API 1.21 — responsabilités

| CCR | Backend 1.30 | Frontend 0.30 |
|---|---|---|
| CCR-040 — benchmark API | exécute benchmark reproductible CLI/in-process | aucun faux écran HTTP ; documentation seulement |
| CCR-041 — Run now | crée un job ponctuel et trace `run_now` / `bypassed_guards` | propose « Lancer maintenant », explique les garde-fous contournés, ne modifie jamais les fenêtres |
| CCR-042 — cancel batch | pending→cancelled ; running→cancelling puis cancelled entre deux tranches | propose Annuler/Arrêter, poll l'état intermédiaire, ne présente jamais `cancelled` comme `completed` |
| CCR-043 — reprocess explicite | n'auto-réenfile pas les sessions ayant déjà un batch completed par défaut | changement STT ≠ retraitement ; expose une action **Retraiter** explicite |
| CCR-044 — merge + batch | annule les pending sources, bloque running/cancelling, peut ré-enfiler le résultat | montre les conséquences du dry-run ; propose l'arrêt des blockers puis nouveau dry-run |
| CCR-045 — Record / Live | persiste `recording_enabled` et `live_transcription_preference`, calcule `live_transcription_active` | deux contrôles indépendants, PATCH partiel, préférence Live jamais déduite de l'activité effective |

## Invariants

- **Run now est local au job** : l'UI ne modifie ni `guarded_windows`, ni `unrestricted_windows` pour accélérer un batch.
- Un job `cancelled` ne possède pas de résultat exploitable même si un vieux `document_id` est présent dans un payload inattendu.
- Un changement de modèle STT Live/Batch ne signifie jamais « retraiter toutes les sessions déjà batchées ».
- Pour un merge, les batchs `pending` sont une conséquence annoncée par le dry-run, pas une incompatibilité ; `running`/`cancelling` restent blockers backend.
- `/api/v1/capture/state` est l'autorité Record/Live. `live_transcription_active=false` lorsque Record est OFF ne doit pas effacer une préférence Live ON.
- Le frontend ne déplace jamais segments/audio pour split/merge et ne simule jamais un reset speaker avec prune/reindex.

## Capacités antérieures toujours garanties

- CCR-038/039 restent intégrées avec dry-run obligatoire.
- Le frontend n'envoie jamais de chemin de modèle STT local ; il utilise uniquement les `model_id` contractuels.
- En mode batch `unrestricted`, la pression live/queue ne doit pas afficher un faux blocage.

## Invariants historiques conservés explicitement

- **CCR-032** et **CCR-034** restent **backend/CLI-only** : leur résolution backend n'autorise pas l'UI à inventer une route HTTP.
- En mode `unrestricted`, la pression live/queue est ignorée par le backend ; l'UI **ne doit donc pas afficher un faux blocage**.
- Le **frontend ne déplace jamais des segments entre sessions** et ne manipule pas les archives audio lors d'un split/merge ; il délègue la mutation au backend.
- `scope=acoustic` **conserve les identités humaines** ; `scope=full` reste la variante explicitement destructive.
