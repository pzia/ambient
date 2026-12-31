
# AMBIENT

> La parole devient un document vivant, éditable au clavier et accessible aux agents.

Ambient est une application personnelle, locale et native pour Ubuntu 26.04 LTS. Elle capture les conversations depuis PipeWire, transcrit en français avec des modèles CPU légers, permet la correction en direct ou différée dans un véritable éditeur de texte et expose ses données par REST et MCP. Elle ne contient pas de chat généraliste : les agents externes utilisent le MCP.

**Préversion de développement installable, validation matérielle en attente.** La préversion actuelle est `v2.0.0-alpha.3`. Une version stable ne sera publiée qu'après les validations sur le poste réel, notamment le benchmark comparatif Whisper Large-v3-Turbo. La campagne matérielle est suivie dans #89 et le protocole qualité dans #90.

**Déjà en alpha.1 ?** Suivre les sections 8 et 9 du [guide de mise à niveau et de vérification](docs/OPERATIONS.md). Le parcours conserve la base et les modèles existants. Suspendre la capture avant la bascule.

## Essayer la préversion

Utiliser un compte Ubuntu 26.04 x86_64 de test avec systemd utilisateur, Python 3.14, [uv](https://docs.astral.sh/uv/), la commande GitHub `gh` avec attestations et, depuis les sources, Node 24. Vérifier la provenance du code avant installation. Les démons ne téléchargent aucun modèle.

```bash
sudo apt install git curl build-essential pipewire pipewire-pulse wireplumber pulseaudio-utils ffmpeg util-linux libglib2.0-bin
# Depuis la racine du dépôt, omettre la ligne npm avec l'archive déjà compilée
(cd frontend && npm ci && npm run build)
./deploy/install.sh
export PATH="$HOME/.local/bin:$PATH"
ambient doctor --json
ambient open
```

Le script installe un environnement isolé dans `$XDG_DATA_HOME/ambient/releases` (par défaut `~/.local/share/ambient/releases`), la commande et deux services utilisateur démarrés à la connexion. La capture est désactivée initialement. `ambient open` ouvre la boucle locale sur le port 8765 avec un jeton dans le fragment. Utiliser un profil de navigateur privé, ne jamais partager l’URL initiale. Vérifier l’état avec `ambient status`, consulter `ambient logs`, arrêter avec `ambient stop` ou relancer avec `ambient restart`. `ambient uninstall` désactive les unités et garde les fichiers.

L’[extension GNOME facultative](gnome-extension/ambient-applet@ambient/README.md) fournit le menu de capture. Après installation, fermer puis rouvrir la session GNOME avant de l’activer volontairement. Le suivi des essais sur Ubuntu se fait dans [#13](https://github.com/pzia/ambient/issues/13).

### Activer la transcription française

Depuis les sources ou l’archive, installer explicitement les profils souhaités. Tiny nécessite Rust avec l’édition 2024 (test effectué avec 1.101.0) et un compilateur C. Prévoir plusieurs Go temporaires pour la récupération des sources. Les liens, licences et limites figurent dans [le rapport alpha](docs/ALPHA.md).

```bash
./deploy/tiny.sh
# Facultatif, pour consolider les extraits sur secteur
./deploy/cohere.sh  # ajouter --2b pour installer aussi le modèle 2B
ambient doctor --deep --json
```

Dans **Réglages**, sélectionner une ou plusieurs entrées PipeWire, dont éventuellement un moniteur de sortie, les modèles et le stockage. Appliquer avant l’import ou la capture. Vérifier le consentement avant **Enregistrer**. Surveiller le nombre de flux actifs, sélectionner la conversation puis saisir les corrections directement. **Transcription** suspend ou reprend les traitements indépendamment de la capture. **Audio et versions** affiche les résultats bruts. Suspendre la capture pour écouter un extrait avec Ctrl+Espace. Ctrl+F recherche dans le document. Les lignes `! note`, `@Amélie : texte` et les tags `#suivi.des-actions` sont conservés. Une correction concurrente incompatible permet de sauver le brouillon dans une copie.

Dans **Audio et versions**, annuler un travail en attente ou en cours, ou relancer un échec ou une annulation. Le modèle doit être installé et activé. Un travail annulé conserve son audio et peut donc occuper du disque jusqu’à sa relance. Une version terminée reste immuable.

Par défaut, Nano et 2B attendent 15 secondes d’inactivité GNOME. Si le compteur est inaccessible, le diagnostic indique `IDLE_UNAVAILABLE`. Régler le délai à zéro pour désactiver ce seul contrôle. Les conditions d’alimentation, de CPU et de mémoire restent applicables.

#### Consolider avec Cohere Nano (facultatif, Linux x86-64)

Tiny est le seul profil actif par défaut. Après installation de Nano, vérifier que `ambient doctor --deep --json` indique `models.nano` à `true`. Dans **Réglages → Modèles CPU**, conserver **tiny** pour les partiels en direct, cocher **Cohere Nano** puis choisir **Transcription Nano → Mot à mot** (`verbatim`, par défaut, conserve les hésitations) ou **Nettoyée** (`clean`, réduit les répétitions et hésitations). Laisser **Transcription en direct** activée et cliquer sur **Appliquer** avant l’import ou la capture.

Nano traite les extraits finalisés localement sur CPU, sans envoyer l’audio à un service externe. Le mode choisi s’applique au démarrage du travail, sans relancer les travaux terminés. Les horodatages par mot sont des estimations relatives à chaque extrait. En cas de sortie vide, le travail est réessayé puis signalé en échec après trois tentatives. Vérifier l’extrait dans **Audio et versions** avant de le relancer. Pour revenir à Tiny seul, décocher Nano et 2B et appliquer. Les résultats existants sont conservés et les travaux Nano en attente restent suspendus.

Le [script d’installation](deploy/cohere.sh) vérifie les empreintes SHA-256 du moteur [CrispASR v0.8.61](https://github.com/CrispStrobe/CrispASR/releases/tag/v0.8.61) (MIT et notices tierces fournies) et des poids [Cohere Transcribe 2 Nano, conversion cstr GGUF Q4_K](https://huggingface.co/cstr/cohere-transcribe-2.0-nano-GGUF/tree/e6ea048e799a67d0d41085ccb48d72f34a6aaecb) (Apache-2.0). Seule l’installation nécessite de télécharger ces fichiers.

#### Fusionner ou scinder des sessions via l’API

`POST /api/v1/sessions/{id}/merge` avec `{"source_sid": 2}` ajoute le texte de la source sur une nouvelle ligne et conserve son journal pour consultation. `POST /api/v1/sessions/{id}/split` avec `{"pos": 3}` déplace le texte à partir du quatrième caractère Unicode vers une nouvelle session. Par exemple, pour `un\ndeux`, le second WAV suit « deux », que la coupure précède ou suive le saut de ligne. Les extraits sans ancrage restent dans la première session lors d’une scission.

Les travaux, résultats, versions et attributions de locuteur restent liés à leur extrait audio. Les deux opérations renvoient un conflit HTTP 409 si une session est encore active (moins de cinq minutes depuis sa dernière activité). Une scission au milieu des mots d’un même extrait est refusée pour éviter de rattacher le WAV au mauvais texte. Choisir une limite entre deux extraits.

Les changements de texte sont journalisés comme des modifications manuelles. Pour reprendre après une déconnexion, utiliser le dernier identifiant reçu dans `Last-Event-ID` sur `GET /api/v1/sessions/{id}/events`. Les clients peuvent relire la session pour retrouver les plages audio et les corrections après une opération structurelle.

### Exploitation

- Vérifier `pending_clips` dans `ambient doctor --json` après un redémarrage. Si le nombre persiste entre deux contrôles espacés de 15 secondes, conserver les répertoires concernés pour diagnostic local. Ils contiennent des données confidentielles.
- Configurer le client MCP de confiance en stdio, commande absolue `~/.local/bin/ambient` (développer le tilde), argument `mcp`. Les 11 outils en lecture seule donnent accès au contenu privé via REST. Le client qui les appelle peut communiquer ce contenu à son fournisseur. Lancer uniquement avec un agent autorisé.
- `ambient backup /chemin/neuf.zip` sauvegarde la base textuelle et les réglages sans clés ni pistes. `ambient restore /chemin/neuf.zip` exige une destination sans base. Restaurer uniquement une sauvegarde personnelle de confiance, puis lancer `ambient setup` dans cette racine. Les consentements distants et l’enregistrement sont désactivés dans la copie. Le ZIP reste confidentiel.
- `ambient support-bundle /chemin/diagnostic.zip` crée le rapport local : `doctor.json`, `workers.json`, une fenêtre bornée de journaux récents ré-expurgés (`logs.jsonl` si non vide, 30 minutes par défaut, `--logs-window=MINUTES` de 1 à 1440, bornée aussi en taille) et son manifeste `logs.json` (fenêtre demandée, couverture obtenue, statuts par service : ok, vide, absent, tronqué, erreur). Aucun fichier vide ne vaut collecte réussie. `--format=text` produit un export texte unique copiable dans un ticket (en-tête UTC, sections `BEGIN/END FILE` avec type, taille en octets et statut inclus/vide/ignoré/erreur/tronqué, même collecte et même expurgation que le ZIP). Exemples : `ambient support-bundle /tmp/diagnostic.zip --logs-window=60`, `ambient support-bundle /tmp/diagnostic.txt --format=text`. `ambient update` déploie `main` depuis les sources par défaut ; `--ref <sha|branche|tag>` choisit une révision. L’ancien canal release reste optionnel s’il est conservé. Aucune release n’est créée par l’installation. Ne pas essayer la mise à jour sur le poste réel avant validation (#89).
- `ambient compact [sid] [--json]` simule la compaction de l’historique des ops **sans aucune suppression** (#39, phase 1) : contrôle d’intégrité SQLite obligatoire (abandon sinon), inventaire par session et par origine, analyse des chaînes d’upgrades par ancre audio avec verdicts `candidate`/`blocked` et bloqueurs explicites (ops intercalées, traces `edit-request`, ancres chevauchantes), mesures d’économie projetée. `--apply` crée un snapshot vérifié sous `backups/compact/` (backup + `quick_check` + comptages de toutes les tables) puis **refuse** toute suppression (code de sortie 2) tant que la preuve d’équivalence du rejeu n’existe pas — analyse et obligations de la phase 2 dans [ADR-0039](docs/ADR-0039-ops-compaction.md).
- Nettoyage historique autonome et volontaire, procédure et limites dans [ALPHA.md](docs/ALPHA.md#nettoyage-historique). Ne jamais le lancer pour installer ou mettre à jour.

## Prérequis cibles

- Portable Ubuntu 26.04, 16 Go de RAM, CPU uniquement (aucun GPU exigé).
- Installation et services natifs dans l'espace utilisateur, accès réseau entrant limité à la boucle locale.
- Configuration client neuve ; les anciens déploiements sont nettoyés explicitement après export ZIP vérifié des transcriptions textuelles.
- Un seul dépôt et une seule release produit ; mises à jour depuis les sources GitHub via `ambient update`.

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

Le code original Ambient est sous [licence MIT](LICENSE), y compris les contributions historiques dont le mainteneur détient les droits. Les composants tiers conservent leurs licences propres. Voir [la matrice de provenance et les critères de validation](docs/VALIDATION_ALPHA.md).
