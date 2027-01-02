# Installation, exploitation, sécurité

## 1. Installation native et configuration

Une release GitHub contient le cœur versionné, le frontend compilé, le contrat OpenAPI, les scripts, manifestes de dépendances et d'assets. Un bootstrap vérifié installe les dépendances système nécessaires (PipeWire/WirePlumber, FFmpeg, outils), environnement Python isolé, service systemd utilisateur et UI statique. Aucun build Node requis sur le client final. Pas de sudo pour les services, pas d'écriture dans les paquets Python système, aucun Docker imposé. L'installateur doit être idempotent : nouvelle configuration, pas d'héritage automatique.

Commandes cibles : ambient setup, start, stop, restart, status, doctor, logs, backup, update, mcp, version, uninstall. Setup guide l'utilisateur : audio, ressources, stockage, téléchargement explicite des modèles et benchmark, providers distants facultatifs. Démarrage automatique à l'ouverture de session Ubuntu après configuration/activation. État de capture visible ; Record et Live indépendants ; aucune capture de test sans autorisation explicite.

Gestion des secrets : fichiers utilisateur mode 0600, répertoires 0700, permissions restrictives, secrets via références/variables et jamais retournés en clair par GET. UI masque les clés saisies et propose test du provider ; non-exportation dans rapport public, logs ou sauvegarde non secrète. Les paramètres métier sont stockés/validés par le backend avec schéma versionné ; configuration complète accessible via UI.

## 2. Espaces XDG et stockage déporté

Proposition de chemins par défaut (honorer XDG effectif) :
- ~/.config/ambient/ : configuration et secrets
- ~/.local/share/ambient/releases/ + current : installation atomique et releases
- ~/.local/share/ambient/hot/ : SQLite, FTS, staging persistant, queues
- ~/.local/share/ambient/models/ : modèles vérifiés (déportable)
- ~/.local/share/ambient/archive/ : audio/documents (déportable sur USB)
- ~/.local/state/ambient/ : états et exports de diagnostic
- $XDG_RUNTIME_DIR/ambient/ : IPC et buffers temporaires seulement
- ~/.local/bin/ambient : commande stable

Le spool des jobs non terminés est persistant (pas uniquement dans /run) pour reprise après redémarrage. SQLite, WAL et SHM restent locaux sur SSD. Toute écriture sur USB vérifie le montage attendu, l'identité du volume/point de montage et l'espace disponible avant utilisation ; éviter de créer silencieusement les fichiers dans le répertoire vide lorsque le support est démonté. Repli borné sur hot/ ; migration atomique par copie vers fichier temporaire, fsync, vérification checksum et rename, mise à jour DB puis suppression source seulement après succès. Pas d'ancres cassées en cas de déplacement.

Rétention audio 7 jours après traitement réussi (configurable) et pinning par session. Purge de saturation par ordre d'ancienneté parmi les éléments non protégés : aucun contournement du pin ; respecter les protections de jobs tant que possible. Si manque d'espace malgré purge éligible, état dégradé explicite et arrêt contrôlé de nouvelles captures si nécessaire. Éviter la disparition du seul exemplaire d'audio sans trace. Transcripts restent illimités ; export Markdown indépendant. Pas de NAS/S3 requis. Protection physique des volumes via chiffrement Ubuntu, pas de crypto applicative imposée.

Sauvegardes utilisateur manuelles uniquement : ambient backup ; copie SQLite cohérente (backup API SQLite), config non secrète, manifestes et choix de périmètre audio/documents. Tester restore sur nouvelle racine, pas d'écrasement silencieux. Documentation de restauration et contrôle de checksum.

## 3. Services et sécurité locale

Deux services principaux utilisateur ambient-core.service et ambient-api.service ; moteur/worker supervisé en enfant. L'API est réactive même en saturation STT, loopback uniquement, UI et API même origine ; MCP local stdio à la demande. Intégration bureau Ubuntu : indicateur de capture, pause/reprise et ouverture UI. Ne pas modifier/supprimer PipeWire ou WirePlumber en dehors des dépendances autorisées.

Durcissement systemd : NoNewPrivileges, PrivateTmp, Umask 0077, accès en écriture strictement aux répertoires nécessaires y compris emplacements déportés validés. Générer les drop-ins à partir des racines configurées ; ne pas neutraliser globalement le durcissement. CPU/mémoire des workers bornés ; adapter charge, suspend, batterie et retour secteur. Aucun processus ne maintient de lock de base lors d'inférence ou d'appel HTTP.

Contrôler Host/Origin et authentification locale des opérations sensibles, permissions strictes, pas de listener public, pas de CORS wildcard. Traiter textes, pièces jointes, résultats STT et logs comme des données non fiables ; aucun shell eval, aucune action automatique tirée d'un transcript. Les agents MCP sont explicitement autorisés ; lecture seule par défaut, pas de commandes destructives.

## 4. Diagnostic

ambient doctor (court, sans effet destructeur), --deep (tests audio/model explicites), --json (schéma stable), --llm (consentement selon politique), ambient logs, ambient support-bundle [--logs-window=MINUTES] [--format=zip|text]. Écran Administration avec contrôles par composant, alertes, journal filtrable, export JSON/ZIP, recommandations LLM à la demande.

