# Changelog

## 0.38.0

- Passe la baseline à **API 1.29.0 / backend 1.38.0 / SQLite v25 / 109 opérations**.
- Intègre **CCR-064** : la génération conversation/résumé devient un job persistant HTTP 202 ; l’UI affiche et suit `pending|running|retry_wait|completed|failed|cancelled`.
- Intègre **CCR-063** : les jobs documentaires post-batch automatiques sont visibles dans la carte Documents et les documents apparaissent au fil de leur finalisation.
- **CCR-065** est backend-only : aucun checkpoint batch temporaire n’est exposé ou simulé par l’UI.
- Corrige le `ReferenceError: relativeTimestamp is not defined` dans la fiche Interlocuteur par injection explicite du formatter.
- Conserve l’export transcript `.md` dans Documents et le sélecteur temporel rapide du split de session.
- Les demandes « batch arrêté jusqu’à la nuit » et « réutiliser/découper un batch lors d’un split » restent ouvertes : aucun champ/opération API 1.29 ne les publie encore.

## 0.37.1

- Split de session : remplace la recherche dans une longue liste par un sélecteur temporel hybride (réglette globale, saisie `HH:MM:SS`, pas ±1/5/15 min et frontières voisines), tout en conservant le choix exact par segment.
- Le split reste strictement contractuel : l’UI choisit seulement le `before_segment_id`, puis impose toujours le dry-run backend avant confirmation.
- Ajoute au backlog backend la mise en sommeil d’un batch arrêté jusqu’à la prochaine plage nocturne et la redistribution d’un batch terminé lors d’un split de session.

## 0.37.0

- Passe la baseline à **API 1.28.0 / backend 1.37.0 / SQLite v24 / 107 opérations**.
- Intègre **CCR-060** : les transcriptions batch exposent séparément le STT terminé et le nettoyage LLM `disabled|pending|running|completed|failed`.
- Les documents `batch_transcript` distinguent visuellement les variantes **Brut** et **Nettoyé** ; le brut reste accessible après publication du nettoyé.
- Le polling Session continue après la fin du STT tant que le nettoyage LLM est en attente, en cours ou planifié pour retry.
- Conserve l’export Markdown brut CCR-058 dans Transcript et ajoute son accès explicite dans la carte **Documents**.
- Le script d’import du handoff accepte le layout compact API 1.28 (guide racine + `contracts/`, sans manifest) et synthétise les métadonnées locales d’archive.
- CCR-059, CCR-061 et CCR-062 n’ajoutent pas de surface HTTP obligatoire côté UI.

## 0.36.0

- Passe la baseline à **API 1.27.0 / backend 1.36.0 / SQLite v23 / 107 opérations**.
- Intègre **CCR-058** : export du transcript visible en Markdown brut, timestamps activés par défaut et désactivables, sans LLM ni document persistant.
- Gère les erreurs d’export `empty_transcript`, `session_not_found` et `invalid_query` dans l’UI.
- Ferme le backlog P1 speaker : un passage sans `speaker_cluster` peut être attribué directement à un profil confirmé via la réaffectation ciblée de segments.
- Conserve la désolidarisation uniquement lorsque le passage possède déjà un cluster local.
- Documente le correctif backend 1.36 de fallback provider Documents comme sans changement de payload frontend.

## 0.35.0 — 2026-09-09

- Baseline **API 1.26.0 / backend 1.35.0 / SQLite v23**, catalogue inchangé à **106 opérations**.
- `Status → Batch` : persistance bookmarkable du filtre via `batch_status`; absence = `pending + running`, formes `all`/`none`, restauration F5, `history.replaceState()` et conservation du filtre dans le lien d’onglet Batch.
- CCR-056 : aucun changement de schéma Capture ; l’UI traite Record/Live comme des intentions backend durables restaurées après restart et ne suppose jamais Record ON.
- CCR-057 : support additif de `local_vosk`, libellé **Vosk**, dans les catalogues/sélections STT existants et l’affichage batch ; aucun écran/endpoint Vosk spécifique.
- Contract Release 1.26 activée ; handoff frontend 1.26 archivé comme guide non normatif.

## 0.34.1 — 2026-09-09

- Hotfix `Status → Batch` : le filtre de statuts est désormais réappliqué explicitement au DOM au binding et après chaque changement de sélection.
- Le masquage ne dépend plus du seul attribut HTML `hidden` : classe `is-filtered-out`, `hidden` et `display:none` sont synchronisés.
- Normalisation défensive du statut (`state`, avec fallback `status`) avant comparaison.
- Ajout d'un test runtime DOM simulé vérifiant le défaut `pending + running`, le preset `Tous`, le retrait d'un statut et le preset `Actifs`.
- Baseline contractuelle inchangée : **API 1.25.0 / backend 1.34.0 / SQLite v23 / 106 opérations**.

## 0.34.0 — 2026-09-09

- Baseline **API 1.25.0 / backend 1.34.0 / SQLite v23**, 106 opérations inchangées.
- CCR-055 : progression batch backend dans Session et Status (`progress`, durées, chunks, RTF, temps de calcul, ETA nullable), sans estimation frontend.
- `Status → Batch` : filtre multi-statut, défaut `pending + running`, presets Actifs/Tous.
- Pagination secondaire « Charger la suite » pour Documents, PJ, historique batch, historique structurel et opérations speaker.
- Renforcement des tests de wiring/runtime des feature factories et smoke tests de présentateurs extraits.
- Alignement Visual Kit des nouveaux contrôles : cobalt Ambient, géométrie sharp, états libellés.
- CCR-051/052/053 documentées comme refactorings backend sans adaptation HTTP/frontend.

## 0.33.0

