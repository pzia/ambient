# Spécification produit — Ambient 2.0

Statut : décisions consolidées au 30 décembre 2026 ; les propositions techniques et éléments non arbitrés sont signalés. Cette spécification remplace les anciennes propositions de chat intégré et d'éditeur par blocs.

## 1. Vision et cible

Ambient est un Notepad augmenté pour la parole : capture continue, transcription progressive, édition textuelle libre en temps réel ou hors ligne, enrichissement par annotations et tags, et partage contrôlé avec les agents via MCP. Il n'est pas un chatbot personnel. Il doit rester utile sans Internet et sans service distant.

Cible initiale : ordinateur portable 14 pouces, Ubuntu 26.04 LTS, 16 Go de RAM, aucun GPU dédié requis, langue française. Installation native utilisateur, pas de Docker requis. Dépôt GitHub public unique ; commande ambient update après installation. Les anciennes configurations ne sont pas migrées ; export ZIP des transcriptions textuelles puis purge explicite des anciens espaces. Les nouvelles migrations versionnées restent obligatoires.

## 2. Capture et cycle de vie

- Détection dynamique de toutes les sources PipeWire (microphones, audio système et flux pertinents), sélection/désactivation persistante, exclusions des propres sorties d'Ambient, suivi des branchements et changements de périphériques, watchdog.
- Démarrage automatique à l'ouverture de session Ubuntu ; mise en service initiale explicite et indicateur visible. Contrôles distincts d'enregistrement et de transcription live, restauration de l'état au restart.
- Conserver les pistes originales des sources distinctes et regrouper les conversations corrélées, éviter les doublons. Ne pas mixer irréversiblement avant attribution des locuteurs.
- VAD local, regroupement des fenêtres et déduplication. Clôturer les sessions après 5 minutes sans activité conversationnelle, y compris interruption de capture ou veille ; pas de fausse continuité après une longue veille. Horodatages cohérents sur toutes les pistes.
- En surcharge : conserver l'audio, différer le travail et privilégier le modèle léger. Aucun débordement distant automatique par défaut.
- Sur batterie : capture et TinyASR ; reporter les niveaux lourds. Les travaux lourds sont opportunistes à tout moment, non attachés à des horaires de nuit fixes ; doivent céder rapidement dès la reprise d'utilisation du poste.

## 3. Transcription et qualité

| Usage | Profil candidat | Rôle |
|---|---|---|
| Courant 1 | Telegram TinyASR INT4, français | Vrai streaming, résultat provisoire, faible consommation |
| Courant 2 | Cohere Transcribe 2 Nano, environ 450M | Consolidation sur CPU |
| Haute précision | Cohere Transcribe 2, environ 2B | Travail opportuniste et révisable, segments courts |
| Référence / secours optionnel | Whisper Large-v3-Turbo | Comparaison de qualité et repli explicite |

Les versions et quantifications seront verrouillées après benchmark. Vosk n'est pas requis pour la première version ; TinyASR est le petit modèle privilégié. MOSS et autres modèles historiques sont des adaptateurs optionnels, pas des dépendances de base. L'entraînement STT est reporté ; l'architecture doit toutefois conserver ses données d'entrée futures.

L'exigence qualitative est au moins Whisper Large-v3-Turbo sur le corpus français représentatif. Elle concerne la transcription consolidée/haute précision ; le texte provisoire TinyASR est identifié comme tel. Aucun résultat de performance n'est supposé acquis. Mesurer WER, CER, RTF, latence, RAM, CPU, diarisation et reprise, sur corpus humain indépendant et enregistrements réels autorisés. Benchmark/autoconfiguration à l'installation, réglages réversibles. Profils activables indépendamment, priorité configurable et budget dynamique.

## 4. Sessions et interlocuteurs

