
# Feuille de route et critères d'acceptation

> **Backlog actif** : les issues GitHub portent les labels `priority:P0`, `priority:P1`, `priority:P2`.
> Cette roadmap reste le document de **vision** ; les issues sont le **backlog actif**.
> Voir [AGENT-DELIVERY-POLICY.md](AGENT-DELIVERY-POLICY.md) pour la politique de livraison.

Pour les critères bloquants de la première alpha, voir [la décision de validation](VALIDATION_ALPHA.md). Les contrôles dans la fenêtre sont P0 et l’applet GNOME permanente est P1.

## 1. Livraison visée

Préversions v2.0.0-alpha : première tranche verticale réellement utilisable, installable et testable sur Ubuntu 26.04, CPU 16 Go, en français. Le numéro de préversion courant est indiqué dans README.md, sans figer cette roadmap à un alpha précis. Préversion non stable. L'objectif est de valider la continuité capture -> transcription -> édition -> persistance -> REST/MCP, puis les traitements opportunistes. Il ne faut pas livrer une coquille UI ou un benchmark fictif.

Le développement doit procéder par étapes testables, pas par rédaction de plans supplémentaires. Le répertoire `legacy/` est un réservoir de code et de tests historiques à étudier puis adapter après audit, en suivant son index. Il reste exclu des builds et des tests de la nouvelle version. Aucun fichier privé ni archive brute ne doit être committé. La présence de ces sources ne prouve pas la parité ou la qualité de la nouvelle version : tester les éléments conservés et documenter les écarts.

Les [enseignements historiques](LESSONS_LEGACY.md) ajoutent une matrice de scénarios de non-régression R01–R10 à couvrir en P0. Ils renforcent les exigences de persistance d'intention, reprise idempotente, préécoute sans réingestion, stockage déportable, indépendance du LLM, non-écrasement des corrections humaines et performance sous charge. Ne pas traiter les backlogs historiques ouverts comme des décisions V2 déjà validées.

## 2. P0 — première version fonctionnelle

### Socle

- Monorepo, backend Python/FastAPI/Pydantic, SQLite/FTS5 migrations, services métier, CLI, modèle de configuration validé, OpenAPI et client TS générés, frontend Vue 3/TypeScript/CodeMirror 6, CI pytest et tests UI. Pas de clustering distribué.
- Commands ambient setup/start/stop/status/doctor/logs, interface locale, état Record/Live indépendant et persistant. Installer proprement (sans purge), module MCP stdio et authentification/autorisation locale appropriée.

### Capture réelle et STT

- Capture microphone et audio système via PipeWire sur poste cible, découverte/sélection des sources, capture suspend/restart, audio import, VAD, spool durable, sessions avec fermeture 5 min, dedup/archives sources et watchdog minimal.
- Vrai adaptateur TinyASR streaming français ; tests de contrat et au moins un essai d'inférence réelle avec modèle vérifié. Partiels et résultats stables distingués.
- Adaptateurs Cohere Nano et 2B sur CPU avec timestamps si runtime choisi le supporte, tests sur fichiers, profils activables, scheduler durable, priorité dynamique secteur/batterie, checkpoint et reprise. Objectif initial : Nano réellement opérant (mode consolidation), 2B réellement opérant en tâche opportuniste lorsque modèles installés. Si un runtime/poids ne peut être installé ou vérifié dans l'environnement de développement, fournir intégration/config/test réel reproductible ET état indisponible explicite ; ne pas prétendre avoir testé. Aucune simulation dans les modes production. Ne pas bloquer TinyASR pendant disposition des gros modèles.
- Registre de profils et manifests d'assets versionnés (versions/checksum/licences), téléchargement au setup explicite ; benchmark comparant Whisper Large-v3-Turbo (installation optionnelle pour benchmark), WER/CER/RTF et ressources ; ne pas remplacer Turbo comme référence qualité sans mesure.