- Baseline portée à **API 1.24.0 / backend 1.33.0 / SQLite v22**, catalogue toujours **106 opérations**.
- Intègre **CCR-054** : `logical_key`, `recovered_after_restart`, `recovery_count` et `recovered_at` sont visibles dans les vues batch Session et Status.
- Un job récupéré après restart est présenté comme le même traitement repris, avec badge **Reprise après redémarrage**, jamais comme une nouvelle version.
- La liste Sessions expose désormais un indicateur batch actif distinct pour `pending`, `running` et `cancelling`, avec marqueur de reprise éventuel.
- L'hydratation de la liste Sessions reste différée via IntersectionObserver et demande les jobs batch sans contenu Markdown (`include_content=false`).
- Le handoff frontend 1.24 fourni en Markdown est archivé comme guide ; la Contract Release officielle 1.24 reste la source HTTP normative.

## 0.32.1

- Hotfix Session : `bindTranscriptAudioJumps` est désormais récupéré explicitement depuis `createSessionProcessingFeature(...)`, ce qui corrige le `ReferenceError` à l’ouverture d’une session.
- Ajout d’un test de régression sur le wiring de la feature Audio/Transcript afin qu’une dépendance exportée puis appelée dans `app.js` ne puisse plus être omise du destructuring.
- Baseline contractuelle inchangée : **API 1.23.0 / backend 1.32.0 / SQLite v21 / 106 opérations**.

## 0.32.0

- Baseline portée à **API 1.23.0 / backend 1.32.0 / SQLite v21**, catalogue toujours **106 opérations**.
- Intègre **CCR-046 / API 1.22** : transcript Session cursor-based avec première page de 200 passages et action « Charger la suite ».
- Le curseur `page.next_cursor` est traité comme opaque ; les invalidations SSE repartent de la première page.
- Les passages ajoutés dynamiquement conservent les actions speaker, split/réaffectation et préécoute audio.
- Les listes batch Session demandent `include_content=false` lorsqu'elles n'ont pas besoin du Markdown complet.
- Intègre **CCR-047 / API 1.23** : aucun `cache: no-store` global côté client ; `fetch` laisse `Cache-Control`, `ETag` et `304` au navigateur.
- Le handoff 1.23 et son OpenAPI normatif sont archivés ; `contracts/current/` est aligné sur l'OpenAPI embarqué.
- Tests dédiés pagination/cache ajoutés.

## 0.31.0

- Performance perçue : **Session progressive loading** sans changement de contrat API 1.21.
- Le premier rendu Session ne charge plus le registre global des profils ni les ressources Contexte/Documents/Audio secondaires.
- Les profils assignables sont récupérés à la demande quand l’utilisateur ouvre un éditeur speaker.
- Les onglets Contexte, Documents/Batch et Audio ont leur propre chargement différé, état d’attente et retry local.
- **Status lazy loading** : chaque sous-onglet déclenche uniquement les appels API dont il a besoin ; l’overview reste volontairement légère.
- Intégration ciblée du **Ambient Transcriber Web Visual Kit v1.0.0** : symbole/favicons officiels du produit, cobalt Ambient, géométrie sharp et états de chargement explicites, compatibles `prefers-reduced-motion`.
- Baseline inchangée : **API 1.21.0 / backend 1.30.0 / SQLite v21 / 106 opérations**.


## 0.30.0

- Baseline officielle **API 1.21.0 / backend 1.30.0 / SQLite v21**, catalogue **106 opérations**.
- CCR-041 : **Batch Run now** avec audit `run_now` / `bypassed_guards`, sans modifier le planning global.
- CCR-042 : annulation coopérative des batchs `pending|running|cancelling`; un job `cancelled` n'est jamais traité comme un résultat completed.
- CCR-043 : retraitement d'une session déjà batchée rendu **explicite** via `Retraiter`; aucun changement STT ne déclenche de retraitement automatique côté UI.
- CCR-044 : dry-run de merge enrichi des jobs batch pending à annuler et du batch résultat; les blockers running/cancelling peuvent être arrêtés puis le dry-run relancé.
- CCR-045 : deux contrôles indépendants **Record** / **Live**, fondés sur `GET|PATCH /api/v1/capture/state` et PATCH partiels.
- Status expose les états `cancelling/cancelled`, le mode Run now, la politique auto-reprocess et les contrôles Record/Live.
- Correctif de frontière Admin : suppression des références runtime aux anciens helpers globaux Pause/Reprise après le passage à `/capture/state`.
- Documentation de gouvernance, matrice CCR et backlog alignés sur API 1.21.

## 0.29.1

- Simplifie le workspace Session : suppression de la rangée de gros indicateurs au-dessus du transcript.
- Regroupe Interlocuteurs, Contexte, Documents et Audio sous forme de raccourcis compacts dans la barre d’actions sticky en haut à droite.
- Déduplique les anciens raccourcis Contexte/Documents de cette barre et synchronise l’état actif avec les onglets du panneau latéral.
- Les onglets en tête de la partie latérale restent inchangés.
- Baseline contractuelle inchangée : **API 1.20.0 / backend 1.29.0 / SQLite v20 / 102 opérations**.

## 0.29.0

- Baseline portée à **API 1.20.0 / backend 1.29.0 / SQLite v20 / 102 opérations** depuis la Contract Release officielle.
- **CCR-038** : actions Session **Couper** et **Regrouper**, dry-run obligatoire, impact détaillé, mutation backend, sessions sources conservées et historique structurel dans la liste Sessions.
- Les sessions remplacées sont signalées comme historiques et leurs actions destructrices rapides sont retirées de la liste.
- **CCR-039** : **Interlocuteurs → Maintenance → Réinitialisation de l’apprentissage**, avec scope `acoustic` recommandé et `full` séparé, dry-run obligatoire et état de génération visible.
- Le frontend ne manipule jamais audio/segments/documents pour split/merge et ne simule jamais un reset via prune/reindex.
- Le handoff frontend 1.20 et les décisions CCR-038/039 résolues sont archivés séparément du contrat runtime.