Support bundle (#96/#135/#136/#157/#265) : ZIP local contenant doctor.json, workers.json, logs.jsonl (fenêtre bornée de journaux lue en priorité dans le store applicatif centralisé `logs/metro.db` #265, journald des services ambient-api.service et ambient-core.service en repli, 12 h par défaut depuis #265 — toute la rétention —, bornée en lignes et en octets, entrées normalisées en UTC puis ré-expurgées à la collecte y compris les métadonnées brutes) et logs.json (manifeste : source `store` ou `journald`, fenêtre demandée, couverture réellement obtenue, nombre de lignes, statuts par service ok/vide/absent/tronqué/erreur, toute troncature signalée — jamais silencieuse). Un journal vide ne produit pas de logs.jsonl : aucun fichier de 0 octet ne passe pour une collecte réussie. `--format=text` produit un export texte unique (même collecte et même expurgation que le ZIP via `bundle_parts`) : en-tête version/date UTC/fenêtre/politique d'expurgation, sections dans l'ordre README.txt, doctor.json, workers.json, logs.json, logs.jsonl, chacune délimitée par `=== BEGIN FILE <nom> | type | octets=<taille exacte> | statut=inclus|vide|ignoré|erreur|tronqué ===` et `=== END FILE <nom> ===` ; le compte d'octets lève l'ambiguïté d'un contenu contenant une ligne ressemblant à un marqueur, sans reformatage. Les fichiers binaires sont listés comme ignorés sans contenu. Aucun export intégral de journald ou de SQLite, aucun transcript, secret, jeton, audio ou chemin privé. #157 : les noms de périphériques (clés `capture.tracks`, `capture.wanted`, `capture_sources`, `ids.track` des journaux, sources configurées) sont remplacés dans tous les fichiers exportés par des alias déterministes `piste-N` cohérents dans tout le rapport ; le diagnostic local (API, CLI doctor, base) conserve les vrais noms.

Checks : versions système Python/SQLite/FTS, PipeWire/WirePlumber et appareils, services, disk/mount/permissions, intégrité DB, disponibilité et empreinte modèles, test transcription de référence, CPU/RAM, RTF/latence, workers, queue, retry/backoff, temps depuis dernier PCM, provenance et contrat API/UI, versions clientes. Code stable (ex. STORAGE.MOUNT_MISSING), sévérité info/warn/error, remediation, timestamps UTC, identifiants de corrélation job/session sans contenu textuel.

Évaluation de capture (#96/#153/#156/#175) : `capture_assessment` distingue arrêt volontaire (`capture_stopped`), démarrage (`capture_starting`, aucune trame lue ou bascule en cours), statistiques périmées (`capture_stale`, > 30 s sans publication — processus vraisemblablement arrêté), absence de source (`no_source`), disque plein (`capture_no_space`), énumération en échec (`capture_enum_error`), dégradé (`capture_degraded` : trames perdues, redémarrages, erreurs d'écriture), blocage total (`capture_blocked`, aucune trame dans la fenêtre de 4 s), **blocage partiel** (`capture_source_blocked`, #175 : une source muette au-delà de 4 s pendant que d'autres circulent), **perte d'une source** (`capture_source_lost`, #175 : une source configurée absente des sources voulues alors que d'autres capturent) et échec STT (`stt_failure`, capture saine mais jobs en échec). Seuils : fenêtre de fraîcheur par source `CAPTURE_FRAME_WINDOW_S = 4 s` (tick CLOCK_BOOTTIME de dernière trame publié par piste dans `capture.tracks.<nom>.last`), retrait d'une piste muette après 5 s par la boucle de capture (puis redémarrage compté dans `track_restarts`), péremption des statistiques `CAPTURE_STALE_S = 30 s`. Le détail par source est exposé dans `capture_sources` (statut `ok`/`starting`/`blocked`/`lost` + `silent_s`) ; une source fraîchement activée peut apparaître `lost` jusqu'à la publication suivante (~1 s), le statut se corrige seul. Scénario de validation terrain pour #89 : configurer deux entrées audio, vérifier `capture_ok` avec deux flux ; débrancher l'une des deux → `capture_source_lost` dans doctor, l'API, l'UI (alerte + libellé « source perdue ») et l'applet GNOME (icône d'avertissement, titre générique sans nom de source) ; rebrancher → retour à `capture_ok` ; couper le flux d'une source logique (source muette) → `capture_source_blocked` puis `capture_degraded` après retrait/redémarrage de la piste ; tout couper → `capture_blocked` ; désactiver Record → `capture_stopped`. Les causes #156 et les compteurs cumulés #155 sont conservés ; l'anonymisation #157 couvre les nouveaux porteurs de noms (`capture.wanted`, `capture_sources`).

Erreurs de jobs (#137) : `job_errors` dans doctor/API expose `by_code` (compteurs cumulatifs d'événements d'erreur par code stable — `TINY.EMPTY_TRANSCRIPT`, `TINY.TIMEOUT`, `TINY.NATIVE_EXIT`, `TINY.INVALID_JSON`, `TINY.SPAWN_ERROR`, `JOB.INFER_ERROR` — retries et échecs terminaux confondus, comme le journal), `last` (dernier événement : code, tentative, profil, job, horodatage, sans texte ni chemin) et `failed_tries` (distribution des `tries` des jobs `failed`). `jobs.tries` compte les tentatives d'inférence par job (échec terminal observé à `tries=3`) ; `workers.retry_count` (`workers.json`) compte les redémarrages de la boucle de supervision et ne prouve ni l'absence de crash du décodeur ni la santé de la preview. Expertise, faits mesurés et protocole de mesure restante (#89) dans [EXPERTISE-0137](docs/EXPERTISE-0137-tiny-failures.md).

Logs structurés JSONL/journald **et store applicatif centralisé** (#265, prérequis P-1 beta) : event, level, timestamp, component, ids, duration, error_code, version, détails expurgés. Chaque événement expurgé est persisté par double écriture dans `logs/metro.db` (SQLite WAL, répertoire 0700, partage entre les services api et core) en plus du JSONL stderr/journald (#96) — le store est requêtable et constitue la source primaire des exports. **Rétention < 12 h ET < 1 M entrées** (arbitrage mainteneur, voir [RETENTION.md](RETENTION.md)) : purge applicative automatique, âge puis volume, plus anciennes d'abord, throttlée à 1/min, horloge injectable pour les tests. Métriques continues : événement `METRIC.SYSTEM` échantillonné toutes les 60 s par les processus `api` et `core` (RSS, CPU, charge, files de jobs) ; journal API : événement `API.REQUEST` par requête (méthode, gabarit de route typé, code de statut, durée — jamais le chemin brut ni les corps) ; stderr natif des fils (ffmpeg, décodeurs STT) : drain continu mais **compteurs seuls** (`PROCESS.STDERR` : octets, lignes, code de retour), jamais de texte natif. Pas de texte audio/transcript, prompt, pièces jointes, chemins privés complets, clés/API headers ou URL contenant credentials. Test de redaction incluant erreurs provider qui répercutent un prompt/secret ; rapport LLM réduit par défaut, aucun envoi silencieux. `ambient doctor --llm [--out FICHIER]` produit une **préanalyse LLM agrégée et expurgée** (comptes par événement/code/composant, histogramme horaire, état de capture, files de jobs, workers, anomalies) — uniquement des agrégats, aucun message brut ni nom de périphérique — localement, sans réseau, et **refusée sans le consentement `allow_diagnostic`**. Analyse LLM propose, n'exécute pas de réparations arbitraires. Rapport local disponible sans réseau.

## 5. Nettoyage ancien déploiement — one-shot

Script autonome deploy/cleanup-legacy.sh (ou exécutable autonome avec bootstrap Python système) utilisable sans ancien Ambient et distinct de l'installateur et de la mise à jour. La décision utilisateur est purge immédiate après export vérifié, quand l'utilisateur invoque explicitement le mode purge. Un mode dry-run/inventaire existe ; le mode destructif nécessite un drapeau explicite, sans second dialogue interactif pour une exécution one-shot. Ne pas exécuter ce script en CI hors sandbox de test.

Étapes :
1. Inventorier services utilisateur legacy ambient-transcriber*.service et ambient*.service possédés par l'ancien projet, liens, timers, wrappers, processus identifiés par unités/chemin/exécutable, XDG config/data/state/cache/runtime, anciens chemins hot/cold/retained audio personnalisés lus dans config, releases/venv/UI, fichiers d'environnement et modifications précisément identifiées du shell. Si emplacement externe non déterminable ou propriété ambiguë, le signaler et demander chemin/validation explicites ; ne jamais élargir une glob dangereuse.
2. Arrêter/désactiver uniquement les unités legacy identifiées ; attendre la fin d'écriture, ne pas tuer ffmpeg ou PipeWire génériquement. Lire base(s) de façon cohérente (WAL/SHM, backup temporaire si nécessaire, aucune migration destructrice) ; découvrir schémas/exports legacy et générer transcriptions textuelles UTF-8/Markdown, y compris si plusieurs versions pertinentes, manifest avec source/version/session et nombre d'entrées. Pas d'audio ou secrets dans le ZIP.
3. Écrire ZIP hors des racines à supprimer, sur destination validée ; vérifier intégrité, lisibilité, manifest, compte attendu et checksum. Si une base illisible, export incomplet, destination pleine ou non prouvée, **arrêt avant purge** ; zéro suppression tant que l'export attendu n'a pas été vérifié. Rapport explicite si aucun texte trouvé.
4. Supprimer uniquement les éléments appartenant à Ambient et compris dans le plan résolu. Valider chemins contre racines autorisées, refus /, home entier, config système, disques entiers, liens symboliques hors racine, caches partagés, noms inconnus ; pas de rm -rf d'un répertoire partagé. Éviter races de montage et de chemin. Supprimer unités et enable links, recharger systemd ; conserver ZIP et checksum.
5. Afficher résultat, erreurs et éléments ignorés. Idempotent. Aucun nettoyage lors de ambient update.

Les archives historiques mentionnaient ~/.config/ambient-transcriber, ~/.local/share/ambient-transcriber, /run/user/<uid>/ambient-transcriber, ~/.local/bin/ambient-transcriber, ambient-transcriber.service et ambient-transcriber-api.service, ainsi que chemins audio hot/cold configurables. Cette liste est un point de départ, pas une autorisation de supprimer des espaces arbitraires ni des caches tiers.

## 6. Déploiement GitHub et mise à jour

Une version produit SemVer. Pour initialisation documentaire aucune release n'est publiée. Release taggée CI avec artefact backend+UI+contrat et dépendances/model registry verrouillés, checksum et provenance vérifiable (attestation/signature selon mécanisme retenu), changelog, sources/licences. Le client ne tire pas la branche main non vérifiée.

ambient update (canal `git`, défaut) :
1. Résout la revision GitHub : `main` par défaut, ou `--ref <sha|branche|tag>`.
2. Télécharge l'archive sources dans un répertoire temporaire, extraction sûre sans traversal.
3. Prépare un stage isolé ; détecte les composants modifiés et compile uniquement ceux nécessaires (frontend, backend).
4. Récupère les modèles déclarés par la source (`models/manifest.json`) avec versions, checksums SHA256 et licences.
5. Crée une sauvegarde technique (distincte des sauvegardes utilisateur) et un snapshot SQLite cohérent.
6. Vérifie `user_version=1` et compare `sqlite_master` ; applique transactionnellement les seuls ajouts de tables et d'index, puis refuse toute modification, suppression ou ajout d'un autre type d'objet.
7. Suspend la capture si active, arrête les services nécessaires.
8. Bascule atomique du lien current, redémarre les services dans leur état initial (actifs s'ils l'étaient, arrêtés sinon), puis actualise l’[extension GNOME](../gnome-extension/ambient-applet@ambient/README.md) déjà installée après validation, sans changer son activation.
9. En cas d'échec, rollback code + environnement. Les ajouts de schéma rétrocompatibles sont conservés car l'ancienne version ignore les nouvelles tables et index vides ; la sauvegarde technique reste disponible pour diagnostic ou restauration manuelle.
10. Applique la rétention des sauvegardes techniques : 3 versions antérieures maximum et 24 heures maximum, sans supprimer le snapshot du rollback en cours ni les sauvegardes utilisateur.

Ancien canal releases GitHub (conservé) :

```bash
ambient update --channel release [--prerelease]
```

### Bootstrap exceptionnel du 2026-12-31 (#142)

Une installation antérieure aux tables `job_versions`, `speaker_profiles`,
`speaker_assignments` et `workers` peut être bloquée par l'ancien updater avant
qu'il puisse activer le correctif. La table `workers` (#122) était créée
paresseusement : le correctif centralise son DDL dans `store.py`, partagé avec
`workers.py` et le bootstrap, sans assouplir la comparaison des schémas.
Ne pas supprimer `hot/db`. Utiliser le script one-shot
`deploy/bootstrap_schema_2026_12_31.py` uniquement avec le SHA de fusion du
correctif, dont le schéma de référence est embarqué dans le script.

1. Télécharger le script depuis ce SHA, puis faire un dry-run avec un chemin de
   sauvegarde neuf. Le dry-run n'écrit ni dans la base ni dans la sauvegarde.

```bash
SHA_DE_FUSION="coller-ici-le-sha-de-fusion"
curl -fL "https://raw.githubusercontent.com/pzia/ambient/$SHA_DE_FUSION/deploy/bootstrap_schema_2026_12_31.py" -o /tmp/bootstrap_schema_2026_12_31.py
python3 /tmp/bootstrap_schema_2026_12_31.py --backup "$HOME/ambient-avant-142.db"
```

Si le dry-run signale un objet modifié, supplémentaire ou inattendu, ne pas
appliquer et conserver la sortie pour diagnostic. Une base avec un `--db`
personnalisé doit être indiquée explicitement.

2. Arrêter les services, puis appliquer. Le script refuse des services actifs,
   crée la sauvegarde SQLite et refuse d'écraser un fichier existant.

```bash
systemctl --user stop ambient-api ambient-core
python3 /tmp/bootstrap_schema_2026_12_31.py --backup "$HOME/ambient-avant-142.db" --apply
```

3. Après succès du bootstrap, déployer le même SHA avec l'ancien updater, puis
   redémarrer les services seulement si la commande update réussit.

```bash
ambient update --ref "$SHA_DE_FUSION"
systemctl --user start ambient-api ambient-core
```

Ce bootstrap n'est pas nécessaire sur une installation déjà à jour ni après le
premier déploiement du correctif. Les updates suivants migrent automatiquement
les ajouts de tables et d'index pris en charge. La politique et ses limites sont
documentées dans [ADR-0142](ADR-0142-additive-schema-migrations.md).

## 7. CI

GitHub Actions : Python lock/lint/types/pytest (un seul collecteur, y compris tests fonctionnels), migrations, REST/OpenAPI généré et diff de contrat, **contrôle de compatibilité sémantique du contrat OpenAPI**, MCP tool tests, frontend npm ci/lint/types/tests/build, intégration navigateur, test release/install/update/rollback/cleanup dans isolat tmp/XDG, SBOM/provenance et analyse dépendances, permissions minimales. Aucune clé utilisateur ni action destructrice dans CI. Artifacts de release reproductibles. Tests CPU lourds et capture réelle : lane opt-in sur machine cible Ubuntu 26.04 (si runner standard indisponible, documenter lane réelle), benchmark sur données autorisées, pas de prétention de validation matérielle à partir de mocks. Voir ROADMAP.md.

### Contrôle de compatibilité du contrat OpenAPI

Le script `deploy/compare_contract.py` compare le contrat généré avec la baseline (branche par défaut) et détecte les ruptures sémantiques :

- **Ruptures (échec CI)** : chemins/opérations supprimés, paramètres requis ajoutés, codes de réponse supprimés, propriétés de réponse supprimées ou devenues requises.
- **Évolutions additives (acceptées)** : nouveaux chemins, nouveaux paramètres optionnels, nouvelles propriétés de réponse optionnelles.

```bash
# Comparison locale
python deploy/compare_contract.py ancien.json nouveau.json
# Code de sortie : 0 = compatible, 1 = rupture, 2 = erreur
```

Pour approuver intentionnellement une rupture, documenter la décision dans une ADR et mettre à jour la baseline.

### SBOM et provenance des artefacts

La release embarque un SBOM CycloneDX (`sbom.cdx.json`) généré par `deploy/generate_sbom.py` :

- **Dépendances Python** : extraites de `uv.lock`
- **Dépendances Node** : extraites de `frontend/package-lock.json`
- **Utilitaires natifs** : extraits de `deploy/Tiny.lock`

```bash
# Génération locale
python deploy/generate_sbom.py . sbom.cdx.json

# Vérification du SBOM dans l'archive
tar -xzf ambient-linux-x86_64.tar.gz sbom.cdx.json
python -c "import json; d=json.load(open('sbom.cdx.json')); print(f'{len(d[\"components\"])} composants')"
```

Le SBOM est inclus dans l'archive de release aux côtés des checksums SHA256 et de l'attestation de provenance GitHub.

### Gestion des clients MCP

Les clients MCP peuvent être enregistrés, listés et révoqués individuellement :

```bash
# Enregistrer un nouveau client (le token est affiché une seule fois)
ambient mcp-clients add mon-client
# → {"id": "...", "token": "..."}

# Lister les clients (sans les tokens)
ambient mcp-clients list

# Révoquer un client (effet immédiat)
ambient mcp-clients revoke <client_id>
```

Les clients sont stockés dans la table `runtime` (JSON) pour rester compatibles
avec le processus de mise à jour. Seuls les hash des tokens sont stockés,
jamais les tokens en clair. La révocation est effective immédiatement :
ancien token refusé, autres clients non affectés.

### Pièces jointes

L'import de pièces jointes est disponible via l'API REST :

```bash
# Upload et extraction
curl -X POST http://127.0.0.1:8765/api/v1/attachments \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@document.pdf"

# Liste des pièces jointes
curl http://127.0.0.1:8765/api/v1/attachments \
  -H "Authorization: Bearer $TOKEN"

# Récupérer le texte extrait
curl http://127.0.0.1:8765/api/v1/attachments/{id} \
  -H "Authorization: Bearer $TOKEN"
```

**Formats supportés** : TXT, Markdown, EML, PDF, DOCX, ODT.

**Sécurité** :
- Taille maximale : 50 Mo
- Texte extrait maximal : 10 Mo
- Extraction XML sûre (pas d'entités externes — defusedxml)
- PDF parsé sans exécution JavaScript (pypdf)
- Stockage dans la table `runtime` (compatible updater)

## 8. Passer de l’alpha.1 installée à l’alpha.2

Le déploiement desde les sources se fait avec la commande unique `ambient update`.

1. Suspendre **Enregistrer**. Vérifier que les modifications sont enregistrées, que la file est vide et que `pending_clips` vaut zéro. Fermer les onglets Ambient. Garder les variables XDG de l’installation initiale.

```bash
ambient version
ambient doctor --deep --json
```

2. Lancer la mise à jour vers la revision souhaitée (SHA de fusion, branche ou tag) :

```bash
ambient update --ref <sha-de-fusion-alpha2>
```

Sans `--ref`, `ambient update` déploie `main`. La commande :
- télécharge les sources dans un stage isolé,
- compile uniquement les composants modifiés,
- récupère les modèles déclarés avec checksums et licences,
- crée une sauvegarde technique et un snapshot SQLite,
- vérifie la compatibilité du schéma,
- suspend la capture, bascule atomiquement, redémarre les services dans leur état initial,
- retourne automatiquement en arrière en cas d’échec.

3. Vérifier `2.0.0-alpha.2`, deux services actifs, une base intègre, Tiny disponible, puis rouvrir l’interface et contrôler les anciennes sessions ainsi que le volume d’archives dans les réglages.

```bash
ambient version
systemctl --user is-active ambient-api ambient-core
ambient doctor --deep --json
ambient open
```

5. Pour revenir à l’installation initiale après une bascule réussie, suspendre la capture et fermer les onglets. La version précédente est conservée dans `releases/`. Le retour arrière restaure le code, l’environnement, les services et le schéma via le snapshot technique. Ne pas restaurer une ancienne base par-dessus les nouvelles corrections.

```bash
ambient update --ref <sha-de-la-version-initiale>
```

## 9. Vérifier la continuité et la latence de l’alpha.2

### Référence synthétique, sans microphone

Réutiliser les deux WAV synthétiques français de l’alpha.1 et leurs références UTF-8. Le script utilise une base temporaire indépendante et le modèle Tiny installé. Pour comparer deux versions, conserver exactement les mêmes fichiers et conditions de charge.

```bash
(
  set -eu
  disk="/run/media/$USER/KDATAS"
  mountpoint -q "$disk"
  cd "$disk/Work/ambient-v2"
  bench="$disk/Ambient-2/benchmarks"
  py="${XDG_DATA_HOME:-$HOME/.local/share}/ambient/current/.venv/bin/python"
  for name in court.txt court.wav reference.txt test.wav; do
    test -s "$bench/$name"
  done
  REFERENCE="$bench/court.txt" PYTHONPATH=. "$py" tests/smoke.py "$bench/court.wav" tiny
  REFERENCE="$bench/reference.txt" PYTHONPATH=. "$py" tests/smoke.py "$bench/test.wav" tiny
)
```

Comparer `empty_clips` à `clips` et vérifier `recognized_words` avant d’interpréter WER, CER et RTF. Si tous les extraits sont vides, la reconnaissance a échoué même si le calcul est rapide. Un RTF de 0,4 indique environ quatre secondes de calcul pour dix secondes d’audio. Il ne prédit pas quand le premier mot apparaîtra à l’écran. Le benchmark sur fichier ne reproduit pas les coupures de la capture en direct.

### Essai volontaire sur le poste

1. Dans **Réglages**, sélectionner seulement le microphone, Tiny et la transcription en direct. Ouvrir **Paramètres avancés** pour contrôler le volume d’archives et le diagnostic. Désactiver les envois distants, appliquer et relever l’état initial avec `ambient doctor --deep --json | python3 -m json.tool`.
2. Dans un endroit calme, avec l’accord de toute personne audible, enregistrer 30 secondes de parole fictive continue. Dire « repère un », « repère deux » et « repère trois » vers 8, 16 et 24 secondes sans marquer de pause volontaire. Observer si le texte progresse au-delà de chaque repère. Corriger un mot au clavier pendant l’arrivée des résultats et ajouter une ligne `! contrôle`.
3. Suspendre la capture, attendre la fin des traitements et relancer exactement le même diagnostic. Vérifier que les compteurs de traitements Tiny avancent et que `pending_clips` revient à zéro. Comparer les valeurs de `tiny_empty` avant et après. Ce compteur cumule les traitements Tiny terminés sans texte final dans toute la base, anciennes sessions comprises. Une hausse mérite une vérification audio locale.
4. Recharger la page et vérifier que la correction et la note persistent. Placer le curseur près d’un repère, utiliser **Écouter** ou **Ctrl+Espace**, puis tester précédent et suivant dans **Audio et versions**. Un seul lecteur doit permettre de parcourir les extraits disponibles. L’association texte–audio reste approximative. Contrôler que le panneau rapide reste lisible et que les réglages avancés restent accessibles au clavier.

Dans `latency_ms`, `first_partial` mesure le délai du début de la fenêtre au premier texte provisoire non vide. `tiny_final` mesure le délai de la fermeture du segment au résultat Tiny final non vide, attente de traitement comprise. Ces durées excluent l’affichage dans le navigateur. Chaque série conserve au maximum 100 observations en millisecondes. `count` indique l’effectif, `last` la dernière mesure, `p50` la médiane et `p95` le 95e centile. À saturation, le compteur reste à 100. Une valeur nulle au sens JSON indique l’absence de mesure. Les traitements repris après redémarrage peuvent être dépourvus de chronométrage. Un essai court ne qualifie ni le p95 ni l’endurance.

Pour vérifier les durées des WAV déjà archivés, attendre le transfert puis lancer ce comptage. Le niveau unique exclut le répertoire benchmarks. Les sessions précédentes peuvent contribuer au total.

```bash
disk="/run/media/$USER/KDATAS"
mountpoint -q "$disk" && find "$disk/Ambient-2" -maxdepth 1 -type f -name '*.wav' \
  -exec ffprobe -v error -show_entries format=duration -of csv=p=0 {} \; \
  | sort -n | uniq -c
```

Un grand nombre de segments de huit secondes indique des coupures à la durée limite. Pour distinguer un problème de capture d’une sortie vide ou d’un affichage tardif, comparer localement l’écoute, les compteurs et les repères. En cas de retour de test, communiquer uniquement des mesures agrégées et les symptômes. Garder privés les pistes, textes, journaux complets, URL d’ouverture et jetons.

## Benchmark reproductible multi-profils (#200)

Avec FFmpeg et les moteurs installés, lancer `ambient bench`. Cette commande
télécharge le petit corpus synthétique public `fr-en` dans un dossier
temporaire et mesure les profils sélectionnés dans les réglages. Sans base
existante, le profil par défaut est Tiny. La commande affiche le dossier des
rapports sur stderr et le résumé JSON sur stdout. Utiliser un dossier de
sortie distinct par campagne pour conserver les rapports précédents.

```bash
ambient bench --list-sources
ambient bench --source fr-en --profiles tiny,nano --output ./bench-fr-en
ambient bench --source fr-vits-nc --profiles tiny,nano --output ./bench-fr-nc
ambient bench --source fixtures --profiles tiny --output ./bench-hors-ligne
ambient bench --simulated --profiles tiny,nano --output ./bench-ci
```

### Sources publiques vérifiées le 2 janvier 2027

| Option | Provenance et licence | Sélection |
| --- | --- | --- |
| `--source fr-en` (par défaut) | [Atufa, codeswitch-fr-en-kyutai-stt](https://huggingface.co/datasets/Atufa/codeswitch-fr-en-kyutai-stt/tree/62c58248585038f930e6abea5dbbc7fcaf167b29), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 8 extraits Edge TTS, 208,248 s. Les voix humaines VoxPopuli 01 et 03 sont exclues. Références automatiques corrigées, champ `text` de `train_metadata.jsonl`. |
| `--source fr-vits-nc` | [nprak26, Synthetic Multilingual Speech ASR](https://huggingface.co/datasets/nprak26/synthetic-multilingual-speech-asr/tree/1452d40b8bc51508307201d43185dcf4886bef2e/fr), [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/), **usage non commercial uniquement** | 5 phrases françaises VITS, 17,292 s. Seuls les WAV 0 à 4 ont une référence `ref_text` dans `fr/manifest.jsonl`. |
| `--source fixtures` | Génération locale Ambient, CC0 | Silence et deux tons pour tester la chaîne sans réseau. |

Les deux sources distantes utilisent des révisions fixes. Les SHA-256 du
JSONL et des WAV d’origine sont contrôlés **avant** conversion locale en WAV
PCM 16 bits mono à 16 kHz. Chaque fichier audio est limité à 8 Mio et 60 s.
Les erreurs de téléchargement, d’intégrité et de conversion interrompent
la campagne sans bascule sur des données simulées. Aucun script du corpus
n’est chargé. Aucun poids de modèle n’est téléchargé. Les démons ne
déclenchent jamais cette opération. `--simulated` seul reste hors ligne et
utilise les fixtures. Si une source publique est explicitement sélectionnée
avec cette option, seuls les moteurs sont simulés.

### Common Voice et autres corpus

[Common Voice Scripted Speech 28.0 FR](https://mozilladatacollective.com/datasets/cmxnx2e4900g107o0qec27lcb)
contient de la parole humaine, sous CC0. L’archive de 28,59 Go est distribuée
par Mozilla Data Collective selon ses conditions d’accès. Une fois le jeu
obtenu et extrait localement, indiquer le dossier français contenant
`test.tsv` et `clips/`. Ambient traite les 20 premières lignes au maximum,
dans l’ordre, et conserve uniquement les références nécessaires au calcul.
Aucun identifiant de locuteur n’est exporté. Conserver la version du jeu
avec les résultats pour reproduire une campagne.

```bash
ambient bench --common-voice /chemin/vers/fr --output ./bench-cv
ambient bench --corpus /chemin/vers/corpus-ambient --output ./bench-local
```

Choisir une seule entrée. `--corpus` lit un dossier au format Ambient.
`--corpus-url URL` reste réservé à un ZIP Ambient avec `manifest.json` à
la racine et SHA-256 des fichiers. Les tailles téléchargée et décompressée
sont plafonnées à 200 Mio chacune. Une page de catalogue ou une archive
Common Voice brute ne peut pas servir de ZIP Ambient.

### Interprétation et isolation

La configuration est lue en lecture seule. La base, les jobs et le spool
du benchmark sont temporaires. Les contrôles de ressources restent actifs.
Les modèles manquants ou préemptés sont signalés par `blocked`, les erreurs
techniques par `failed` et les profils non demandés par `not_run`.
Vérifier le nombre de segments exécutés avant de comparer les scores.

`bench.json` contient les empreintes du manifeste, des segments et des
moteurs locaux, les scores par extrait et les agrégats. `rapport.md` donne
la synthèse. Le temps CPU concerne les processus enfants terminés et le pic
RSS est cumulatif. Un rejet Tiny compte comme inférence exécutée. Le score
porte sur l’hypothèse brute du premier essai et `quality_code` précise le
rejet. Les résultats simulés portent `simulated: true`.

Les deux corpus synthétiques servent à l’intégration et aux essais de
robustesse. Les alternances de langue et les références automatiques limitent
l’interprétation du WER. Aucun de ces essais ne remplace le corpus humain
indépendant de #90, la comparaison de #185 ni l’endurance sur cible de #32.

## TinyASR et continuité de la transcription (#227)

### Installation et retour arrière

La révision candidate est [82df8aa](https://github.com/dkaraush/tinyasr/commit/82df8aaa266baacd80f54f80459028dd24e55b31).
Elle garde l’API C 10 et les poids FR-DE et Silero de la référence
[c2e03f2](https://github.com/dkaraush/tinyasr/commit/c2e03f26442ab2e4b9e14c3919a85eede2f86d84).
Elle complète le silence initial de la seconde passe et compare le décodage
à plusieurs hypothèses au décodage glouton sur les chemins RNN-T et TDT.
La source indiquée par le catalogue décrit la construction proposée. La mise
à jour d’Ambient seule ne remplace pas un exécutable existant.

Après sauvegarde, capture suspendue et services arrêtés, conserver une copie
privée des fichiers `tiny`, `tiny.sha256`, `fr-de.tzf`, `silero_vad.onnx` et
`LICENSE.tiny` du répertoire `${XDG_DATA_HOME:-$HOME/.local/share}/ambient/models`.
Depuis les sources validées, exécuter `bash deploy/tiny.sh`. Le script vérifie
les poids décompressés avant remplacement. Contrôler `sha256sum -c tiny.sha256`
dans le répertoire des modèles, relancer les services et vérifier
`ambient doctor --deep --json`. Pour revenir en arrière, arrêter les services,
restaurer ensemble ces cinq fichiers et la version précédente d’Ambient,
puis refaire les contrôles. Conserver la base, les corrections et les enregistrements.
L'ancien exécutable ignore le réglage de largeur de recherche.

### Lecture des diagnostics

Le délai de 12 secondes s’applique à chaque envoi et réception de la preview.
Une réponse JSON vide atteste que Tiny répond. Elle ne signifie pas que le
texte progresse. Après expiration, la preview rejoue au plus une fois le début
de l’extrait dans une nouvelle session. Un second blocage arrête cet aperçu.
La capture et la finale durable restent indépendantes.

La finale examine le PCM avant ajout de bruit, sans le préfixe artificiel de
la référence audio. Les horodatages conservés restent relatifs au WAV.
Le contrôle rapproche les mots définitifs des partiels répétés sur deux
instantanés consécutifs à 160 ms près et des mots observés lors des essais
précédents. Un témoin isolé à plus de 500 ms des mots conservés doit être
corroboré par trois trames actives à ±240 ms. Une plage sans mot cumulant 1,2 s de trames actives (40 ms,
RMS ≥ 180) hors marge de 300 ms peut également déclencher une reprise.
Ces seuils sont provisoires. Une voix faible peut échapper au contrôle,
du bruit variable peut le déclencher, et une substitution à temps égal peut passer.

Dans `job_errors` et les journaux, distinguer les codes suivants.

- `TINY.EMPTY_TRANSCRIPT` indique une finale vide avec indices vocaux.
- `TINY.INCOMPLETE_TRANSCRIPT` signale une perte de couverture probable.
- `TINY.STATIONARY_SIGNAL` signale un niveau presque constant sur une plage
  sans mots. Le contenu vocal reste incertain.

Le premier essai utilise la largeur 4 et le PCM propre. Sur les essais
synthétiques français de #227, ajouter le bruit dès le début augmente les
suppressions sur le cas long et le WER sur le cas avec pause. Le deuxième
essai conserve le bruit historique RMS 12 de #48 avec la largeur 1.
Le troisième essai reprend le PCM propre en largeur 4. Ce dernier essai ouvre une nouvelle session au milieu
des pauses d’au moins 320 ms, après au moins deux secondes par portion.
Il traite chaque échantillon une fois, sans recouvrement, en ajoutant 320 ms
de silence avant chaque portion. Les mots sont recalés sur le WAV et les
portions partagent le même délai de 180 s. Sans pause, il rejoue le WAV
entier. Aucun mélange des hypothèses des différents essais. Les erreurs
techniques ne changent pas la stratégie acoustique. La limite globale reste
trois essais. En cas de doute persistant, le job échoue sans publier les
partiels. Les événements locaux `tiny_attempt` conservent les essais précédents.
Les nouvelles tentatives ne modifient pas les fichiers audio.

### Comparaison reproductible

Dans un environnement de test Ubuntu avec Rust, un compilateur C, Python,
les dépendances du projet, eSpeak NG et FFmpeg, lancer depuis la racine
`PATH="$PWD/.venv/bin:$PATH" bash deploy/bench_tiny.sh`. Cette commande
télécharge explicitement les deux révisions et leurs poids dans des
installations temporaires. Elle réutilise le calcul WER/CER de `ambient bench`
et compare les mêmes signaux synthétiques, un thread pour le binaire direct,
largeurs 1 et 4, RMS 0 et 12, puis le job durable et la preview en temps réel.
La pause ajoutée dure 740 ms en plus du silence produit par le synthétiseur.
Le bruit stationnaire est un signal aléatoire déterministe à ±600 sur 2 s.
Un rejet pour signal stationnaire est attendu en l’absence de mots.
Le RTF des jobs cumule les calculs des essais, hors délai entre les reprises.
Les lignes DIRECT, ATTEMPT et JOB donnent les mesures par cas. La mémoire indiquée
est le pic cumulé des processus enfants. Le p95 par job sur un à trois essais
ne mesure pas l’endurance. Le champ `quality_code` de `ambient bench` en mode
réel permet de distinguer les rejets de la première passe des erreurs techniques.

Pour #137 et #89, reproduire sur le poste cible avec le corpus autorisé
#90, notamment parole continue au-delà de 30 s, pauses, bruit et reprises.
Rapporter les omissions et fausses alertes par extrait, les expirations,
les doublons, les coûts CPU/RSS et les latences p95 par session. Ne diffuser
que des mesures agrégées. Le contrôle synthétique ne valide pas la qualité
sur voix naturelle. Les options de #228 restent conditionnelles.

## Corrections et contexte TinyASR (#232)

Dans **Réglages → Glossaire**, consulter les suggestions avec leurs nombres
de corrections et de sessions. Corriger une lettre de « Dupont » en « Dupond »
propose les deux mots entiers. Les insertions et suppressions internes sont
prises en compte, par exemple « Bois » corrigé en « Blois ». Les retouches
successives sur le même passage sont regroupées. Annuler la correction
avant validation retire l’observation. Les propositions restent des indices
lexicaux et peuvent inclure des reformulations.

- **Accepter** inscrit la forme validée dans le glossaire permanent.
  **Rejeter** écarte les occurrences regroupées. Une nouvelle correction
  ultérieure peut constituer une nouvelle observation.
- Les observations commencent à la mise à jour. Les anciennes opérations
  sans date de correction ne sont pas réimportées. Les décisions déjà
  enregistrées et les termes du glossaire restent acquis.
- La fenêtre locale couvre au plus 30 jours, 64 observations par session
  et 128 sessions. La maintenance supprime les enregistrements expirés.
  Une suppression en attente de ressaisie expire après 15 secondes.
  Le journal de révision conserve sa durée de vie indépendante.
  Aucun audio supplémentaire, appel LLM ni envoi distant.

### Utiliser le glossaire pour la reconnaissance

Reconstruire le binaire avec `bash deploy/tiny.sh` selon les précautions
de la section TinyASR. Vérifier la prise en charge avec
`"${XDG_DATA_HOME:-$HOME/.local/share}/ambient/models/tiny" --supports-context`
qui doit afficher `context-v1`. Une ancienne version peut encore transcrire
mais ignore les termes. Dans Réglages, cocher **Favoriser les termes validés
dans TinyASR**, puis **Appliquer**. Décocher pour revenir au décodage habituel.
L’option est désactivée initialement.

Le moteur reçoit à la prochaine session de décodage la correction validée
ou, à défaut, le terme lui-même. Les entrées les plus récemment ajoutées
sont prioritaires, dans la limite de 32 formes distinctes et 2 048 octets.
Les formes longues (plus de six mots ou 100 caractères) sont exclues.
Le transfert passe par un descripteur mémoire anonyme. Les mots ne figurent
ni dans les arguments ni dans les journaux. TinyASR favorise des termes
rares lors du redécodage complet, y compris dans le flux de prévisualisation.
Il peut ignorer les mots fréquents ou proposer un homophone erroné.
Aucun remplacement automatique du texte existant.

### Mesurer le bénéfice sur les mêmes extraits

Avec un glossaire renseigné et TinyASR reconstruit, lancer par exemple

```bash
ambient bench --profiles tiny --compare-glossary --source fr-en --output ./bench-lexique
```

Le benchmark effectue deux passes sur le même PCM, d’abord sans contexte,
puis avec les termes validés, indépendamment de la case des réglages.
Le benchmark normal reste sans contexte. L’option exige une inférence
réelle et ne transmet aucun terme à la source publique. Pour rester hors
ligne, remplacer `--source fr-en` par `--corpus /chemin/vers/corpus-ambient`.
Comparer dans `rapport.md` les WER, CER, RTF et occurrences de termes
retrouvées ou en trop après normalisation. `bench.json` contient les
détails par extrait sous `profiles` et `glossary_comparison.with_context`.
Vérifier les statuts et les rejets avant de conclure. Les mesures portent
sur la première tentative de finale et ne mesurent pas la latence du direct.
