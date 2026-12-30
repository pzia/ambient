# Ambient Transcriber UI v0.38.0

Interface web statique locale pour Ambient Transcriber.

Baseline courante : **API 1.29.0**, backend minimum **1.38.0**, SQLite **v25**, catalogue OpenAPI **109 opérations**.

## Ce que porte v0.38.0

Cette release consomme la **Contract Release API 1.29 / backend 1.38** et le handoff frontend correspondant.

### Documents LLM asynchrones

- `POST /sessions/{id}/documents` est traité comme une planification HTTP 202, pas comme un document immédiatement généré.
- La carte Documents affiche la file persistante `pending | running | retry_wait | completed | failed | cancelled`, les tentatives, erreurs et prochain retry.
- L’UI poll `GET /sessions/{id}/document-jobs` et rafraîchit les documents lorsque l’état change.
- Les jobs créés automatiquement après un batch sont identifiés comme **post-batch** ; conversation et résumé peuvent apparaître sans clic utilisateur.
- Les réponses `deduplicated` et `reused` sont rendues sans inventer une nouvelle génération.

### Correctif fiche interlocuteur

- `relativeTimestamp` est désormais injecté explicitement dans la feature Interlocuteurs, supprimant le `ReferenceError` signalé par le handoff 1.29.

### Acquis conservés

- Export Markdown brut également visible depuis la carte Documents.
- Split de session accéléré par réglette, saisie `HH:MM:SS`, pas ±1/5/15 min et frontières proches.
- Documents batch **Brut / Nettoyé** et suivi du cleanup LLM séparé du STT.

## Ce que portait v0.37.1

Cette release consommait la **Contract Release API 1.28 / backend 1.37**.

### Attribution speaker sans cluster

- Un passage sans `speaker_cluster` n’est plus figé sur « Interlocuteur non identifié ».
- Dès que des `segment_ids` existent et que `speaker-segment-reassignments` est publié, le libellé devient actionnable et ouvre l’attribution ciblée à un profil confirmé.
- L’UI envoie uniquement `segment_ids` + `target_profile_id`; elle ne fabrique pas de cluster source.
- La désolidarisation reste réservée aux passages qui possèdent déjà un cluster local.

### API 1.28 — CCR-058, export Markdown brut

- La vue Session ajoute **Exporter → Markdown brut** via `GET /api/v1/sessions/{session_id}/transcript.md`.
- Les timestamps relatifs sont inclus par défaut et peuvent être désactivés (`timestamps=false`).
- L’export n’appelle aucun LLM et ne crée aucun `SessionDocument`.
- Les erreurs `empty_transcript`, `session_not_found` et `invalid_query` restent dans l’UI au lieu de naviguer vers une réponse brute.

### Backend 1.36

Le correctif de fallback `documents.provider -> refinement.provider` ne change aucun payload frontend : les actions Résumé/Conversation existantes sont conservées telles quelles.

## Ce que portait v0.35.0

Cette release consomme la **Contract Release API 1.26 / backend 1.35** et le handoff frontend correspondant. Le contrat reste à **106 opérations** : aucune route n’est ajoutée.

### Persistance URL du filtre Batch

- `Status → Batch` lit désormais `batch_status` depuis l’URL et en fait la source de restauration du filtre.
- Sans paramètre, le défaut reste **pending + running** : `/status?view=batch`.
- Les sélections spécifiques utilisent par exemple `/status?view=batch&batch_status=running,failed`; `all` et `none` sont supportés.
- Un changement de filtre met l’URL à jour avec `history.replaceState()` : F5 et copier/coller reproduisent la même vue sans polluer l’historique.
- Le lien vers l’onglet Batch conserve le filtre courant durant la navigation interne de la SPA.

### API 1.26 — CCR-056 / CCR-057

- **CCR-056** : aucun schéma `capture/state` ne change. L’UI continue d’utiliser `GET|PATCH /api/v1/capture/state` comme autorité et considère désormais explicitement Record/Live comme des intentions restaurées après restart ; elle ne force jamais Record ON au démarrage.
- **CCR-057** : `local_vosk` est reconnu comme backend STT local et présenté sous le nom **Vosk**. Les profils Vosk publiés par `GET /api/v1/stt/models` suivent le parcours Live/Batch existant selon `configured`, `ready` et `selectable`. Aucun écran Vosk spécifique ni endpoint supplémentaire n’est inventé.

## Acquis v0.34.x

La release précédente consomme **API 1.25 / CCR-055** et a intégré progression batch backend, filtre multi-statut, pagination secondaire, tests de wiring renforcés et alignement Visual Kit.

### Progression batch — API 1.25 / CCR-055