## 0.28.1

- Correctif Session/Speakers : `loadAssignableSpeakerProfiles` est désormais injecté explicitement dans `session-transcript.js`, ce qui rétablit les dialogues de modification/réaffectation des locuteurs.
- Ajout de **CCR-039 — Réinitialisation globale de l’apprentissage locuteur** comme proposition backend : reset acoustique conservant les identités par défaut, avec reset total optionnel et dry-run obligatoire.
- Le backlog enregistre également CCR-038 (cut/merge de sessions) comme besoin à formaliser, sans inventer d’endpoint.
- Baseline contractuelle inchangée : **API 1.19.0 / backend 1.28.0 / 97 opérations**.

## 0.28.0

- Baseline portée à **API 1.19.0 / backend 1.28.0 / 97 opérations** depuis la Contract Release officielle.
- CCR-036 : nouveau **Status → STT**, catalogue de profils, sélection Live/Batch indépendante et diagnostic `restart_required`.
- CCR-037 : **Status → Batch** distingue fenêtres guarded/unrestricted, mode effectif et raison de blocage.
- Le client n'envoie jamais de chemin de modèle : uniquement `scope` + `model_id`.
- Import du layout handoff 1.19 modernisé (`contracts/`, `docs/`, `ccr/`) tout en conservant la compatibilité du script avec le layout 1.18.
- Backlog CCR et frontière backend/frontend actualisés.


## 0.27.0

- Baseline portée à **API 1.18.0 / backend minimum 1.27.0 / 94 opérations** depuis la Contract Release officielle.
- Intégration CCR-031 : `display_name`, sous-onglet **Status → Batch**, fenêtres `window_open/timezone`, diagnostic `config_source.stale` et suppression des jobs pending.
- Intégration CCR-033 : refresh Session lors des transitions batch afin de récupérer un titre calculé côté backend.
- Intégration CCR-035 : comparaison live↔batch et promotion explicite avec dry-run obligatoire, confirmation puis refresh.
- CCR-032 et CCR-034 documentées comme responsabilités backend/CLI sans surface HTTP inventée.
- Nouveau `CCR_BACKLOG.md` et `BACKEND_FRONTEND_BOUNDARY.md` pour séparer statut backend, couverture frontend et backlog UX.
- Handoff frontend moderne importé séparément sous `handoff/current/`; `update:handoff` ne modifie plus le contrat actif.
- Documentation projet/conformité réécrite autour de la hiérarchie OpenAPI → CCR → handoff → implémentation UI.

# v0.26.2 — indicateur batch dans la liste Sessions

- ajoute une ressource **Batch** dans chaque carte Session lorsqu’au moins un `SessionDocument.mode=batch_transcript` existe ;
- affiche le nombre de versions batch publiées et ouvre directement la plus récente dans l’onglet Documents ;
- ajoute une icône Batch dédiée afin de ne pas confondre retranscription offline, résumé LLM et conversation ;
- n’ajoute aucun appel réseau : l’indicateur réutilise l’hydratation paresseuse existante des documents de session.

# v0.26.1 — correctif rendu Transcript

- Corrige une régression du découpage v0.26.0 : `session-transcript.js` utilisait `icon()` sans recevoir cette dépendance de sa factory.
- Ajoute un test d’exécution ciblé qui construit la feature Transcript et rend une ligne afin de détecter les dépendances de rendu manquantes.
- Aucun changement de contrat : API 1.17.0 / backend 1.26.0 / 91 opérations.

# v0.26.0 — découpage Transcript/Speakers et bindings Session

- Extraction du rendu transcript, des corrections segment/speaker, du rematch, des mutations optimistes et de leurs handlers vers `src/features/session-transcript.js`.
- `session-documents.js` et `session-processing.js` deviennent propriétaires de leurs bindings DOM, au lieu d’être rendus dans une feature puis bindés depuis `app.js`.
- `bindSession()` devient un coordinateur court entre Transcript, Batch, Audio/STT, Documents et les actions de cycle de vie de session.
- `src/app.js` descend à ~1 350 lignes, contre ~2 524 en v0.25.0.
- Correction d’une régression latente de v0.25.0 : implémentation de `playSessionAudioArchive()` via le lease contractuel de preview anti-réingestion.
- Le build fingerprint désormais `session-transcript.js` et les tests de régression suivent la nouvelle frontière runtime.
- Aucun changement de contrat : API minimum **1.17.0**, backend minimum **1.26.0**, **91 opérations**.

# v0.25.0 — API 1.17 / batch offline / découpage Session

- Minimum API porté à **1.17.0**, backend contractuel minimum **1.26.0**, catalogue **91 opérations**.
- **CCR-030** : enqueue et historique de transcription batch offline dans la session ; publication `batch_transcript` clairement séparée du transcript live.
- **Status → Traitement** affiche activation, fenêtre, priorité live, STT batch et jobs récents sans JSON brut.
- `src/app.js` délègue désormais Documents/PJ, Audio/retraitement/comparaison STT et Batch à trois modules `src/features/session-*`.
- Le POST LLM de documents reste strictement `conversation|summary`; `batch_transcript` est produit uniquement par le worker batch.
- Les notes CCR-030, la documentation batch 1.26 et le checksum officiel du contrat 1.17 sont archivés dans `contracts/`.