- Session = conversation, pas périphérique. Création automatique, import audio individuel/par lots, pas d'import vidéo V2 initial.
- Titre, date, durée, interlocuteurs, applications/sources, tags, état des traitements.
- Recherche plein texte locale ; sémantique optionnelle ultérieurement seulement si simple.
- Versions progressives (provisoire, consolidée, haute précision), comparaison et conservation des versions précédentes. Automatiser la meilleure version disponible sans effacer de corrections humaines.
- Diarisation indépendante progressive puis amélioration en arrière-plan ; profils locaux d'interlocuteurs, reconnaissance prudente des profils connus, attribution manuelle prioritaire et amélioration des empreintes à partir d'identifications confirmées.
- Écoute audio ciblée depuis Ambient, par passage ou pour vérifier le locuteur ; empêcher la réingestion de la sortie de préécoute.
- Renommage, continuation, fusion, split, déplacement de passages et réaffectation ciblée non destructive ; conserver audit et possibilité d'annulation. Réutiliser les résultats batch déjà disponibles lors d'un split/merge si couverture fiable, sinon signaler la nécessité d'un retraitement.
- Retraitement explicite depuis l'audio retenu ; aucune retranscription globale automatique des sessions déjà finalisées lors d'un simple changement de profil.

## 5. Éditeur : exigence centrale

Texte brut libre, intégralement éditable au clavier comme un Notepad, y compris les noms de locuteurs, les séparateurs et le balisage. Même interface en live et hors ligne. Pas de bloc verrouillé, pas de dialogue obligatoire. Balises interprétées en arrière-plan par le cœur :

- Locuteurs : une ligne débutant par @nom : ; la variante sans espace avant le deux-points est valide.
- Une ligne commençant par ! est une annotation utilisateur, non prononcée.
- Hashtags indexables, par exemple #suivi.des-actions ; Markdown standard conservé.
- Texte produit automatiquement et modifications humaines distingués par provenance invisible.
- Saisie et correction ne bloquent jamais le flux automatique en fin de document. Retour au direct explicite ; curseur, sélection et scroll restent stables.
- Corrections humaines prioritaires ; suggestions des moteurs en cas de conflit. Édition au clavier, undo/redo, recherche/remplacement, sélection audio, sauvegarde automatique du document.

Voir [EDITOR.md](EDITOR.md) pour les invariants précis.

## 6. LLM et agents

- Providers distants compatibles OpenAI pour les usages texte ; aucun serveur LLM conversationnel local à installer. Les fournisseurs STT externes compatibles sont possibles.
- Registre de providers et modèles nommés, capacités, auth optionnelle pour loopback, URL normalisée, affectation par usage. Autorisation réseau par tâche et fournisseur ; traitements local-first et indisponibilité LLM jamais bloquante.
- Correction LLM conservatrice, jamais de remplacement du brut ni de modification humaine, séparation des réécritures éditoriales et des corrections d'erreurs.
- Documents automatiques : transcript brut et résumé lorsque provider autorisé/disponible. Formats documentaires personnalisables à la demande : compte rendu, synthèse, conversation, etc. Titrage automatique.
- Pièces jointes locales PDF, TXT, Markdown, EML, bureautique ; extraction sûre et bornée, pas de macro/exécution, contexte explicitement défini.
- Une file de travaux persistante commune avec priorité, délai/retry, quota, cancel, récupération et observabilité.
- **Pas de chat dans l'interface Ambient** (annule le choix initial du bloc LLM). Exposer le contenu structuré aux agents via MCP local, lecture seule par défaut ; propositions de corrections autorisables, pas d'écriture destructive silencieuse.

## 7. Stockage

