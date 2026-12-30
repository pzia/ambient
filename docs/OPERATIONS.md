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

ambient doctor (court, sans effet destructeur), --deep (tests audio/model explicites), --json (schéma stable), --llm (consentement selon politique), ambient logs, ambient support-bundle. Écran Administration avec contrôles par composant, alertes, journal filtrable, export JSON/ZIP, recommandations LLM à la demande.

Checks : versions système Python/SQLite/FTS, PipeWire/WirePlumber et appareils, services, disk/mount/permissions, intégrité DB, disponibilité et empreinte modèles, test transcription de référence, CPU/RAM, RTF/latence, workers, queue, retry/backoff, temps depuis dernier PCM, provenance et contrat API/UI, versions clientes. Code stable (ex. STORAGE.MOUNT_MISSING), sévérité info/warn/error, remediation, timestamps UTC, identifiants de corrélation job/session sans contenu textuel.

Logs structurés JSONL/journald : event, level, timestamp, component, ids, duration, error_code, version, détails expurgés. Pas de texte audio/transcript, prompt, pièces jointes, chemins privés complets, clés/API headers ou URL contenant credentials. Test de redaction incluant erreurs provider qui répercutent un prompt/secret ; rapport LLM réduit par défaut, aucun envoi silencieux. Analyse LLM propose, n'exécute pas de réparations arbitraires. Rapport local disponible sans réseau.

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

ambient update :
1. Lire dernière release stable (canal prerelease explicite), comparer versions, verrouiller l'update.
2. Télécharger artefact et vérifier checksum/provenance, arch/x86_64 et compat Ubuntu/Python, espace libre, extraction sûre sans traversal/symlinks dangereux.
3. Stage release + environnement de dépendances isolé ; vérifier installation et import avant bascule. Ne pas modifier venv en cours.
4. Enregistrer états Record/Live, services, config, jobs. Arrêter proprement, établir snapshot technique cohérent DB/config strictement nécessaire au rollback (distinct des sauvegardes utilisateur), effectuer migrations.
5. Bascule atomique du lien current, restart et vérification (doctor/health, contrat, migration, services). Configuration et données courantes conservées.
6. Si échec, rollback code + environnement + DB/config compatible, état service restauré ; éviter toute perte de données nouvellement saisies, bloquer mutation pendant la fenêtre de validation. Rapport précis. Si rollback impossible, conserver snapshot et arrêter en état sûr.
7. Nettoyer staging et snapshot temporaire selon succès ; conserver la release précédente pour retour sûr. Aucun nettoyage legacy ; locks et reprise après interruption.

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