# v0.24.0 — découpage runtime par domaines

- Extraction de **Interlocuteurs**, **Recherche**, **Status** et **Administration/API Explorer** depuis `src/app.js` vers `src/features/`.
- `src/app.js` conserve le boot, le routeur, le shell, la coordination SSE et le workspace Session ; il passe d’environ 3 855 à moins de 2 900 lignes.
- Les features sont construites par factories avec dépendances injectées explicitement, sans import circulaire ni dépendance tierce.
- Status expose ses présentateurs système à Administration via une frontière explicite au lieu d’un couplage implicite au fichier monolithique.
- Le build fingerprint désormais les quatre modules de feature et réécrit leurs imports depuis l’entrée applicative.
- Les tests de régression textuels utilisent un helper de source runtime logique, afin de rester valides malgré les futurs déplacements physiques de fonctions.
- Aucun changement de contrat : API minimum 1.16.0, 85 opérations.

# v0.23.1 — maintenance architecture et outillage

- Extraction des helpers de présentation purs dans `src/formatters.js`, avec tests unitaires dédiés.
- Découpage visuel de `src/app.js` par domaines sans déplacer les workflows métier sensibles.
- Mutualisation des chemins projet, lectures JSON, SHA-256 et appels de générateurs Node dans `scripts/lib/project.mjs`.
- Mutualisation de la validation/extraction ZIP sûre dans `scripts/project_utils.py` pour les workflows projet, contrat, handoff et installation.
- Refactor de `scripts/dev-server.mjs` en responsabilités explicites (proxy, source, dist, réponses).
- Clarification de `scripts/generate-contracts.mjs` et des groupes d’opérations dans `src/api.js`.
- Aucun changement de contrat : API minimum 1.16.0, 85 opérations.

# v0.23.0 — API 1.16 / statistiques de routage STT

- Minimum API porté à **1.16.0** ; backend contractuel minimum **1.24.0** ; catalogue OpenAPI **85 opérations**.
- **CCR-029** : `GET /api/v1/stt/routing/stats` intégré dans Status → Traitement.
- La métrique principale est la part d’audio réellement déportée vers le provider (`overflow_audio`), complétée par chunks, mots, latence/RTF, raisons et transitions.
- Les métriques texte historiques respectent `text_metrics.complete` / `coverage_percent` : aucune valeur partielle n’est présentée comme exhaustive.
- Les dernières décisions de routage sont rendues en lignes structurées, sans JSON brut dans Status.
- L’onglet Audio d’une session charge les statistiques CCR-029 contextualisées par `session_id` et affiche sa répartition local/API.

# v0.22.0 — API 1.15 / Whisper Guard / panneau session

- Minimum API porté à **1.15.0** ; backend contractuel minimum **1.23.0** ; catalogue OpenAPI **84 opérations**.
- **CCR-028** : `GET /api/v1/stt/hallucination-guard` intégré dans Status → Traitement.
- Status affiche état, segments/chunks supprimés, raisons, motifs, seuils et audit récent sous forme structurée ; aucun JSON brut n’est introduit.
- Les suppressions du garde sont explicitement un diagnostic STT : elles ne deviennent ni lignes de transcript ni erreurs de job.
- Synthèse Status enrichie d’un indicateur **Filtrage**.
- Panneau droit Session restructuré : la barre Interlocuteurs / Contexte / Documents / Audio est dans le frame de contenu et reste sticky pendant son scroll.
- Le comportement sticky est conservé sur affichage étroit avec un offset sous l’en-tête global.

# v0.21.0 — Status Dashboard

- Refonte complète de `/status` avec synthèse permanente et quatre sous-onglets : Vue d’ensemble, Traitement, Capture & audio, Système.
- File STT mise au premier niveau : pending/running, secondes audio, travail total, plus ancien pending, spool et route active.
- Règle stricte : aucun JSON brut dans Status ; les snapshots sont interprétés en champs, badges, tableaux compacts et alertes.
- Les préférences de sources de capture sont directement actionnables depuis Status.
- Détails STT, routage, quotas, diarisation, rétention, hot/cold, runtime, métriques et reconnaissance speaker réorganisés sans changer de contrat.
- API minimum inchangée : 1.14.0 / 83 opérations.

# v0.20.0 — API 1.14.0

- CCR-024 : visualisation hot/cold/staging et `archive_on_close`.
- CCR-025 : gestion persistante des sources de capture et filtrage `source_keys` au retraitement.
- CCR-026 : routage STT `fixed|hybrid` visible avec route, raison, backlog et seuils.
- CCR-027 : comparaison STT avec warmup, 1–5 répétitions, médiane et classements contractuels.
- Minimum API porté à 1.14.0 ; catalogue OpenAPI complet de 83 opérations.

# Changelog

## 0.37.0

- Passe la baseline à **API 1.28.0 / backend 1.37.0 / SQLite v24 / 107 opérations**.
- Intègre **CCR-060** : les transcriptions batch exposent séparément le STT terminé et le nettoyage LLM `disabled|pending|running|completed|failed`.
- Les documents `batch_transcript` distinguent visuellement les variantes **Brut** et **Nettoyé** ; le brut reste accessible après publication du nettoyé.
- Le polling Session continue après la fin du STT tant que le nettoyage LLM est en attente, en cours ou planifié pour retry.
- Conserve l’export Markdown brut CCR-058 dans Transcript et ajoute son accès explicite dans la carte **Documents**.
- Le script d’import du handoff accepte le layout compact API 1.28 (guide racine + `contracts/`, sans manifest) et synthétise les métadonnées locales d’archive.
- CCR-059, CCR-061 et CCR-062 n’ajoutent pas de surface HTTP obligatoire côté UI.