- Barre uniquement lorsque `progress` est publié ; aucune progression locale synthétique.
- Secondes traitées/restantes, chunks, RTF et temps de calcul affichés quand présents.
- ETA affichée uniquement lorsque `eta_seconds != null`.
- `failed` / `cancelled` gardent leur dernière progression connue, jamais 100 % forcé.
- Une reprise CCR-054 conserve le même batch et ses checkpoints.

### Supervision et pagination

- `Status → Batch` filtre `pending|running|cancelling|completed|cancelled|failed`, avec **pending + running par défaut**.
- « Charger la suite » est disponible sur Documents, PJ, historique batch Session, historique structurel et opérations speaker globales.
- Les nouvelles barres/filtres/paginations suivent le Web Visual Kit Ambient (cobalt `#3157D5`, géométrie sharp, états textuels).

### Reprise batch sûre — API 1.24 / CCR-054

- `recovered_after_restart`, `recovery_count`, `recovered_at` et `logical_key` sont rendus dans la vue Session et Status → Batch.
- Une reprise n'est jamais présentée comme une nouvelle version utilisateur : le même job reste affiché avec son état courant.
- Dans la liste Sessions, un indicateur Batch actif distingue **En attente**, **En cours** et **Arrêt en cours** ; une reprise ajoute le marqueur **Reprise**.
- L'indicateur de document batch terminé reste distinct afin de séparer clairement traitement actif et résultat publié.

### Baseline performance conservée


Cette release consomme les évolutions performance publiées dans le bundle UI/API 1.23 : **pagination API 1.22** puis **cache HTTP/ETag API 1.23**.

### Transcript paginé — API 1.22 / CCR-046

- La vue Session demande désormais une première page de **200 passages** (`limit=200`) au lieu du transcript complet.
- `page.next_cursor` est opaque et renvoyé tel quel lors de **Charger la suite**.
- Une invalidation SSE du transcript reconstruit la vue depuis la première page, conformément au handoff.
- Les lignes ajoutées conservent les actions speaker, split/réaffectation et préécoute audio.
- Les listes batch Session utilisent `include_content=false` lorsque le Markdown n'est pas nécessaire.

### Cache HTTP natif — API 1.23 / CCR-047

- Le wrapper API n'impose aucun `cache: "no-store"` global : le navigateur applique `Cache-Control`, `ETag` et les réponses `304` publiés par le backend.
- Les GET métier (`sessions`, transcript, speakers, historiques) restent revalidables en `private, no-cache`.
- Les snapshots runtime restent `no-store`; `/storage` et certains catalogues bénéficient de TTL courts.
- Après SSE, l'UI refait un GET normal et laisse la revalidation HTTP décider entre `200` et `304`.

### Chargement progressif v0.31 conservé

Cette release reste centrée sur la **performance perçue** : Session et Status chargent désormais leurs ressources secondaires progressivement. Elle intègre aussi les éléments pertinents du **Ambient Transcriber Web Visual Kit v1.0.0** (marque, favicon, cobalt Ambient, géométrie sharp et états de chargement accessibles).

### Chargement progressif Session

- Le premier rendu attend seulement la session, le transcript, les speakers locaux, les propositions speaker utiles au transcript et les métadonnées audio nécessaires aux actions immédiates.
- Les profils globaux ne sont plus chargés à l'ouverture : ils sont récupérés à la demande lors d'une action d'édition speaker.
- Contexte/PJ, Documents/Batch et diagnostics Audio sont chargés à la première ouverture de leur onglet latéral.
- Les onglets affichent un état de chargement explicite et peuvent être réessayés indépendamment en cas d'erreur.

### Status lazy loading

- La vue d'ensemble ne charge plus tous les endpoints de supervision. Elle se limite au noyau health/runtime/STT/metrics/capture.
- Chaque sous-onglet charge uniquement sa famille : Traitement, STT, Batch, Capture ou Système.
- Les panneaux non chargés sont présentés comme des accès différés, jamais comme des données à zéro ou un faux état OK.

Les capacités CCR-041 à CCR-045 de la v0.30.0 restent inchangées.

### Batch Run now / arrêt — CCR-041 & CCR-042

- Une session fermée batchable propose **Lancer maintenant** ; si une version terminée existe déjà, l'action devient **Retraiter maintenant**.
- Run now contourne ponctuellement les garde-fous annoncés par le backend mais **ne modifie jamais** `guarded_windows` / `unrestricted_windows`.
- Les jobs marqués `run_now` affichent un badge **Exécution forcée** et les `bypassed_guards` restent accessibles en détails.
- Un job `pending|running|cancelling` peut être annulé/arrêté via l'opération dédiée. L'état `cancelling` est suivi jusqu'à un état terminal.
- Un job `cancelled` n'est jamais présenté comme une production utilisable.

