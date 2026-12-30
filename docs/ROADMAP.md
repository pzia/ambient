# Feuille de route et critères d'acceptation

> **Backlog actif** : les issues GitHub portent les labels `priority:P0`, `priority:P1`, `priority:P2`.
> Cette roadmap reste le document de **vision** ; les issues sont le **backlog actif**.
> Voir [AGENT-DELIVERY-POLICY.md](AGENT-DELIVERY-POLICY.md) pour la politique de livraison.

Pour les critères bloquants de la première alpha, voir [la décision de validation](VALIDATION_ALPHA.md). Les contrôles dans la fenêtre sont P0 et l’applet GNOME permanente est P1.

## 1. Livraison visée

v2.0.0-alpha.1 : première tranche verticale réellement utilisable, installable et testable sur Ubuntu 26.04, CPU 16 Go, en français. Préversion non stable. L'objectif est de valider la continuité capture -> transcription -> édition -> persistance -> REST/MCP, puis les traitements opportunistes. Il ne faut pas livrer une coquille UI ou un benchmark fictif.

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

### Éditeur et UX

- Écran éditeur principal avec liste de sessions repliable, statut de capture, sélection de session, recherche, texte intégral editable au clavier, sauvegarde automatique, affichage live incremental.
- Syntaxe @locuteur :, ligne initiale ! = annotation, hashtags indexables, Markdown standard. Exemple de correction Amelie/Nathalie/SUPERPRO couvert par tests. Attributions manuelles, profils interlocuteur et diarisation indépendante initiale (sherpa-onnx si validé), audio de vérification ciblé. Pas de chat intégré.
- Révisions moteurs brutes, document canonique versionné et patchs humains persistants, reconciliation ciblée sans overwrite ; conflits explicites. SSE reprise et resync, tests clavier/undo/selection.
- Configuration entièrement depuis UI : sources, modèles/ressources, providers, stockage/rétention, diagnostic. Éditeur et administration utilisables à 1280x800 ; test téléphone non requis. Maquettes ne sont pas un code UI existant.

### Stockage, agents et opérations

- Stockage local+USB, repli sûr staging, purge 7 jours et pression disque par ancienneté éligible, pinning session, export Markdown, backup/restauration manuelle.
- Provider OpenAI-compatible STT et chat, utilisé pour résumé/document/diagnostic sur autorisation explicite, retries asynchrones ; export brut fonctionne hors ligne. Résumé automatique si provider configuré, pas de chat.
- MCP local lecture seule (sessions, recherches, transcript, passage, annotations/tags, interlocuteurs, résumé, statut/diagnostic), aucune écriture directe.
- Doctor JSON et support bundle expurgé, logs corrélés, UI supervision jobs/diagnostics.
- Cleanup legacy one-shot avec export ZIP vérifié avant purge et tests dans faux XDG ; install/deploy/updater atomiques et rollback, CI release, sans exécuter de purge ou de mise à jour réelle du poste dans l'environnement de développement.

## 3. P1 — parité fonctionnelle progressive

Les éléments P1 sont suivis via les issues GitHub avec le label `priority:P1` :

- [#28](https://github.com/pzia/ambient/issues/28) — Sessions : fusion, découpage, continuation
- [#29](https://github.com/pzia/ambient/issues/29) — Retraitement ciblé et comparaison des moteurs STT
- [#30](https://github.com/pzia/ambient/issues/30) — Profils vocaux enrichis et gestion des speakers
- [#31](https://github.com/pzia/ambient/issues/31) — Documents personnalisés et titrage automatique
- [#32](https://github.com/pzia/ambient/issues/32) — Benchmark endurance et performance API
- [#33](https://github.com/pzia/ambient/issues/33) — Corrections des bugs legacy
- [#19](https://github.com/pzia/ambient/issues/19) — Pièces jointes : extraction sécurisée
- [#20](https://github.com/pzia/ambient/issues/20) — Providers : routage par usage, quotas

**Traités :**
- [#37](https://github.com/pzia/ambient/issues/37) — Stockage USB : sécurité des démontages et reprises de transfert (PR #43)
- [#38](https://github.com/pzia/ambient/issues/38) — Updater : validation release réelle et migrations interschémas isolées (PR #44)
- [#40](https://github.com/pzia/ambient/issues/40) — Sécurité : audit de l'historique Git et des artefacts publics (PR #42)

Ces fonctions restent exigences cible, pas suppressions tacites. Prioriser la continuité de la correction live et la stabilité avant la parité de toutes les commandes legacy.

## 4. P2 — hors première livraison

Les éléments P2 sont suivis via les issues GitHub avec le label `priority:P2` :

- [#34](https://github.com/pzia/ambient/issues/34) — Entraînement et adaptation STT TinyASR
- [#35](https://github.com/pzia/ambient/issues/35) — RAG sémantique optionnel
- [#36](https://github.com/pzia/ambient/issues/36) — Propositions de modifications par agents MCP

**En cours :**
- [#41](https://github.com/pzia/ambient/issues/41) — Documentation : synchroniser ALPHA et ROADMAP avec les livraisons

Pas de LLM local, chat intégré, multi-utilisateur ou accès distant obligatoires.

## 5. Gates de validation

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