## 0.29.1

- Simplifie le workspace Session : suppression de la rangée de gros indicateurs au-dessus du transcript.
- Regroupe Interlocuteurs, Contexte, Documents et Audio sous forme de raccourcis compacts dans la barre d’actions sticky en haut à droite.
- Déduplique les anciens raccourcis Contexte/Documents de cette barre et synchronise l’état actif avec les onglets du panneau latéral.
- Les onglets en tête de la partie latérale restent inchangés.
- Baseline contractuelle inchangée : **API 1.20.0 / backend 1.29.0 / SQLite v20 / 102 opérations**.

## 0.19.0 — 2026-09-03

- Activation de la Contract Release **API 1.13.0 / 80 opérations** ; minimum API UI porté à 1.13.0.
- CCR-019 : désidentification atomique profil/session réellement utilisée ; suppression du fallback cluster-par-cluster.
- CCR-020 : `.eml` / `message/rfc822` considéré comme format extractible contractuellement ; feedback d’extraction local mis à jour.
- CCR-022 : bouton **Continuer cette session** actif dans la Session et dans la liste lorsque l’audio est encore disponible.
- Annulation des retraitements publiée comme **CCR-023** : bouton **Arrêter**, états `cancelling/cancelled`, arrêt coopératif sans tuer le daemon.
- Comparaison STT non destructive : cibles configurées, archive/plage, référence humaine optionnelle, métriques WER/CER/RTF/latence, accord pairwise et historique de jobs auto-actualisé.
- Sécurité du dry-run retraitement : tout changement de paramètres invalide le plan ; le lancement réutilise exactement le payload prévisualisé.
- Liste Sessions : chargement audio paresseux uniquement pour les sessions fermées live afin de déterminer si **Continuer** est possible.

## 0.18.0 — 2026-09-03

- Correction P0 de l’affichage de version : suppression de `0.16.0` codé en dur dans `app.js`; la version affichée est générée depuis `package.json`.
- Nouveau `scripts/generate-ui-meta.mjs`; le build force désormais la cohérence entre version UI affichée, `ambient-ui-manifest.json` et `build-info.json`.
- Le dialogue des jobs de retraitement indique explicitement qu’API 1.11.0 ne permet pas encore l’arrêt et prépare l’action capability-gated définie par CCR-021.
- Les sessions `closed` live dont l’audio est encore disponible exposent dans le panneau Audio le gap contractuel de continuation ; aucune création/fusion de session n’est utilisée comme contournement.
- Ajout de CCR-021 : annulation coopérative et idempotente d’un job de retraitement audio, avec états `cancelling/cancelled`.
- Ajout de CCR-022 : reprise de la même session fermée, uniquement avec archive audio disponible, même `session_id`, nouvelle archive de capture et gestion `replace_active`.
- Contrat actif inchangé : API 1.11.0, 73 opérations.

## 0.17.0 — 2026-09-03

- Liste Sessions enrichie avec ressources chargées paresseusement pour les lignes visibles : **Contexte**, **Résumé** et **Conversation** sont distingués et actionnables en un clic.
- Les PJ de contexte indiquent le nombre total et combien sont activées pour l’IA ; les erreurs d’extraction colorent l’indicateur.
- Les boutons Résumé / Conversation ouvrent directement la dernière production LLM correspondante via `?tab=documents&document_id=…`.
- Upload `.eml` reconnu côté UI comme `message/rfc822` / `source_document`, sans inventer le support d’extraction backend.
- Ajout de CCR-020 pour formaliser l’extraction locale RFC822/MIME et son usage comme contexte LLM.
- CCR-019 renforcée avec réponse, erreurs et critères d’acceptation ; le runtime est prêt à utiliser une future mutation atomique si elle est publiée dans l’OpenAPI, avec fallback API 1.11 cluster-par-cluster.
- Contrat actif inchangé : API 1.11.0, 73 opérations.

## 0.16.0 — 2026-09-01

- Refonte « Dense Workspace / UI System » : utilisation de toute la largeur, réduction des espacements et densité adaptative desktop/tactile.
- Introduction de `src/ui-components.js` : icônes SVG locales, `IconAction`, `ResourceIndicator`, `SpeechItem` et actions documents mutualisées.
- `SpeechItem` devient la présentation commune des passages dans le transcript, la recherche, les extraits de profils et le réexamen speaker.
- Actions speaker fréquentes directement visibles : écoute, désidentification du cluster et désolidarisation ciblée d’un passage.
- La désolidarisation ciblée est immédiate et propose un undo via l’opération API 1.11.
- En-tête Session enrichi par des indicateurs dynamiques PJ / documents IA / audio / interlocuteurs, avec états attention/erreur/actif.
- Liste Sessions compactée en lignes denses avec Renommer/Supprimer en accès direct.
- Documents IA : Lire, Copier le Markdown et Télécharger `.md` depuis la liste ou le lecteur.
- Lecteur de document élargi et lecteur audio de session compact/sticky.
- 114 tests ; contrat inchangé API 1.11.0 / 73 opérations.

## 0.15.0 — 2026-09-01

- Activation API 1.11.0 ; catalogue OpenAPI 73 opérations.
- CCR-013 : quotas provider normalisés dans Status.
- CCR-014 : affectations actives complètes d’un profil avec preview lorsqu’elle est disponible.
- CCR-015 : dry-run + lancement + suivi des jobs de retraitement audio retenu.
- CCR-018 : correction ciblée « Ce passage est une autre personne… » avec historique/undo.
- Backlog 31 : bouton d’écoute sur chaque item de conversation et écoute dans le dialogue de réexamen speaker avant accept/reject.
- Backlog 32 : action « Cette personne n’est pas présente dans cette session » sur les profils utilisés ; orchestration des désidentifications cluster par cluster.
- CCR-019 proposée pour rendre cette désidentification de session atomique côté backend.