### Retraitement explicite — CCR-043

- Une session avec au moins un batch `completed` n'est jamais retraitée implicitement après un changement de modèle.
- L'UI expose une action séparée **Retraiter** qui crée explicitement une nouvelle version et conserve l'historique.
- `Status → Batch` affiche la valeur backend `auto_reprocess_completed_sessions` et signale une configuration non recommandée.

### Merge + batch — CCR-044

- Un batch source `pending` est affiché comme conséquence du dry-run, pas comme incompatibilité du merge.
- Le backend annule ces jobs lors de la mutation et peut fournir `new_batch` sur la session fusionnée.
- Un batch `running|cancelling` reste bloquant ; si l'API d'annulation est disponible, l'UI propose son arrêt puis demande de relancer le dry-run.

### Record / transcription live — CCR-045

- La barre globale présente désormais **Record** et **Live** comme deux contrôles indépendants.
- `Record` pilote `recording_enabled`; `Live` pilote `live_transcription_preference`.
- Quand Record est OFF, le toggle Live conserve sa préférence même si `live_transcription_active` est forcément false.
- `Status → Capture` reprend les mêmes deux contrôles et `/api/v1/capture/state` reste la source d'autorité.

### Capacités précédentes conservées

- CCR-038 : split/merge structurel avec dry-run et audit.
- CCR-039 : reset speaker `acoustic` / `full` avec dry-run.
- Status → STT : sélection Live/Batch indépendante par `model_id`.
- Status → Batch : fenêtres guarded/unrestricted, comparaison/promotion et documents batch.

## Frontière backend / frontend

1. `contracts/current/openapi.yaml` — **contrat HTTP normatif** ;
2. `contracts/current/change-requests/` — décisions CCR publiées ;
3. `handoff/current/` — bundle frontend officiel, conservé tel quel et non normatif pour le build ;
4. `CCR_BACKLOG.md` — état de couverture UI des CCR ;
5. `BACKLOG.md` — travaux UI encore ouverts.

Le format du handoff peut évoluer : depuis 1.19, son OpenAPI est sous `handoff/current/contracts/`. `scripts/update_ui_handoff.py` valide les layouts 1.18 et 1.19+ sans jamais modifier le contrat actif.

## Architecture runtime

Le projet reste sans framework et sans dépendance npm tierce au runtime : JavaScript ES modules, CSS statique et appels REST/SSE locaux.

```text
src/
├── app.js                         # boot, routeur, shell, orchestration Session/SSE
├── api.js                         # unique couche REST
├── capabilities.js                # capability gating depuis OpenAPI
├── state.js                       # état transversal minimal
├── formatters.js                  # helpers purs de présentation
├── ui-components.js               # primitives HTML communes
├── features/
│   ├── session-transcript.js      # transcript + speakers/corrections
│   ├── session-processing.js      # audio/retraitement/comparaison STT
│   ├── session-documents.js       # PJ + documents LLM/batch
│   ├── session-batch.js           # historique/enqueue/compare/promote batch
│   ├── session-structure.js       # split/merge de sessions + audit structurel
│   ├── speakers.js
│   ├── search.js
│   ├── status.js
│   └── admin.js
└── generated/                     # métadonnées UI + catalogue API généré
```

`src/app.js` reste sous la barre architecturale des 1 500 lignes. Les features reçoivent leurs dépendances explicitement afin d'éviter les imports circulaires.

## Développement

Prérequis : Node >= 18, npm >= 9, Python >= 3.9.

```bash
npm run dev
```

Par défaut : backend `127.0.0.1:8766`, frontend `127.0.0.1:5173`.

Validation complète :

```bash
npm run check
```

Build / packaging :

```bash
npm run build
npm run package
npm run package:project
```

## Mise à jour des sources contractuelles

### Contract Release backend

```bash
npm run update:contract -- /chemin/ambient-transcriber-api-contract-vX.Y.Z.zip
```

Cette commande peut modifier `contracts/current/` et régénère le catalogue consommé par le build.

### Handoff frontend

```bash
npm run update:handoff -- /chemin/ambient-transcriber-ui-handoff-vX.Y.Z.zip
# alias explicite : npm run update:ui-handoff -- ...
```

Le handoff doit correspondre exactement à la version API active et **ne modifie jamais** `contracts/current/`.

Le vieux bootstrap de handoff reste disponible uniquement pour audit/migration :

```bash
npm run update:legacy-handoff -- /chemin/ancien-handoff.zip
```

## Mise à jour du projet UI

```bash
npm run update:project -- /chemin/ambient-transcriber-ui-vX.Y.Z-project.zip
```

L'updater utilise un staging transactionnel, lance les contrôles avant bascule et conserve les fichiers locaux prévus par le projet.
