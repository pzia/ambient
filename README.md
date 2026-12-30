# AMBIENT

> La parole devient un document vivant, éditable au clavier et accessible aux agents.

Ambient est une application personnelle, locale et native pour Ubuntu 26.04 LTS. Elle capture les conversations depuis PipeWire, transcrit en français avec des modèles CPU légers, permet la correction en direct ou différée dans un véritable éditeur de texte et expose ses données par REST et MCP. Elle ne contient pas de chat généraliste : les agents externes utilisent le MCP.

**État du dépôt : conception initialisée, implémentation à réaliser.** La première livraison fonctionnelle visée est `v2.0.0-alpha.1`. Une version stable ne sera publiée qu'après les validations sur le poste réel, notamment le benchmark comparatif Whisper Large-v3-Turbo.

## Prérequis cibles

- Portable Ubuntu 26.04, 16 Go de RAM, CPU uniquement (aucun GPU exigé).
- Installation et services natifs dans l'espace utilisateur, accès réseau entrant limité à la boucle locale.
- Configuration client neuve ; les anciens déploiements sont nettoyés explicitement après export ZIP vérifié des transcriptions textuelles.
- Un seul dépôt et une seule release produit ; mises à jour depuis GitHub via `ambient update`.

## Documentation normative

- [Exigences et décisions](docs/SPECIFICATION.md) — produit, périmètre et décisions utilisateur.
- [Architecture](docs/ARCHITECTURE.md) — modules, contrats, transcription, persistance, concurrence, fournisseurs et MCP.
- [Éditeur vivant](docs/EDITOR.md) — syntaxe textuelle, corrections, alignement, révisions et apprentissage futur.
- [Installation, exploitation et sécurité](docs/OPERATIONS.md) — stockage, services, diagnostic, cleanup, update et CI.
- [Feuille de route et critères d'acceptation](docs/ROADMAP.md) — première version, tests et critères de publication.
- [Instructions pour les agents de développement](AGENTS.md).
- [Prompt de démarrage Codex](docs/CODEX_PROMPT.md).
- [Enseignements et non-régressions du projet historique](docs/LESSONS_LEGACY.md) — revue des CCR, correctifs, backlogs et scénarios à reconduire.

## Mémoire du projet historique

Le répertoire [legacy/](legacy/README.md) contient une sélection de 494 fichiers issus du backend 1.38.0, de l'UI 0.38.0 et de STTLoop 0.4.4 (apprentissage actif STT historique), dont le contrat REST 1.29.0, les sources et tests. Il est documentaire : ni installation, ni exécution, ni dépendance de la nouvelle application. Les spécifications ci-dessus font autorité.

Les exemples sont fictifs. Il est interdit de committer des transcriptions réelles, de l'audio privé, des empreintes vocales, des clés API, une configuration client ou les archives historiques brutes. Les poids de modèles ne sont pas inclus dans Git ; leurs licences et versions sont vérifiées et documentées.

## Stack cible

Python moderne (3.14 à valider), FastAPI et Pydantic, SQLite/FTS5, workers natifs Rust/C++/ONNX, PipeWire et FFmpeg, SDK MCP Python, Vue 3 + TypeScript + Vite + CodeMirror 6. Les choix précis des runtimes STT seront validés sur le poste cible, pas déduits des seules déclarations des modèles.

Une licence de distribution doit être confirmée par le mainteneur avant publication du code ; le backend historique indiquait MIT. La réutilisation des composants et modèles tiers reste soumise à leurs licences respectives.