## 0.14.0 — 2026-08-29

- Activation API 1.10.0 / backend minimum 1.17.0 ; catalogue OpenAPI 65 opérations.
- CCR-017 : observabilité de la diarisation locale `off / sherpa_onnx`.
- Status : carte Diarisation séparée du STT, readiness, best-effort/required, erreurs et priorité des labels natifs.
- Administration : catalogue diarisation read-only et runtime STT binaire 1.17 enrichi.
- Aucun endpoint de sélection STT/diarisation inventé ; la configuration reste locale dans `config.toml`.
- Archivage des références LOCAL_STT / LOCAL_DIARIZATION 1.17.

## 0.13.0 — 2026-08-29

- Activation API 1.9.0 / backend minimum 1.16.0 ; catalogue OpenAPI 63 opérations.
- CCR-016 : découverte read-only des backends STT `provider`, `local_whisper`, `local_moss`.
- Status/Admin : backend STT actif, modèle, readiness et capacités ; aucune mutation HTTP de sélection.
- Session / Interlocuteurs : profils globaux utilisés dédupliqués ; nombre de clusters locaux, durée et segments agrégés.
- Les speakers session-local non identifiés restent dans le transcript et ne sont plus répétés dans le panneau synthétique.

# Changelog

## 0.37.0

- Passe la baseline à **API 1.28.0 / backend 1.37.0 / SQLite v24 / 107 opérations**.
- Intègre **CCR-060** : les transcriptions batch exposent séparément le STT terminé et le nettoyage LLM `disabled|pending|running|completed|failed`.
- Les documents `batch_transcript` distinguent visuellement les variantes **Brut** et **Nettoyé** ; le brut reste accessible après publication du nettoyé.
- Le polling Session continue après la fin du STT tant que le nettoyage LLM est en attente, en cours ou planifié pour retry.
- Conserve l’export Markdown brut CCR-058 dans Transcript et ajoute son accès explicite dans la carte **Documents**.
- Le script d’import du handoff accepte le layout compact API 1.28 (guide racine + `contracts/`, sans manifest) et synthétise les métadonnées locales d’archive.
- CCR-059, CCR-061 et CCR-062 n’ajoutent pas de surface HTTP obligatoire côté UI.

## 0.29.1

- Simplifie le workspace Session : suppression de la rangée de gros indicateurs au-dessus du transcript.
- Regroupe Interlocuteurs, Contexte, Documents et Audio sous forme de raccourcis compacts dans la barre d’actions sticky en haut à droite.
- Déduplique les anciens raccourcis Contexte/Documents de cette barre et synchronise l’état actif avec les onglets du panneau latéral.
- Les onglets en tête de la partie latérale restent inchangés.
- Baseline contractuelle inchangée : **API 1.20.0 / backend 1.29.0 / SQLite v20 / 102 opérations**.

## 0.12.0 — 2026-08-29

- Release de convergence UX basée sur API 1.8.0 / backend minimum 1.15.0.
- Session transformée en workspace : synthèse, transcript central, panneau droit repliable à onglets Speakers / Contexte & PJ / Documents IA / Audio.
- Clic speaker unifié : profils de session, propositions, preview, désidentification et éditeur complet.
- Suggestions rematch et LLM présentées comme propositions à validation humaine.
- Historique des corrections accessible depuis Session ; split multi-speaker atteignable depuis la lecture.
- PJ et Documents IA simplifiés : états explicites, résumé et mise au propre en actions directes.
- Lecture de l’audio retenu à partir d’un passage du transcript.
- Interlocuteurs séparé en Profils / Doublons / Maintenance / Reconnaissance / Historique.
- Pagination réelle Sessions et Profils ; Recherche simplifiée et deep-link vers le segment.
- Status réorganisé autour des alertes et distinction Capture / STT / Provider.
- Administration séparée de l’Explorateur OpenAPI 61/61.
- Activation des fonctionnalités par capacités OpenAPI ; extraction de `api.js`, `state.js`, `capabilities.js`, `dialogs.js`.
- Suppression de `window.confirm`/`window.prompt` au profit d’un dialogue natif uniforme.
- Ajout de CCR-013 (quotas provider), CCR-014 (affectations d’un profil), CCR-015 (reprocessing audio retenu).
- Tests de convergence et parcours métier ajoutés.

## 0.11.0 — 2026-08-29

- Activation Contract Release API 1.8.0 / backend minimum 1.15.0.
- API/Admin 61/61 opérations.
- Rétention audio de session : état, lecture locale, conserver/libérer.
- Status enrichi avec stockage persistant ; data-move indiqué CLI-only.
- Refonte Session : colonne droite repliable speakers/PJ/documents/audio ; accès rapide PJ/documents.
- Liste Sessions : actions Renommer/Supprimer par item.
- Speakers identifiés triés en premier.


## 0.10.0 — 2026-08-29

- Activation de la Contract Release API 1.7.0 / backend minimum 1.14.0.
- API/Admin porté à 56/56 opérations contractuelles.
- CCR-011 : vue « Reconnaissance speaker » avec état portable/hybrid/neural, calibrations, benchmark et reindex.
- Reindex neural protégé par un dry-run UI obligatoire avant l’exécution réelle ; aucun téléchargement implicite de modèle.
- Doublons speakers enrichis avec scores combinés et preuves multi-modèles tout en conservant une fusion exclusivement humaine.
- Actions de session iconisées avec tooltips, `aria-label` et spinner pending.
- Nouvelle vue Status synthétique ; quota API explicitement indiqué comme non exposé par le contrat 1.7.0.
- `Health.provider_network_route` et l’ancien alias `provider_route` sont tous deux tolérés.
- CCR-011 résolue archivée dans `contracts/ccr/`.

