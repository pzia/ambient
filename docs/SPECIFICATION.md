
# Spécification produit — Ambient 2.0

Pour les critères bloquants de la première alpha, voir [la décision de validation](VALIDATION_ALPHA.md). Les contrôles dans la fenêtre sont P0 et l’applet GNOME permanente est P1.

Statut : décisions consolidées au 30 décembre 2026 ; index du backlog synchronisé le 31 décembre 2026. Les propositions techniques et éléments non arbitrés sont signalés. Cette spécification remplace les anciennes propositions de chat intégré et d'éditeur par blocs.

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
| Candidat expérimental | TranscribePsy-250M EU-sub (#71) | Évaluation CPU/français, non activé par défaut |
| Candidat expérimental | Parakeet TDT 0.6B v3 (#87) | Évaluation CPU/français, non activé par défaut |

Les candidats #71 et #87 ne modifient pas les profils par défaut. Leur adoption dépend du corpus et du protocole qualité #90, ainsi que de la validation matérielle #89.

Les versions et quantifications seront verrouillées après benchmark. Vosk n'est pas requis pour la première version ; TinyASR est le petit modèle privilégié. MOSS et autres modèles historiques sont des adaptateurs optionnels, pas des dépendances de base. L'entraînement STT est reporté ; l'architecture doit toutefois conserver ses données d'entrée futures.

L'exigence qualitative est au moins Whisper Large-v3-Turbo sur le corpus français représentatif. Elle concerne la transcription consolidée/haute précision ; le texte provisoire TinyASR est identifié comme tel. Aucun résultat de performance n'est supposé acquis. Mesurer WER, CER, RTF, latence, RAM, CPU, diarisation et reprise, sur corpus humain indépendant et enregistrements réels autorisés. Benchmark/autoconfiguration à l'installation, réglages réversibles. Profils activables indépendamment, priorité configurable et budget dynamique.

## 4. Sessions et interlocuteurs

- Session = conversation, pas périphérique. Création automatique, import audio individuel/par lots, pas d'import vidéo V2 initial.
- Titre, date, durée, interlocuteurs, applications/sources, tags, état des traitements.
- Recherche plein texte locale ; sémantique optionnelle ultérieurement seulement si simple.
- Versions progressives (provisoire, consolidée, haute précision), comparaison et conservation des versions précédentes. Automatiser la meilleure version disponible sans effacer de corrections humaines.
- Diarisation indépendante progressive puis amélioration en arrière-plan ; profils locaux d'interlocuteurs, reconnaissance prudente des profils connus, attribution manuelle prioritaire et amélioration des empreintes à partir d'identifications confirmées. L’évaluation diarisation/alignement est suivie dans #91 et les embeddings réels dans #81.
- Écoute audio ciblée depuis Ambient, par passage ou pour vérifier le locuteur ; empêcher la réingestion de la sortie de préécoute.
- Renommage, continuation, fusion, split, déplacement de passages et réaffectation ciblée non destructive ; conserver audit et possibilité d'annulation. Réutiliser les résultats batch déjà disponibles lors d'un split/merge si couverture fiable, sinon signaler la nécessité d'un retraitement.
- Retraitement explicite depuis l'audio retenu ; aucune retranscription globale automatique des sessions déjà finalisées lors d'un simple changement de profil.

## 5. Éditeur : exigence centrale

Texte brut libre, intégralement éditable au clavier comme un Notepad, y compris les noms de locuteurs, les séparateurs et le balisage. Même interface en live et hors ligne. Pas de bloc verrouillé, pas de dialogue obligatoire. Balises interprétées en arrière-plan par le cœur :

- Locuteurs : une ligne débutant par @nom : ; la variante sans espace avant le deux-points est valide.
- Une ligne commençant par ! est une annotation utilisateur, non prononcée.
- Hashtags indexables, par exemple #suivi.des-actions ; Markdown standard conservé.
- Texte produit automatiquement et modifications humaines distingués par **provenance visuelle** (couleurs CodeMirror, sans marquage textuel — voir EDITOR.md et ticket #15).
- Saisie et correction ne bloquent jamais le flux automatique en fin de document. Retour au direct explicite ; curseur, sélection et scroll restent stables.
- Corrections humaines prioritaires ; suggestions des moteurs en cas de conflit. Édition au clavier, undo/redo, recherche/remplacement, sélection audio, sauvegarde automatique du document.

Voir [EDITOR.md](EDITOR.md) pour les invariants précis.

### 5.1. Besoin utilisateur et scénario de référence

L'utilisateur veut disposer de la conversation sous forme d'un **document de travail**, et non d'une succession de segments techniques. L'édition doit être aussi directe qu'un bloc-notes : toute information visible dans le corps du document, y compris le nom du locuteur, est du texte que l'on peut sélectionner, supprimer, remplacer, couper/coller ou déplacer avec le clavier. La correction n'est pas un mode distinct de la consultation.

Exemple exprimé par l'utilisateur (transcription initiale) :

    @Amelie : Et il faut décider maintenant Super projet. Oui mais quelles actions ?

Le même document, après correction par l'utilisateur :

    @nathalie : Et il faut décider maintenant SUPERPRO.
    @amelie: Oui mais quelles actions ?

Cette édition unique combine trois corrections :

1. attribuer le premier tour de parole à Nathalie ;
2. corriger un terme métier (« Super projet » devient « SUPERPRO ») ;
3. scinder le tour initial et attribuer le second à Amélie, simplement en insérant un retour à la ligne et un préfixe de locuteur.

L'utilisateur n'a ni à sélectionner un segment préexistant, ni à ouvrir une fiche locuteur, ni à déclencher une commande de segmentation pour obtenir ce résultat. Des aides facultatives sont possibles, mais aucune ne doit être nécessaire à l'édition.

L'utilisateur doit également pouvoir enrichir ses conversations sans quitter le document :

    @nathalie : Et il faut décider maintenant SUPERPRO.
    @amelie: Oui mais quelles actions ?
    ! À reprendre lors de la prochaine réunion.
    #suivi.des actions

La ligne commençant par `!` est une annotation personnelle, distincte du texte prononcé. Elle complète les syntaxes Markdown standard, qu'elle ne remplace pas. Le hashtag est saisi librement dans le document ; la définition exacte de ses caractères et de sa portée reste à préciser dans le contrat de syntaxe (voir EDITOR.md). L'exemple d'origine `#suivi.des actions` est conservé tel quel : il ne présuppose pas qu'un espace fasse partie du tag.

### 5.2. Résultats attendus et critères d'acceptation fonctionnels

| Réf. | Résultat observable |
|---|---|
| EDIT-01 | L'exemple Amelie/Nathalie/SUPERPRO est réalisé dans le même éditeur, au clavier uniquement et sans dialogue obligatoire ; après réouverture, les deux lignes et leur attribution sont conservées. |
| EDIT-02 | L'utilisateur peut réaliser les mêmes opérations pendant la transcription en cours ou après la réunion ; l'arrivée de texte automatique ne déplace pas sa sélection et ne fait pas perdre sa frappe. |
| EDIT-03 | Une annotation `!`, un hashtag ou du Markdown ajoutés librement restent lisibles et modifiables ; ils survivent à la consolidation et à la réouverture du document. |
| EDIT-04 | Une consolidation automatique concurrente ne remplace pas une correction utilisateur ; en cas d'incertitude, elle reste une proposition. |
| EDIT-05 | Le document corrigé est disponible dans les exports et aux agents habilités ; les annotations ne sont pas assimilées à des paroles du locuteur. |
| EDIT-06 | Une correction éventuellement exploitable pour améliorer la reconnaissance future conserve sa provenance ; une reformulation volontaire n'est pas automatiquement classée comme erreur acoustique. |

Ces critères précisent le besoin, indépendamment de la bibliothèque d'édition ou du format interne retenu. Ils complètent les tests techniques d'EDITOR.md et ROADMAP.md ; ils ne changent ni la cible matériel, ni les priorités P0/P1/P2. La granularité de l'alignement audio et les modalités d'apprentissage restent soumises aux validations documentées.

## 6. LLM et agents

- Providers distants compatibles OpenAI pour les usages texte ; aucun serveur LLM conversationnel local à installer. Les fournisseurs STT externes compatibles sont possibles.
- Registre de providers et modèles nommés, capacités, auth optionnelle pour loopback, URL normalisée, affectation par usage. Autorisation réseau par tâche et fournisseur ; traitements local-first et indisponibilité LLM jamais bloquante.
- Correction LLM conservatrice (#95), jamais de remplacement du brut ni de modification humaine, séparation des réécritures éditoriales et des corrections d'erreurs.
- Documents automatiques : transcript brut et résumé lorsque provider autorisé/disponible. Formats documentaires personnalisables à la demande : compte rendu, synthèse, conversation, etc. Titrage automatique.
- Pièces jointes locales PDF, TXT, Markdown, EML, bureautique ; extraction sûre et bornée, pas de macro/exécution, contexte explicitement défini.
- Une file de travaux persistante commune avec priorité, délai/retry, quota, cancel, récupération et observabilité.
- **Pas de chat dans l'interface Ambient** (annule le choix initial du bloc LLM). Exposer le contenu structuré aux agents via MCP local, lecture seule par défaut ; propositions de corrections autorisables, pas d'écriture destructive silencieuse.

### 6.1. Frontière fonctionnelle : Ambient et les agents externes

Le besoin exprimé est de **prévoir un MCP pour qu'un agent puisse utiliser Ambient**, plutôt que d'investir dans une interface conversationnelle destinée à « interroger les conversations » depuis Ambient. La valeur de l'interface propre à Ambient réside donc en priorité dans la capture, la gestion des sessions et surtout la production/correction du document.

Parcours cible : un utilisateur corrige et annote une réunion dans Ambient ; plus tard, il sollicite un agent externe de son choix pour retrouver un passage, relever des actions ou produire une synthèse. L'agent obtient les données nécessaires via le MCP, notamment le texte corrigé, les interlocuteurs et le contexte des annotations et tags, sans que l'utilisateur soit obligé de recopier manuellement la conversation dans une interface de chat.

Critères d'acceptation de ce parcours :

- AGENT-01 : un client MCP autorisé peut retrouver une session puis lire le document corrigé, pas simplement la sortie brute du moteur.
- AGENT-02 : l'agent peut distinguer les tours de parole et les annotations de l'utilisateur, et exploiter les tags dans la recherche ; il peut retrouver leur contexte dans le document.
- AGENT-03 : capture, consultation, correction et export restent utilisables sans client MCP, LLM distant ou interface de chat.
- AGENT-04 : le parcours initial ne nécessite aucune permission de modification des données par l'agent ; les propositions d'écriture éventuelles relèvent des extensions ultérieures.

Les questions posées aux agents, leurs stratégies de recherche et la forme de leurs productions restent du ressort des clients externes. Cela n'exclut ni la recherche locale de passages dans Ambient, ni les documents automatiques déjà prévus dans la spécification.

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
- Glossaire : terminologie, corrections et suggestions (#94).
- Administration : sources, jobs, diagnostics, logs, configuration complète, stockage, modèles, providers, mises à jour.
- Contrôles permanents capture/état ; intégration dans la zone de notification du bureau Ubuntu, pause/reprise et ouverture de l'UI. Voir [GNOME_APPLET.md](GNOME_APPLET.md) pour le besoin et les critères d'acceptation de l'applet GNOME ; les propositions d'ergonomie et la technologie d'intégration restent à valider.

L'organisation précise du menu, de l'accueil et du transcript n'a pas reçu de vote final ; la proposition retenue comme défaut de travail est une barre latérale compacte extensible et des panneaux repliables avec l'éditeur central. Un thème clair et sombre, compact et lisible sur 14 pouces. Configuration entièrement depuis l'UI (décision 57 B), sans obliger à éditer TOML à la main ; comblement de l’écart modèles/maintenance/mises à jour suivi dans #93 et indicateurs dans #85.

## 9. Réutilisation et état de l'audit

Sources examinées précédemment : backend 1.38.0, UI 0.38.0, contrat 1.29.0, SQLite v25. Contrats identiques (94 paths, 109 opérations) ; 270 tests Python unittest et 261 tests UI passaient dans l'environnement d'audit, 45 tests Python fonctionnels non collectés par unittest. Ni test matériel Ubuntu 26.04, ni benchmark des nouveaux modèles n'ont été effectués.

Fondations à étudier dans les sources de référence de `legacy/` et à réutiliser après vérification des licences : capture PipeWire et VAD, déduplication, sessions, rétention, queue de travaux, diarisation et profils, audit, pagination, SSE, benchmark, exports, reprise batch, contrôle Record/Live. Simplifier la configuration historique, les copies de contrat et les installateurs séparés ; remplacer HTTP maison ; refondre l'édition et la réconciliation. Une sélection de sources, de tests et de contrats historiques est conservée dans `legacy/` ; elle ne constitue ni une dépendance ni un contrat normatif pour la nouvelle version.

## 10. Décisions restant ouvertes

- Versions exactes des runtimes/poids et faisabilité quantifiée des profils 2B, TranscribePsy (#71) et Parakeet (#87) sur le CPU réel ; arbitrage dans #90.
- Processeur exact du poste, seuils de ressources, chunking/preemption et budget ajustés par benchmark ; implémentation et mesures dans #92, validation dans #89.
- Mise en page exacte et nombre de panneaux ; indicateurs #85 et configuration UI #93, avec tests clavier et petite résolution.
- Politique détaillée de conservation des exemples audio pour entraînement futur, avec consentement ; corpus #82 et adaptation #34.
- Adoption éventuelle de la diarisation automatique et de l’alignement mot après le spike #91.

La licence MIT du code original est actée dans README.md et VALIDATION_ALPHA.md. Elle ne modifie pas les licences tierces, qui restent vérifiées pour chaque artefact dans #90 et les tickets d’intégration.
