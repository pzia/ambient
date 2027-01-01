
# Rapport de développement 2.0.0-alpha (état alpha.2)

Cette branche vise la revue et les essais sur données fictives. Aucun tag ni déploiement stable. Le mainteneur a choisi la licence MIT pour le code original. Le README indique la préversion courante ; ce rapport conserve les preuves de l’alpha.2 et ne prétend pas revalider matériellement les livraisons postérieures.

## Synchronisation du backlog au 31 décembre 2026

- Les correctifs #74, #76 et les correctifs longs segments de #48 sont fusionnés. Le regroupement des extraits courts #75 est également fusionné sur `main`, tandis que son ticket reste ouvert pour validation et clôture.
- Les lacunes de validation, qualité, diarisation, calibration, configuration UI, glossaire, correction LLM et supervision sont désormais tracées dans #89 à #96.
- L’index actif P0/P1/P2 est synchronisé dans ROADMAP.md. Les présentes mesures alpha.2 ne sont pas présentées comme des validations des changements postérieurs.

## Retour des premiers essais et portée de l’alpha.2

L’alpha.1 quittait la prévisualisation après le premier texte exploitable. Les huit secondes sont la durée maximale d’un segment de capture. Un extrait de cette durée ne prouve ni une perte de trames ni un silence. La régression de 25 secondes vérifie que les segments successifs contiennent toutes les trames synthétiques, dans l’ordre.

L’alpha.2 réessaie de prendre le créneau de prévisualisation pendant l’extrait, assemble les mots confirmés et le texte provisoire Tiny v10, puis met à jour le passage tant qu’il reste intact. Le test du créneau occupé utilise un sous-processus de test. L’éditeur garde la priorité sur toute substitution automatique. Le lecteur est commun aux extraits et les options de diagnostic et stockage se trouvent sous **Réglages → Paramètres avancés**.

La vérification sur données synthétiques avec le moteur natif a donné dix mots pour la phrase courte et trois sorties finales vides sur trois extraits importés de la séquence longue. La correction de l’affichage ne résout pas la détection acoustique dans ce dernier cas. Aucun gain de latence sur le poste cible n’est encore établi. Voir [mise à niveau, retour arrière et protocole de vérification](OPERATIONS.md) aux sections 8 et 9. Ne pas confondre le RTF d’un fichier avec le délai ressenti pendant la saisie.

## Décisions et audit de reprise

| Domaine | Choix | Justification |
|---|---|---|
| Capture | Adapter la commande de audio.py | FFmpeg continu via la compatibilité Pulse de PipeWire, une piste par source choisie, redémarrage si les trames cessent. |
| VAD | Conserver vad.py et six tests | Backend MIT, attribution dans ambient/LICENSE.vad. Trames mono 16 kHz de 20 ms, coupure à 8 s, contexte désactivé pour éviter la duplication. |
| Stockage | Réécrire schema.py et retention.py | SQLite WAL local, identifiants immuables, FTS5, ancrages indépendants du chemin. Conservation des fichiers en attente. |
| Jobs | Adapter le principe des checkpoints de batch_progress.py | Une unité par extrait et modèle, claim sous BEGIN IMMEDIATE. Un seul cœur sous systemd. Reprise des jobs running au démarrage, trois tentatives, aucun verrou pendant l’inférence. |
| Édition | Réécrire | Aucun code UI historique réutilisé. REST versionné, opérations, CodeMirror et SSE par session. |
| Nettoyage | Réécrire après lecture du schéma v25 | Outil Python autonome. Inventaire par défaut. Refus des racines ambiguës. |

La configuration et les jobs SQLite constituent l’IPC entre services. L’API ne charge aucun poids. Les enregistrements débutent uniquement après choix des sources et activation. Une veille supérieure à cinq minutes produit une nouvelle session. Les pistes identiques à moins d’une seconde sont dédupliquées par empreinte exacte pour le STT. Aucune corrélation acoustique approximative.

Les offsets REST comptent les points de code Unicode après normalisation des retours de ligne en LF dans CodeMirror. Chaque opération porte sa révision, un identifiant unique, une position, le texte attendu et l’insertion. Le moteur ne remplace qu’un extrait intact, toujours associé au même audio. Un chevauchement humain bloque le remplacement et le brut reste consultable. La reprise SSE suit le numéro de révision. Le brouillon survit au rechargement du même onglet via sessionStorage. En cas de conflit, sauvegarder dans une nouvelle session avant de fermer l’onglet. Une panne du navigateur peut faire perdre les frappes non acquittées.