## 0.9.1 — 2026-08-29

- Le clic sur le nom d'un speaker dans le transcript ouvre un menu rapide au lieu d'ouvrir immédiatement la modale complète.
- Le menu rapide liste les profils globaux `confirmed` déjà présents dans la session, avec le profil courant coché, puis une entrée « Modifier / autre profil… ».
- Une attribution rapide appelle directement `POST /speaker-matches`, met à jour le transcript et la colonne Interlocuteurs localement, sans refresh de route.
- Les suggestions de rematch courantes API 1.6 sont chargées avec la session et affichées en italique dans le transcript.
- Un bouton `✔` permet d'accepter la suggestion directement ; le rejet est accessible depuis le menu du nom.
- Après acceptation/rejet/attribution locale, les invalidations SSE correspondantes sont brièvement absorbées pour éviter un refresh visuel redondant.

## 0.9.0 — 2026-08-28

- Activation de la Contract Release API 1.6.0 / backend minimum 1.13.0.
- API/Admin porté à 53/53 opérations contractuelles.
- CCR-008 : écran « Nettoyer anciens profils » avec candidats, compteurs, sélection, dry-run obligatoire puis confirmation destructive.
- CCR-009 : action « Scinder ce segment » dans la vue diagnostic, 2 à 8 parties, attribution optionnelle à un profil, badge `timing approx.` et historique/undo.
- CCR-010 : action « Réanalyser les inconnus », affichage des scores acoustique/textuel/combiné, marge, observations/devices, puis accept/reject explicite.
- Adaptation au chemin API 1.6 `GET /api/v1/speaker-duplicate-candidates`.
- Les CCR-008/009/010 résolues sont archivées dans `contracts/ccr/`.


## 0.8.1 — 2026-08-28

- Transcript de session encore compacté : horaire et icône de traçabilité regroupés dans une même colonne latérale.
- Suppression du `:` parasite pouvant se retrouver seul sous l’horaire lors du wrapping.
- Speaker, séparateur `:` et texte restent dans le même flux typographique (`Catherine Dupont : texte…`).
- L’icône `ⓘ` de détail/segments est placée directement sous l’horaire et ne consomme plus une ligne dédiée en fin d’utterance.
- Nom du speaker cliquable et menu contextuel `⋮` conservés.

## 0.8.0 — 2026-08-28

- Stabilisation transverse des refresh UI : ajout de `refreshRouteInPlace()` pour mettre à jour le contenu courant sans écran de chargement ni reconstruction du shell.
- Sessions : conservation de l'ancre de transcript lors des refresh SSE/REST silencieux.
- Coalescence des refresh concurrents ; un refresh déjà en vol n'est plus appliqué si une interaction de session démarre avant sa réponse.
- Raffinement, réconciliation, identification, désidentification et autres mutations de session rejouent leurs invalidations via refresh silencieux après l'interaction.
- Interlocuteurs : le bouton `Actualiser` utilise le refresh in-place ; les événements SSE continuent uniquement à signaler que des données sont disponibles.
- Pause/Reprise : feedback optimiste immédiat (`Pause en cours…` / `Reprise en cours…`), état attendu appliqué dès l'ACK et réconciliation `/health` temporisée pour ignorer les lectures transitoirement stale.
- Les commandes Pause/Reprise lancées depuis API/Admin utilisent la même logique de réconciliation.
- Backlog refresh 10/13/15/18/20 consolidé et clôturé.

## 0.7.2 — 2026-08-28

- Hotfix sélecteurs de profils : les profils `confirmed` et `unknown` sont désormais chargés explicitement au lieu de dépendre du comportement implicite de `GET /speakers` sans filtre.
- Identification/modification d’un speaker : les profils confirmés existants sont proposés en priorité.
- Fusion manuelle : les profils confirmés existants sont également disponibles comme cibles de fusion.
- Pagination par statut jusqu’au total contractuel et déduplication par `profile.id`.
- Les profils `rejected` restent exclus des choix d’identification/fusion par défaut.

## 0.7.1 — 2026-08-28

- Hotfix Interlocuteurs : `GET /speakers/duplicate-candidates` n'est plus appelé lors du chargement normal de la vue.
- Une erreur de l'endpoint de doublons reste confinée au filtre « Doublons probables » et ne bloque plus l'administration des profils.
- Affichage du `request_id` dans le panneau de doublons en cas d'échec.

## 0.7.0 — 2026-08-27

- Activation de la Contract Release API 1.5.0 / backend minimum 1.12.0.
- Onglet API/Admin porté à 44/44 opérations contractuelles.
- CCR-007 : création explicite de session via `POST /api/v1/sessions`, avec titre optionnel et `replace_active` explicite.
- CCR-007 : suppression de session via `DELETE /api/v1/sessions/{session_id}`, avec confirmation détaillée et gestion des conflits.
- Speakers non résolus conservés comme identités session-local (`speaker_profile_id=null`) sans supposer de profil `Unknown-N`.
- Interlocuteurs : filtre « Doublons probables » basé sur l'API 1.5, avec revue humaine avant toute fusion.
- Transcript : menu contextuel `⋮` par speaker pour Identifier/Modifier, Écouter un extrait et Désidentifier directement.
- Affichage du `Health.provider_route` dans l'état runtime.
- CCR-007 archivée comme released dans le projet.

## 0.6.0 — 2026-08-27