Les évaluations TranscribePsy (#71) et Parakeet TDT 0.6B v3 (#87) sont des candidats expérimentaux. Ils ne remplacent ni les profils par défaut ni Whisper Turbo comme référence tant que le protocole qualité (#90) et la validation matérielle (#89) ne sont pas conclusifs.

### Éditeur et UX

- Écran éditeur principal avec liste de sessions repliable, statut de capture, sélection de session, recherche, texte intégral editable au clavier, sauvegarde automatique, affichage live incremental.
- Syntaxe @locuteur :, ligne initiale ! = annotation, hashtags indexables, Markdown standard. Exemple de correction Amelie/Nathalie/SUPERPRO couvert par tests. Attributions manuelles, profils interlocuteur et diarisation indépendante initiale (sherpa-onnx si validé, évaluation #91), alignement mot et marge horaire également évalués dans #91, audio de vérification ciblé. Pas de chat intégré.
- Révisions moteurs brutes, document canonique versionné et patchs humains persistants, reconciliation ciblée sans overwrite ; conflits explicites. SSE reprise et resync, tests clavier/undo/selection.
- Configuration entièrement depuis UI : sources, modèles/ressources, providers, stockage/rétention, diagnostic. L’écart actuel sur les modèles, la maintenance et les mises à jour est suivi dans #93. Les indicateurs synthétiques de fonctionnement sont suivis dans #85. Éditeur et administration utilisables à 1280x800 ; test téléphone non requis. Maquettes ne sont pas un code UI existant.

### Stockage, agents et opérations

- Stockage local+USB, repli sûr staging, purge 7 jours et pression disque par ancienneté éligible, pinning session, export Markdown, backup/restauration manuelle.
- Provider OpenAI-compatible STT et chat, utilisé pour résumé/document/diagnostic sur autorisation explicite, retries asynchrones ; export brut fonctionne hors ligne. Résumé automatique si provider configuré, pas de chat. La correction LLM conservatrice est encadrée dans #95.
- MCP local lecture seule (sessions, recherches, transcript, passage, annotations/tags, interlocuteurs, résumé, statut/diagnostic), aucune écriture directe.
- Doctor JSON et support bundle expurgé, logs corrélés, UI supervision jobs/diagnostics. Le renforcement de la supervision, de la journalisation et du typage REST est suivi dans #96.
- Cleanup legacy one-shot avec export ZIP vérifié avant purge et tests dans faux XDG ; install/deploy/updater atomiques et rollback, CI release, sans exécuter de purge ou de mise à jour réelle du poste dans l'environnement de développement.

## 3. Backlog actif P0 et P1

Les issues GitHub sont le backlog actif. Cette section est un index de lecture synchronisé le 31 décembre 2026 ; le contenu normatif reste dans chaque ticket.

### P0 : bloquants pour la prochaine alpha

- [#89](https://github.com/pzia/ambient/issues/89) : validation matérielle Ubuntu 26.04 et reprises après incidents (nécessite le poste cible)
- [#92](https://github.com/pzia/ambient/issues/92) : calibration automatique des budgets CPU/RAM et de la préemption ([ADR du budget global provisoire](ADR-0092-global-resource-budget.md))
- [#96](https://github.com/pzia/ambient/issues/96) : supervision, journalisation et typage REST ([ADR et modèles de réponses](ADR-0096-rest-response-models.md))
- [#107](https://github.com/pzia/ambient/issues/107) : isolation des moteurs STT et de leurs workers persistants ([ADR du budget global provisoire](ADR-0092-global-resource-budget.md) ; validations natives restantes)
- [#108](https://github.com/pzia/ambient/issues/108) : timeline et réconciliation d'une conversation multi-sources ([ADR et prototype vertical](ADR-0108-timeline-reconciliation.md))
- [#113](https://github.com/pzia/ambient/issues/113) : édition dans la même session pendant la transcription en direct

### P1 : parité fonctionnelle et fiabilisation

- [#13](https://github.com/pzia/ambient/issues/13) : applet GNOME Record/Live
- [#20](https://github.com/pzia/ambient/issues/20) : providers, routage, quotas et administration
- [#31](https://github.com/pzia/ambient/issues/31) : documents personnalisés et titrage automatique
- [#32](https://github.com/pzia/ambient/issues/32) : benchmark endurance et performance API, avec le volet qualité dans #90
- [#71](https://github.com/pzia/ambient/issues/71) : évaluation de TranscribePsy-250M EU-sub
- [#79](https://github.com/pzia/ambient/issues/79) : détection des hallucinations et répétitions
- [#80](https://github.com/pzia/ambient/issues/80) : comparaison des transcriptions concurrentes
- [#85](https://github.com/pzia/ambient/issues/85) : indicateurs synthétiques dans l’en-tête
- [#90](https://github.com/pzia/ambient/issues/90) : corpus français et qualité face à Whisper Turbo
- [#91](https://github.com/pzia/ambient/issues/91) : diarisation automatique et alignement mot
- [#93](https://github.com/pzia/ambient/issues/93) : configuration UI des modèles, de la maintenance et des mises à jour

Tickets clos récemment (implémentation fusionnée sur `main`) : #48, #74, #75, #76, #77, #78, #87, #98, #101, #102, #103, #104. Leurs suivis matériels ou de validation restent rattachés : #48 vers #89/#90, #77 et #87 vers les mesures réelles sur le poste, #98 et #104 vers la fourniture des hashes réels des modèles Whisper.

Les tickets fermés ne sont plus listés comme actifs. Leurs suivis restent rattachés : #28 et #29 vers #80, #30 vers #81, #48 vers #89/#90. Les livraisons #37, #38, #40, #41, #72, #74 et #76 restent dans l’historique GitHub.

Ces fonctions restent des exigences cible, pas des suppressions tacites. Prioriser la continuité de la correction live et la stabilité avant la parité de toutes les commandes legacy.

## 4. P2 : hors première livraison

- [#34](https://github.com/pzia/ambient/issues/34) : entraînement et adaptation STT TinyASR
- [#35](https://github.com/pzia/ambient/issues/35) : RAG sémantique optionnel
- [#36](https://github.com/pzia/ambient/issues/36) : propositions de modifications par agents MCP
- [#39](https://github.com/pzia/ambient/issues/39) : compaction maîtrisée de l’historique des révisions
- [#81](https://github.com/pzia/ambient/issues/81) : extraction réelle des empreintes vocales locales
- [#82](https://github.com/pzia/ambient/issues/82) : capitalisation des corrections dans un corpus local
- [#94](https://github.com/pzia/ambient/issues/94) : glossaire local de terminologie et de corrections
- [#95](https://github.com/pzia/ambient/issues/95) : correction LLM conservatrice par proposition explicite

Pas de LLM local, chat intégré, multi-utilisateur ou accès distant obligatoires.

## 5. Gates de validation

Le suivi opérationnel est réparti entre #89 (campagne matérielle), #90 (corpus et qualité), #92 (calibration/préemption) et #96 (supervision/contrats). Un gate sans rapport associé reste « non validé ».

Automatisables dans CI :
- Tous tests Python collectés par pytest, aucun test silencieusement ignoré ; types/lint/build.
- UI test navigateur : arrivée de flux pendant édition, notes, tags, nom de locuteur, curseur, sélection, scroll, undo/redo et reload ; tests longues sessions, Unicode, reconnect SSE.
- Crash/reprise jobs : claim/checkpoint idempotent, même job logique, annulation et pression CPU simulée, aucune perte/doublon.
- Constitution session 5 min, suspension simulée, multitrack dedup, préécoute sans réingestion.
- Provider absent/429/timeout/malformed, recalage URLs, pas de blocage capture.
- Stockage USB simulé absent/monté, repli/transfert/checksum, pin protection et saturation, backup et restauration.
- Cleanup legacy : faux services et racines isolées, fixture SQLite WAL et export incomplet, chemin symlink/traversal, pas de purge sans ZIP OK. Aucun effet réel sur poste développeur.
- Mise à jour/rollback avec release invalide, checksum erroné, migration cassée, services échec ; aucun effacement des données.
- REST/MCP permission/scope, schema, pagination, secrets/logs redaction, API loopback.
- Reproductibilité artefact backend+UI, provenance et dépendances vérifiées.

Sur poste Ubuntu 26.04 réel (obligatoire pour stabilité) :
- Installer à blanc ; confirmer services, UI zone de notification, record/live et microphones/sorties, hotplug et veille (notamment 5 min).
- Endurance d'une journée, reporter durée, drops audio, taille spool, files, RSS/CPU et latences UI.
- Comparer TinyASR/Nano/2B et Whisper Turbo avec corpus français autorisé, même audio et scoring (WER/CER, bruit, noms/termes, chevauchement, segmentation/DER si référence). Rapporter chiffres mesurés et distribution RTF/p95, pic RSS, temps de modèle et préemption. Critère qualité de la meilleure version automatique ≥ Whisper Turbo sur corpus représentatif ; si non atteint, maintenir Whisper comme référence/secours et ne pas annoncer l'équivalence.
- CPU : capture ne perd pas d'audio, texte provisoire utilisable, UI réactive, tâches lourdes rapidement suspendues (proposition ≤5 s à confirmer), pas de dépassement mémoire mesuré ni OOM ; calibration automatique selon matériel.
- Tester batterie/secteur, déconnexion/remontage USB, disque plein, redémarrage et provider indisponible.
- Tester installation/update/rollback/cleanup explicitement sur instance de test avec données factices, pas les données personnelles du mainteneur.

Un rapport de validation distingue test unitaire/mock, intégration réelle et test matériel non exécuté. Si un gate n'est pas mesuré, état "non validé". La première alpha ne doit pas être présentée comme qualité supérieure garantie ou installation validée en production.