Les noms confirmés sont des alias locaux avec casse normalisée, sans empreinte vocale. Les tags acceptent les caractères de mot Unicode séparés par des points ou tirets. Une ligne commençant par une barre oblique inverse puis ! reste du texte. Les ancrages après édition sont approximatifs. Aucun exemple n’est validé pour apprentissage.

## Reprise après interruption

La capture et l’import utilisent un journal local par extrait dans `hot/pending-<identifiant>`. Le manifeste contient la source, le début, la durée, l’identifiant éventuel de session importée, les profils choisis à la capture et le SHA-256 du WAV. Les fichiers et répertoires sont synchronisés sur disque. Un lien physique dans le même système de fichiers publie le WAV sans écraser un fichier existant. La transaction enregistre l’extrait et ses jobs avant de retirer les fichiers temporaires. Ce mécanisme nécessite un volume local acceptant les liens physiques et les verrous de répertoire.

Au démarrage du cœur puis lors de la maintenance, la reprise vérifie les fichiers, ignore les écritures verrouillées et traite les enregistrements récupérables dans l’ordre temporel. L’identifiant d’extrait sert aussi à retrouver le partiel déjà corrigé. Les travaux déjà validés ne sont pas recréés. Une empreinte incorrecte ou un fichier incomplet laisse le répertoire en place. Le diagnostic `pending_clips` compte aussi les écritures en vol. Il faut vérifier la persistance du signal. Les WAV orphelins datant d’une installation antérieure sans manifeste ne sont pas attribués automatiquement.

Le test `tests/test_spool.py` interrompt un processus sur une base temporaire avant et après le commit, puis rejoue deux fois la récupération. Il vérifie le contenu du WAV, les profils initiaux, l’unicité de la session, de l’extrait, du job et de l’ajout de texte. Les autres cas couvrent un lien manquant, un WAV tronqué, un import, une reprise tardive et une correction sur partiel. Il reste possible de perdre une fenêtre VAD en mémoire ou un WAV dont l’écriture n’était pas terminée. Une coupure électrique physique n’a pas été testée.

## Travaux et permissions

L’annulation d’une inférence active passe par `cancelling`. Le worker vérifie la demande avant d’écrire un résultat, de compter un échec ou de replacer le travail en attente. Au redémarrage, les annulations sont confirmées et les autres tâches interrompues retournent dans la file. La relance explicite réutilise le job. Une annulation maintient la protection de rétention de l’audio.

Le compteur global GNOME Mutter est lu par gdbus, sans lecture des frappes. Une sonde indisponible bloque les modèles lourds quand le seuil est positif. Les sondes ont un délai maximal de 800 ms et s’exécutent hors transaction. Les tests simulent l’activité et la préemption. Le benchmark lancé explicitement désactive le seuil d’inactivité dans sa base temporaire.

La CLI fournit au serveur MCP un jeton distinct dérivé du secret d’installation. REST limite ce jeton aux lectures de statut, liste, recherche, transcription, versions brutes et documents. Les mutations, les paramètres, les périphériques, les événements et les pistes audio sont refusés. La portée reste commune aux sessions du même utilisateur. Cette séparation ne protège pas contre un programme disposant déjà des droits de lecture du compte Linux.

## Provenance et essai CPU

### Modèles : installation et activation (#93)

L'installation et l'activation des modèles se font **sans CLI obligatoirement** :
la page « Catalogue des modèles » des réglages (UI) et la CLI `ambient models`
partagent les mêmes services métier (`ambient.model_catalog`).

- `ambient models` / `ambient models list [--json]` : catalogue, licence,
  source, état installé/vérifié, profil actif.
- `ambient models install <profil>` : installation sur **action explicite**
  uniquement, checksum SHA-256 vérifié, écriture atomique ; aucun
  téléchargement implicite. Profils installables : `nano`, `2b`, `small`,
  `turbo`.