- Activation de la Contract Release API 1.4.0 / backend minimum 1.11.0.
- Onglet API/Admin porté à 41/41 opérations contractuelles.
- CCR-004 : suggestions LLM d’identité affichées comme candidats non autoritaires avec confirmation humaine explicite.
- CCR-005 : génération/liste/lecture de documents Markdown `conversation` et `summary`.
- CCR-006 : ajout/liste/activation/suppression de pièces jointes locales avec upload JSON/base64.
- Toggle transcript « Depuis le début / Heure réelle », mémorisé via localStorage.
- Pause/Reprise rendu anti-double-clic avec état pending immédiat et relecture ciblée de health sans rerender complet.
- Refresh session différés pendant raffinement/réconciliation/dialogues/mutations afin de ne plus casser l’interaction en cours.
- Interlocuteurs : filtres en boutons et suppression du rerender SSE permanent au profit d’une bannière d’actualisation.
- CCR-007 proposée pour création explicite et suppression de session, absentes de l’OpenAPI 1.4.0 ; boutons visibles mais désactivés.
- Ajout de `BACKLOG.md` avec l’état numéroté des demandes.

## 0.5.0 — 2026-08-27

- Nouvel onglet **API / Admin**.
- Catalogue exhaustif généré depuis OpenAPI : 32/32 opérations de l’API 1.3.0 exposées.
- Tableau de bord runtime, STT et métriques.
- Contrôles STT record-only/reprise avec option `force_provider`.
- Explorateur générique des lectures et mutations avec paramètres de path/query/header et body JSON.
- Confirmation avant toute mutation exécutée depuis l’explorateur.
- Console SSE dédiée pour `/api/v1/events`.
- Support des réponses média/audio pour les previews.
- Le build embarque maintenant un catalogue API fingerprinté, toujours sans dépendance Internet.

## 0.4.0 — 2026-08-27

- Activation de la Contract Release API 1.3.0 / backend minimum 1.10.0.
- CCR-002 : préécoute audio par lease, média local relatif, fermeture explicite et aucune capture micro navigateur.
- CCR-003 : merge de profils, split d’un cluster de session, audit des opérations et undo conditionnel.
- Transcript compact en lignes `Nom : texte`, speaker cliquable et détails techniques derrière une icône.
- Colonne interlocuteurs de session compactée.
- Importeur Contract Release compatible avec `types/` et `typescript/`.
- Tolérance défensive de `status=merged` tout en s’appuyant sur `merged_into_profile_id`, compte tenu de l’incohérence entre release notes et enum OpenAPI 1.3.0.

## 0.3.0 — 2026-08-19

- Intégration de CCR-001 résolue/released pour Ambient Transcriber 1.8.0 / API 1.1.0.
- Ajout de la désidentification d’un speaker depuis le transcript et la colonne interlocuteurs.
- Appel idempotent `DELETE /api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}`, activé uniquement si l’API runtime est >= 1.1.0.
- Le profil global est conservé ; la politique de rejet persistant et d’embeddings non éligibles reste entièrement backend.
- Refresh après désidentification avec conservation de la position de lecture.
- Ajout de CCR-002 pour une préécoute de sample existant sans réingestion du playback dans capture/STT/diarisation/embeddings.

## 0.2.2 — 2026-08-16

- Intégration de `ambient-transcriber-contract-workflow-v1`.
- `contracts/current/` devient la source de contrat utilisée par génération/build ; `handoff/` est désormais bootstrap uniquement.
- Ajout de `npm run update:contract -- <contract-release.zip>` avec validation, compatibilité major, archivage et bascule atomique.
- Ajout de `contracts/ccr/CCR-001-unidentify-session-speaker.md` pour formaliser le besoin de désidentification sans inventer d'endpoint.
- `update:handoff` n'active plus un contrat par défaut ; `--activate-bootstrap` est requis pour un réamorçage explicite.
- Le build expose la provenance du contrat actif dans `build-info.json`.
- L’updater projet conserve désormais le répertoire racine lui-même afin que le shell reste dans un `cwd` valide après mise à jour.
- `package:project` exclut `.env`, `.env.local` et `local/` pour éviter d’embarquer configuration/secrets locaux.

## 0.2.1 — 2026-08-14

- Ajout de `npm run update:project -- <nouveau-project.zip>` pour mettre à jour le code projet, vérifier/build, empaqueter puis déployer la release en une commande.
- La mise à jour complète est préparée dans un staging et n'écrase le projet courant qu'après `npm run check`.
- Rollback automatique du répertoire projet si l'installation de la release échoue.
- Conservation des fichiers locaux non distribués (`.env`, `.env.local`, `.git`, `local/`) et fusion de l'historique `releases/`.
- Ajout de `npm run package:project` pour produire les futurs ZIP projet compatibles avec l'updater.
- L'installateur de release sait réactiver une release existante uniquement si son contenu est strictement identique (`--reuse-existing`).

## 0.2.0 — 2026-08-14

- Le proxy de développement cible désormais `127.0.0.1:8766` par défaut (`AMBIENT_API_PORT` reste prioritaire).
- Les refresh REST déclenchés par SSE sur une session préservent la position de lecture du transcript via une ancre d’utterance.
- Si l’utilisateur était en bas du transcript avant le refresh, la vue reste en bas pour suivre les nouveaux éléments.
- Les noms/clusters de speakers dans le transcript sont cliquables et ouvrent directement le dialogue d’identification.
- Un profil déjà associé est pré-sélectionné lorsque l’identification est ouverte depuis le transcript.
- Ajout de tests de non-régression UX ; suite totale : 11 tests.

## 0.1.0

- Première version statique alignée sur le frontend handoff v1.1 / API v1.0.0.