- Disques locaux et USB uniquement pour la première version. SQLite, FTS et file de jobs sur SSD local ; audio et documents déportables.
- Repli sur stockage local borné si USB indisponible ; transfert vérifié au retour, sans perte silencieuse.
- Rétention audio glissante de 7 jours après traitement réussi (paramètre modifiable) ; pinning des sessions entières pour conservation. En saturation, purge par ancienneté des éléments éligibles non protégés ; conserver autant que possible l'audio en attente de traitement. Si aucun espace ne peut être libéré sans perte de données protégées, état d'erreur visible et arrêt contrôlé de nouvelles captures. Cette précision concilie les décisions de préservation de l'audio et de pinning avec la purge par ancienneté.
- Conservation illimitée des transcriptions textuelles tant que l'utilisateur ne les supprime pas. Export automatique Markdown des transcriptions/résumés, indépendamment lisible.
- Sauvegardes utilisateur exclusivement manuelles. Les snapshots transactionnels temporaires nécessaires à un rollback de mise à jour sont distincts et ne sont pas une sauvegarde planifiée.
- Chiffrement assuré par le système/les volumes, pas de cryptographie applicative obligatoire.

## 8. Interface

Vue.js 3 + TypeScript + Vite + CodeMirror 6. Identité propre Ambient, inspirée des principes d'accessibilité et de sobriété du DSFR, sans emprunter sa marque, sa fonte Marianne ou ses éléments institutionnels réservés. Pas de dépendance DSFR officielle sans autorisation applicable.

Reformulation des écrans après la décision « éditeur d'abord, MCP plutôt que chat » :
- Transcription : écran principal, direct + session sélectionnée ; un seul éditeur textuel avec marge temporelle optionnelle et panneau de contexte repliable.
- Sessions : chronologie/journal, filtres, recherche et pinning.
- Recherche : résultats avec aperçu et accès à l'occurrence.
- Interlocuteurs : profils et vérification.
- Glossaire : terminologie, corrections et suggestions.
- Administration : sources, jobs, diagnostics, logs, configuration complète, stockage, modèles, providers, mises à jour.
- Contrôles permanents capture/état ; intégration dans la zone de notification du bureau Ubuntu, pause/reprise et ouverture de l'UI.

L'organisation précise du menu, de l'accueil et du transcript n'a pas reçu de vote final ; la proposition retenue comme défaut de travail est une barre latérale compacte extensible et des panneaux repliables avec l'éditeur central. Un thème clair et sombre, compact et lisible sur 14 pouces. Configuration entièrement depuis l'UI (décision 57 B), sans obliger à éditer TOML à la main.

## 9. Réutilisation et état de l'audit

Sources examinées précédemment : backend 1.38.0, UI 0.38.0, contrat 1.29.0, SQLite v25. Contrats identiques (94 paths, 109 opérations) ; 270 tests Python unittest et 261 tests UI passaient dans l'environnement d'audit, 45 tests Python fonctionnels non collectés par unittest. Ni test matériel Ubuntu 26.04, ni benchmark des nouveaux modèles n'ont été effectués.

Fondations à étudier dans les sources de référence de `legacy/` et à réutiliser après vérification des licences : capture PipeWire et VAD, déduplication, sessions, rétention, queue de travaux, diarisation et profils, audit, pagination, SSE, benchmark, exports, reprise batch, contrôle Record/Live. Simplifier la configuration historique, les copies de contrat et les installateurs séparés ; remplacer HTTP maison ; refondre l'édition et la réconciliation. Une sélection de sources, de tests et de contrats historiques est conservée dans `legacy/` ; elle ne constitue ni une dépendance ni un contrat normatif pour la nouvelle version.

## 10. Décisions restant ouvertes

- Version exacte des runtimes/poids de modèles et faisabilité quantifiée du 2B sur le CPU réel.
- Processeur exact du poste, seuil de ressources, chunking/preemption et budget ajustés par benchmark.
- Choix final de la licence du nouveau dépôt/code public (le backend historique était MIT).
- Mise en page exacte et nombre de panneaux des écrans ; tester clavier et petite résolution avant de figer.
- Politique détaillée de conservation des exemples audio pour entraînement futur, avec consentement approprié.
- Arbitrages ultérieurs sur fonctions secondaires ; ne pas retarder la tranche verticale fonctionnelle définie dans ROADMAP.md.