- `ambient models activate <profil>` / `deactivate` : activation dans les
  profils de `Settings.profiles`, refusée si le profil installable n'est pas
  installé et vérifié.

**Exceptions CLI arbitrées (#93)** : `tiny` est construit depuis les sources
(`deploy/tiny.sh`, toolchain Rust) et `parakeet` requiert `pip install
sherpa-onnx` plus le modèle INT8 NVIDIA dans `models/parakeet/` ; ils ne sont
pas installés par téléchargement depuis l'UI. Les opérations courantes
(installation des poids téléchargeables, activation) sont toutes disponibles
depuis l'UI.

| Composant | Origine et verrou |
|---|---|
| TinyASR FR-DE INT4 | [dkaraush/tinyasr](https://github.com/dkaraush/tinyasr/tree/c2e03f26442ab2e4b9e14c3919a85eede2f86d84), Apache-2.0, API Rust/C 10, VAD Silero MIT. Script tiny.sh, empreintes décompressées dans jobs.py. |
| Nano et 2B | GGUF Q4_K de [cstr](https://huggingface.co/cstr), modèles Cohere Transcribe 2 sous Apache-2.0 selon les fiches. Révisions et SHA-256 dans cohere.sh. |
| Exécution | [CrispASR v0.8.61](https://github.com/CrispStrobe/CrispASR/releases/tag/v0.8.61), binaire Linux x86_64 CPU, MIT et notices tierces de l’archive. |
| Référence | Whisper Large-v3-Turbo Q5_0, MIT, [conversion whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp), verrou dans turbo.sh. |
| Application | uv.lock et frontend/package-lock.json. Les utilitaires Ubuntu suivent les correctifs de la distribution. Aucun modèle dans Git. |

Test de fonctionnement sur une seule phrase synthétisée localement par eSpeak NG (espeakng-loader 0.2.4), mono 16 kHz, 3,28 s. Référence « Bonjour, nous allons vérifier la transcription en français aujourd'hui. » Normalisation en minuscules sans ponctuation, espaces compris pour CER. Deux threads demandés, démarrage du processus inclus. Machine cloud Debian limitée à deux CPU et 8 Gio. Une autre inférence Whisper et des compilations se sont chevauchées avec l’essai. L’état batterie étant inaccessible, la fonction d’admission a été forcée dans le processus de test uniquement.

| Moteur | WER | CER | RTF observé |
|---|---:|---:|---:|
| TinyASR | 40 % | 29 % | 0,92 |
| Nano | 0 % | 0 % | 8,70 |
| 2B | 0 % | 0 % | 16,19 |
| Whisper Turbo quantifié | 0 % | 0 % | 25,51 |

Les trois derniers dépassent largement la durée audio sur cet essai à froid. Ces résultats vérifient l’intégration. Ils ne mesurent ni la qualité sur conversations ni le débit durable. Le maximum RSS cumulé des enfants a atteint 2 485 972 Kio, sans attribution fiable par moteur. Tiny a aussi produit un partiel réel en recevant les trames synthétiques au fil du temps. Pas de microphone ouvert.

Pour reproduire sur secteur depuis les sources, avec les modèles installés et un WAV autorisé et sa référence UTF-8 hors dépôt, lancer les commandes suivantes. Le script utilise une base temporaire, affiche les métriques et ne publie rien.

```bash
./deploy/turbo.sh
uv sync --frozen
REFERENCE=/chemin/reference.txt PYTHONPATH=. .venv/bin/python tests/smoke.py /chemin/extrait.wav tiny nano 2b turbo
```

Répéter séparément par profil pour isoler la mémoire. Constituer un corpus français indépendant avec bruit, noms et chevauchements. Comparer les erreurs agrégées avec Turbo pleine précision, les RTF/p95, CPU, RSS, pertes de trames, bascules secteur et DER sur annotations humaines. Le script effectue une distance de Levenshtein quadratique, utiliser des extraits courts.

## Vérification logicielle

```bash
uv sync --frozen --python 3.14
.venv/bin/ruff check ambient deploy tests
.venv/bin/mypy --check-untyped-defs ambient
.venv/bin/pytest
(cd frontend && npm ci && npm run lint && npm run build && npx playwright install chromium)
PATH="$PWD/.venv/bin:$PATH" deploy/contract.sh
git diff --exit-code contracts frontend/schema.ts
bash tests/browser.sh
bash tests/install.sh
deploy/package.sh
```

Les tests isolent les racines XDG. Le test Chromium à 1280 × 800 injecte un ajout par le cœur, puis utilise l’API pour provoquer un conflit. Il couvre saisie Unicode, correction de deux tours, sélection, undo/redo, coupure, reconnexion, copie de conflit et rechargement. Le client SDK MCP en stdio relit le document via le serveur HTTP réel. Installation testée sans démarrer systemd, sauvegarde et restauration sur racine vierge. Tests de rollback avec appels systemd substitués. Faux montage USB et provider simulé, aucune conversation envoyée. TestClient émet un avertissement de dépréciation HTTPX.

## Nettoyage historique

**Le périmètre de `--purge` a changé. Il efface toutes les cibles inventoriées, y compris les enregistrements conservés, les profils, les secrets locaux, les corpus et les modèles dédiés. Le ZIP ne sauvegarde que les textes reconnus.** Copier séparément les autres fichiers à conserver. Utiliser Python 3.11 ou supérieur, sans sudo, sans installation d’Ambient ni paquet pip. Sous Linux, systemctl est nécessaire si des unités utilisateur sont détectées.

Si `~/Work` ou `~/work` est un lien symbolique, l’inventaire initial ignore son contenu et indique la destination. Vérifier celle-ci avec `realpath -e "$HOME/Work"`, puis répéter l’inventaire avec `--work "/chemin/réel"`. Garder cette option pour chaque export et purge. Un lien non validé rend l’inventaire potentiellement incomplet et bloque la purge. Le lien lui-même est conservé.

Fermer les applications historiques et arrêter le pont actif avec `phone-bridge stop`. Monter les disques concernés. Depuis le dépôt, examiner la liste complète avant chaque opération. Pour le fichier autonome, adapter le nom du script.

```bash
python3 deploy/cleanup_legacy.py
python3 deploy/cleanup_legacy.py --zip "$HOME/ambient-historique.zip"
(cd "$HOME" && sha256sum -c ambient-historique.zip.sha256)
```

Le premier appel inventorie sans rien supprimer. Le second crée un ZIP privé et son empreinte. Ouvrir le ZIP et vérifier les textes attendus. À chaque appel, répéter les mêmes options de sélection, avec des chemins absolus. Exemple d’inventaire étendu, à adapter aux répertoires réellement présents.

```bash
python3 deploy/cleanup_legacy.py \
  --work "/mnt/disque/Work" \
  --sttloop "$HOME/projets/sttloop" \
  --workspace "/mnt/disque/boucle" \
  --hot "/mnt/disque/hot" \
  --store "/mnt/disque/AudioWork/retained-audio" \
  --moss "/opt/ambient/models/moss" \
  --moss "$HOME/.cache/huggingface/hub/models--OpenMOSS-Team--MOSS-Transcribe-Diarize"
```

- Les répertoires dédiés sous les racines XDG du domicile, les commandes locales, les lanceurs, les unités utilisateur reconnues et leurs liens sont ciblés. Cela inclut Ambient Transcriber, Phone Bridge, STTLoop et MOSS Transcribe. Un dossier dédié est supprimé avec tout son contenu, même les fichiers ajoutés manuellement.
- Le domicile, Work, work et les parents ajoutés par `--work` sont examinés pour les projets STTLoop et les dossiers dédiés sttloop-work, sttloop-tools, sttloop-models, sttloop-corpus et moss-models. Le projet conserve ses sources et son entrée audio déclarée. Son environnement virtuel et son .env sont supprimés. Un espace personnalisé doit contenir state.sqlite3. Seuls cette base, ses annexes et les dossiers cache, corpus, exports et models y sont ciblés.
- `--hot` exige transcriber.sqlite3 et cible aussi ses annexes, le journal PipeWire, les pistes conservées et les modèles Whisper et Sherpa reconnus. `--store` désigne un dossier dédié entier de nom reconnu. Les chemins de configuration hors périmètre demandent une vérification manuelle. Une base configurée hors inventaire bloque la purge.
- `--moss` sélectionne un fichier moss-transcribe*.gguf, les GGUF MOSS d’un dossier moss ou le cache précis indiqué ci-dessus. Vérifier si d’autres outils utilisent ces poids. Les autres caches partagés, les fichiers de démarrage du shell, les tâches cron, les réglages Bluetooth, les installations système et Ambient 2.0 restent hors périmètre. Aucun balayage global des disques.

Avec `--work`, le script reconnaît aussi le projet albert-vosk-loop et la base sttloop-data/state.sqlite3. Il conserve les sources du projet et retire notamment son environnement virtuel. Une ancienne référence sous /media est rapprochée du chemin sous /run/media uniquement pour les dossiers Work et AudioWork explicitement indiqués, si le précédent point de montage est absent. Vérifier l’identité du disque avant de continuer.

```bash
python3 deploy/cleanup_legacy.py --work "/mnt/disque/Work" --audio-work "/mnt/disque/AudioWork" --extension
```

L’option `--audio-work` cible les pistes conservées et les modèles Whisper et Sherpa reconnus. Ajouter `--include-private` pour supprimer aussi speaker-samples et attachments **sans sauvegarde de ces fichiers**. Si une cible sous AudioWork chevauche l’entrée de STTLoop, le script conserve cette cible et le .env correspondant pour protéger les passages suivants. Même avec `--include-private`, les pistes partagées restent exclues. Pour inclure volontairement les pistes sans sauvegarde audio, ajouter `--shared-audio "/mnt/disque/AudioWork/retained-audio"` dès l’inventaire. Ce choix exige une correspondance exacte avec l’entrée STTLoop et le dossier indiqué par `--audio-work`. L’option `--extension` cible les fichiers de l’extension utilisateur ambient-transcriber@local après contrôle de son UUID. Désactiver cette extension avant purge.

Les répertoires de surcharge des unités utilisateur reconnues et les liens symboliques directs vers les commandes historiques dans ~/.local/bin sont inclus. Les références shell détectées sont signalées par fichier et numéro de ligne. Les fichiers de démarrage et le PATH partagé restent intacts. Les tailles par cible sont logiques, sans garantie d’espace libéré. Les installations administrateur sous /opt restent à traiter séparément.

Après validation sur une copie jetable, la commande suivante recrée une archive à une **nouvelle destination** hors des cibles et lance la suppression sans autre question. Exemple pour les emplacements standard uniquement.

```bash
python3 deploy/cleanup_legacy.py --zip "$HOME/ambient-purge.zip" --purge
```

Le script contrôle les bases SQLite, les segments Ambient bruts, finaux et affinés, documents de conversation, résultats batch, checkpoints, variantes STTLoop locale, enseignant, élève, humaine et arbitre, ainsi que les exports texte reconnus. Il vérifie le ZIP, le manifeste, les comptes, UTF-8 et les empreintes SHA-256. Une base inconnue ou illisible bloque la purge. Réserver `--allow-empty` aux installations dont l’absence de textes est confirmée. Cette option ne répare aucune base.

Les unités peuvent être arrêtées même en cas d’échec ultérieur. La suppression n’est pas atomique. Ne pas relancer les applications ni modifier les montages en cours de traitement. Après interruption, conserver le ZIP, son empreinte et le journal privé du domicile `~/.ambient-cleanup-*.json`. Relancer exactement la même commande avec le même nom de ZIP. Une construction incomplète est refaite. Après validation, seuls les objets inventoriés encore présents et inchangés sont supprimés. Une fois terminé, le journal est réduit à un reçu et une nouvelle exécution vérifie les empreintes. Choisir pour le ZIP un système de fichiers Linux acceptant les liens physiques, le verrouillage et fsync. Validation sur fixtures uniquement, sans essai destructif sur un poste réel.

## Écarts et validation restante

- Tester sur Ubuntu 26.04, 16 Go, pendant une journée, avec hotplug, micro, moniteur, veille, batterie, panne du worker, disque plein, débranchement USB et redémarrage. Vérifier le retour au léger en moins de cinq secondes. Mesurer les pertes avant de fiabiliser les seuils. [Indicateur GNOME facultatif](GNOME_APPLET.md) à valider sur le poste. Pas de calibration automatique : chantier #92. Campagne complète et reprises après incidents : #89 ; endurance : #32. Le compteur GNOME reste à valider sur Ubuntu. La capture conserve les fenêtres VAD, pas le silence continu. Un arrêt brutal peut perdre la fenêtre ouverte. L’import limite chaque fichier à moins de 30 min et 150 Mo.
- Un seul flux de prévisualisation Tiny simultané, partiels successifs puis reprise de l’extrait durable pour le final. Après correction d’un partiel, consulter la fin proposée dans les versions. Pas de marge horaire, d’alignement mot garanti, de diarisation automatique ni de reconnaissance vocale : évaluation #91 et embeddings #81. Les résultats restent attachés aux extraits. La compaction des données historiques est suivie dans #39.
- Le stockage USB exige un volume accessible par UUID. Repli local limité par une réserve de 512 Mio. Les fichiers déjà transférés restent sur leur volume. Sauvegarde textuelle uniquement. **Garantie contre les courses de démontage ajoutée (ticket #37)** : vérification de l'identité du volume avant écriture, état persistant des transferts pour reprise idempotente, réconciliation au démarrage, repli local borné sans création silencieuse. Voir [USB_RECOVERY.md](USB_RECOVERY.md). Les exports Markdown automatiques portent sur le texte canonique. Le fournisseur unique est facultatif. Le résumé automatique inclut les sessions closes existantes et limite l’entrée à 50 000 caractères. Pas de découverte des modèles distants ; routage et quotas avancés dans #20, correction LLM conservatrice dans #95, test réseau réel à inclure dans la validation #89.
- L’UI règle les paramètres métier disponibles. L’extension aux modèles, à la maintenance et aux mises à jour est suivie dans #93. Le diagnostic ne prouve pas le fonctionnement matériel. La révocation individuelle des clients MCP est livrée (#18). Restent la gestion fine des jobs, la couverture typée des réponses REST, la supervision et la journalisation, suivies dans #96.
- L’updater utilise par défaut le canal `git` depuis les sources (#49), avec `main` par défaut et `--ref <sha|branche|tag>` ; l’ancien canal release est optionnel s’il est conservé. Voir OPERATIONS.md pour le comportement courant. **Tests isolés ajoutés (ticket #38)** : 21 tests avec racines XDG isolées, releases factices et schémas SQLite factices couvrent le switch atomique, le journal/recover, la validation d'archives, les schémas SQLite et les rollbacks. Voir [UPDATE_VALIDATION_REPORT.md](UPDATE_VALIDATION_REPORT.md). **Validations matérielles restantes**, maintenant suivies dans #89 : vraie release GitHub signée si le canal release est utilisé, systemd réel, coupure de courant réelle, migration interschéma réelle, Ubuntu 26.04 x86_64. La CI génère uniquement un brouillon sur tag alpha. La CI génère le SBOM et contrôle les ruptures du contrat.
- **Audit de sécurité de l'historique Git réalisé (ticket #40)** : 43 commits scannés, aucun secret, audio, base SQLite, poids de modèle ou chemin personnel détecté. Voir [SECURITY_AUDIT_GIT_HISTORY.md](SECURITY_AUDIT_GIT_HISTORY.md).
- L’index des chantiers P0/P1/P2 est synchronisé dans ROADMAP.md ; les nouveaux tickets #89 à #96 portent les lacunes identifiées. Aucune équivalence avec Whisper Turbo ni stabilité annoncée sans les rapports #89 et #90.


## Reprise des opérations de maintenance

Relancer le même installateur après un échec. Le marqueur .installing couvre la création de l’environnement, les liens, les unités et leur activation. En cas de mise à jour interrompue, relancer `ambient update` avec le même canal. Le journal .update-pending est lu sous verrou avant accès réseau. Une bascule inachevée restaure l’ancienne version et redémarre les deux services. Le dossier de préparation non validé est supprimé. La validation repose sur des tests isolés, sans bascule réelle sur le poste cible.

Le moteur TinyASR est construit avec le verrou deploy/Tiny.lock et Cargo --frozen. Cette révision ne dépend d’aucune crate externe. L’empreinte locale tiny.sha256 est contrôlée avant inférence et par doctor --deep. Recompiler les anciens binaires dépourvus de ce fichier. Cette empreinte détecte une altération accidentelle et ne constitue pas une attestation du producteur.
