# Albert Vosk Loop

**Version 0.4.4** — améliore la revue humaine : file restante triée globalement par score décroissant et interface entièrement pilotable au clavier, tout en conservant l’auto-entraînement Vosk et la toolchain OpenFST/OpenGRM de la 0.4.3.

Pipeline Linux/CPU reprenable pour fabriquer un corpus STT spécialisé : **WAV récursifs → faster-whisper local → professeur API (Albert ou Voxtral) → arbitre LLM optionnel → correction humaine ciblée → export Kaldi/Vosk → adaptation LM Vosk**.

## Nouveautés 0.4.4

- la file **à faire** de la review est triée par score/priorité décroissant, y compris lorsque plusieurs lots sont affichés ;
- raccourcis clavier : `Espace` lecture/pause, `←/→` seek ±2 s, `E` édition, `1/2/3/4` choix Albert/local/Vosk/LLM, `V` valider, `I` ignorer, `X` audio inutilisable, `J/K` suivant/précédent ;
- dans le champ d’édition, `Échap` revient au mode raccourcis et `Ctrl/⌘+Entrée` valide.

## Pourquoi cette architecture

- Le local `faster-whisper` (`small`, CPU INT8 par défaut) sert au VAD, au découpage et au premier score d'intérêt. Il évite d'envoyer toute la matière brute à l'API.
- Le professeur API est appelé seulement sur des segments courts et non déjà traités. Albert et Voxtral utilisent le même pipeline.
- Les quotas professeur sont persistants dans SQLite (RPM, RPD, minutes audio/jour), y compris après reboot/cron. Les 429/5xx sont retentés avec backoff.
- La validation humaine vise les segments avec le plus de désaccord local/professeur, d'incertitude et de nouveauté lexicale.
- SQLite (`WAL`) conserve tout : on peut interrompre/reprendre, relancer le même corpus ou ajouter des WAV sans retraiter ce qui n'a pas changé.
- Les transcriptions professeur brutes ne sont jamais écrasées : `human_text` est stocké séparément.

## Installation Ubuntu

```bash
sudo apt update && sudo apt install -y python3-venv ffmpeg
unzip albert-vosk-loop-*.zip
cd albert-vosk-loop-*
./install.sh
nano .env
```

Configuration minimale Albert :

```dotenv
STTLOOP_TEACHER_PROVIDER=albert
ALBERT_API_KEY=...
ALBERT_BASE_URL=https://albert.api.etalab.gouv.fr/v1
ALBERT_MODEL=openai/whisper-large-v3
# garde-fous locaux, volontairement sous les quotas Albert expérimentation documentés
STTLOOP_TEACHER_RPM=40
STTLOOP_TEACHER_RPD=900
STTLOOP_TEACHER_WORKERS=2
STTLOOP_AUDIO_ROOT=/chemin/vers/mes/wav
STTLOOP_WORKSPACE=/srv/sttloop-work
STTLOOP_CORPUS_ROOT=/srv/stt-corpus
STTLOOP_LOCAL_MODEL=small
STTLOOP_LOCAL_COMPUTE=int8
```

Des fichiers prêts à copier sont fournis : `.env.albert.example`, `.env.voxtral.example` et `.env.generic.example`.

### Switch Voxtral API

```bash
cp .env.voxtral.example .env
nano .env
```

Exemple :

```dotenv
STTLOOP_TEACHER_PROVIDER=voxtral
MISTRAL_API_KEY=...
VOXTRAL_BASE_URL=https://api.mistral.ai/v1
VOXTRAL_MODEL=voxtral-mini-latest
# Les limites Mistral dépendent du compte. 0 = pas de cap local sur ce critère.
STTLOOP_TEACHER_RPM=0
STTLOOP_TEACHER_RPD=0
# garde-fou de volume/coût optionnel
STTLOOP_TEACHER_AUDIO_MINUTES_PER_DAY=120
STTLOOP_TEACHER_WORKERS=2
```

Le changement de provider n'altère ni les clips ni les anciennes transcriptions : `teacher_provider` et `teacher_model` sont enregistrés avec chaque segment.

`STTLOOP_LOCAL_MODEL` accepte aussi un chemin vers un modèle faster-whisper déjà présent localement. Si vous laissez `small`, faster-whisper téléchargera le modèle lors du premier usage si nécessaire.

Vérification :

```bash
.venv/bin/sttloop doctor
.venv/bin/sttloop models
```

## Mode cron / traitement interrompable

`sttloop run` lance **un worker faster-whisper local** et consomme en parallèle les segments déjà déterminés avec plusieurs workers API. Chaque fichier/segment est commité indépendamment dans SQLite.

```bash
.venv/bin/sttloop run --max-minutes 110 --teacher-count 500 --teacher-batch 25
```

- `SIGINT` / `SIGTERM` demandent un arrêt propre ; un long WAV local peut finir son analyse courante avant la sortie.
- un verrou `$STTLOOP_WORKSPACE/.run.lock` empêche deux cron de lancer deux pipelines concurrents ;
- si le quota API journalier est atteint, **l'API s'arrête mais Whisper local continue à miner** jusqu'à la fin ou au timeout ;
- au prochain cron, le traitement reprend depuis SQLite.

Exemple cron toutes les deux heures la nuit :

```cron
0 0,2,4,6 * * * /opt/albert-vosk-loop/.venv/bin/sttloop run --max-minutes 110 --teacher-count 500 >> /var/log/sttloop.log 2>&1
```

Le quota professeur est indépendant de `--teacher-count` : le plus petit des deux gagne. Vérification :

```bash
sttloop quota
```

Pour Albert, la configuration par défaut du programme est 40 RPM / 900 RPD. Ajustez-la si votre compte dispose de quotas supérieurs. `STTLOOP_TEACHER_AUDIO_MINUTES_PER_DAY` permet également d'imposer un budget journalier exprimé en minutes audio.

## Cycle normal

```bash
.venv/bin/sttloop cycle --teacher-count 500 --review-count 80
.venv/bin/sttloop review
```

`cycle` fait : scan des WAV nouveaux/modifiés → analyse locale des fichiers non vus → **archivage immédiat de chaque segment retenu dans le corpus durable** → sélection de 500 candidats → transcription professeur API → évaluation Vosk si un student est configuré → sélection de 80 corrections humaines.

Relancer exactement la même commande est sûr : les fichiers inchangés, segments déjà envoyés au professeur et validations déjà faites ne sont pas refaits. Si de nouveaux WAV apparaissent dans l'arborescence, ils entrent au cycle suivant.

Commandes séparées :

```bash
sttloop scan
sttloop local
sttloop teacher --count 500
sttloop student              # si STTLOOP_VOSK_MODEL est configuré
sttloop review-pick --count 80
sttloop review
sttloop status
```

Après la création d'un premier modèle Vosk, ajoutez par exemple `STTLOOP_VOSK_MODEL=/models/vosk-fr-domain-v1` dans `.env`. Le prochain `cycle` transcrit les segments professeur avec ce modèle et donne davantage de poids au désaccord **Vosk ↔ professeur**. Si le modèle est remplacé au même chemin, sa signature taille/mtime change et il est automatiquement réévalué; `sttloop student --force` permet aussi de forcer une passe.

### Interface humaine

`sttloop review` ouvre par défaut `http://127.0.0.1:8770`. Le port peut être changé avec `STTLOOP_REVIEW_PORT` ou ponctuellement avec `--port`.

Chaque écran contient : lecteur audio, zone GOLD éditable, hypothèses Albert/faster-whisper/Vosk, suggestion LLM lorsqu’elle existe, scores de désaccord et boutons **Valider / Ignorer / Audio inutilisable**. `Ctrl+Entrée` valide. Une validation identique au professeur est marquée `validated`; une modification est marquée `corrected`.


## Arbitre LLM pour accélérer la correction GOLD

L'arbitre LLM est **optionnel** et ne s'exécute que sur des segments déjà sélectionnés pour la validation humaine. Il compare le texte du professeur, `faster-whisper` local, Vosk si disponible, quelques segments voisins et éventuellement un glossaire métier. Il **n'entend pas l'audio** et n'écrit jamais `human_text` : sa sortie reste une suggestion à accepter/corriger après écoute.

Configuration Albert (adaptée au provider OpenAI-compatible déjà utilisé par le projet) :

```dotenv
STTLOOP_ADJUDICATOR_ENABLED=true
STTLOOP_ADJUDICATOR_PROVIDER=albert
# Réutilise ALBERT_API_KEY par défaut
ALBERT_CHAT_MODEL=openai/gpt-oss-120b
STTLOOP_ADJUDICATOR_RPM=10
STTLOOP_ADJUDICATOR_RPD=100
STTLOOP_ADJUDICATOR_THRESHOLD=0.18
STTLOOP_ADJUDICATOR_CONTEXT_NEIGHBORS=2
# STTLOOP_ADJUDICATOR_GLOSSARY=/srv/sttloop/glossaire.txt
```

Avec Mistral pour le chat, indépendamment du professeur STT :

```dotenv
STTLOOP_ADJUDICATOR_ENABLED=true
STTLOOP_ADJUDICATOR_PROVIDER=mistral
MISTRAL_API_KEY=...
MISTRAL_CHAT_MODEL=mistral-small-latest
```

Quand l'option est activée, `sttloop review-pick --count 50` génère automatiquement des suggestions pour les segments suffisamment divergents. Pour un lot déjà existant :

```bash
sttloop adjudicate --count 50
# ou un lot précis
sttloop adjudicate --batch 12 --count 50
```

`--force` permet de rejouer les suggestions, y compris sous le seuil de désaccord. Les quotas LLM sont persistants et indépendants des quotas STT :

```bash
sttloop adjudicator-quota
```

L'interface affiche des boutons **Utiliser** pour Albert, faster-whisper, Vosk et la suggestion LLM. La transcription réellement validée reste la seule donnée GOLD.

## Export Kaldi / Vosk

```bash
sttloop export --name v1
# seulement les validations humaines:
sttloop export --name gold-v1 --gold-only
```

Produit : `wav.scp`, `text`, `utt2spk`, `spk2utt`, `metadata.jsonl`, `lm_text.txt`.

Depuis 0.2.0, `wav.scp` référence directement les WAV du **corpus durable**, jamais les gros fichiers sources. Un export reste donc utilisable après purge de l'arborescence d'origine.

> Important locuteurs : par défaut, faute de diarisation, `utt2spk` groupe par **fichier d'origine**, ce qui n'est qu'un proxy. Pour un entraînement acoustique sérieux multi-locuteurs, ajoutez ensuite un mapping de vrais `speaker_id` ou une diarisation.

## Auto-entraînement à partir des nouveaux GOLD

Configuration recommandée :

```dotenv
STTLOOP_TRAIN_MIN_NEW_GOLD=20
STTLOOP_TRAIN_BASE_MODEL=/srv/sttloop/sttloop-models/vosk-model-small-fr-0.22
STTLOOP_TRAIN_MODELS_ROOT=/srv/sttloop/sttloop-models/refined
STTLOOP_TRAIN_INCLUDE_SILVER=true
STTLOOP_VOSK_MODEL=/srv/sttloop/sttloop-models/refined/latest
```

Commande :

```bash
sttloop train-if-needed
# ou wrapper autonome du projet
./train-if-needed.sh
```

- moins de 20 nouveaux GOLD depuis le dernier entraînement réussi : aucune action ;
- à partir de 20 : export courant, adaptation LM Vosk, validation, création d’un répertoire versionné ;
- `latest` est remplacé atomiquement et pointe toujours vers le **dernier modèle produit** ;
- si l’entraînement échoue, `latest` reste inchangé et l’échec est enregistré dans SQLite ;
- `status` affiche `modèles_produits` et `gold_depuis_modèle`.

Le déclencheur est le nombre de GOLD, mais le corpus LM inclut par défaut GOLD + SILVER. Utilisez `STTLOOP_TRAIN_INCLUDE_SILVER=false` ou `sttloop train-if-needed --gold-only` pour n’utiliser que les GOLD.

Exemple cron juste avant le traitement nocturne :

```cron
50 21 * * * cd /srv/sttloop/albert-vosk-loop && bash ./train-if-needed.sh >> /srv/sttloop/sttloop-data/train.log 2>&1
```

> Cette automatisation concerne l’adaptation **LM** actuelle. Elle n’ajoute pas encore automatiquement les nouveaux mots au lexique/G2P et ne remplace pas un entraînement acoustique Kaldi complet.

## Adaptation Vosk sur CPU

La commande suivante suit l'adaptation de modèle de langage OpenGRM décrite par Vosk et **ne permet pas d'introduire de nouveaux mots absents du dictionnaire** :

```bash
sttloop train-lm --export-name v1 \
  --model-dir /models/vosk-fr \
  --output-dir /models/vosk-fr-domain-v1
```

Elle exige OpenFST/OpenGRM (`fstsymbols`, `farcompilestrings`, `ngramcount`, `ngrammake`, `fstconvert`). Le modèle source n'est jamais modifié.

Pour le fine-tuning acoustique complet, Vosk/Kaldi requiert une recette chain/nnet3 et, d'après la documentation Vosk, CUDA. Le projet prépare les données mais ne simule pas un entraînement acoustique CPU qui serait trompeur. Une recette externe peut être branchée :

```bash
sttloop train-external \
  --export-name v1 \
  --command '/opt/vosk-training/run.sh {export_dir} /srv/model-v1'
```

## Comment les segments sont choisis

1. `faster-whisper` + VAD découpe en ~2,5–18 s (cible ~9 s).
2. Un score local combine présence de parole, densité de mots, longueur utile et incertitude locale.
3. Le budget professeur est diversifié : plafonnement par fichier + déduplication textuelle exacte.
4. Sans Vosk student, la file humaine combine surtout **désaccord local↔professeur**, incertitude locale et nouveauté lexicale.
5. Dès qu'un Vosk student est configuré, son **désaccord Vosk↔professeur devient le signal principal** (60 % du score) : l'active learning cible donc les faiblesses du modèle réellement déployé.
6. Les segments déjà vus restent exclus des nouveaux lots; un nouveau `review-pick` explore donc de nouveaux exemples.

C'est volontairement une heuristique lisible. Les poids sont dans `sttloop/scoring.py` et `sttloop/pipeline.py`.

## Reprise / sauvegarde et pérennité des extraits

L'état est dans `$STTLOOP_WORKSPACE/state.sqlite3`. SQLite est en mode WAL. Les WAV courts retenus sont stockés de façon durable dans :

```text
$STTLOOP_CORPUS_ROOT/clips/ab/ab12...sha256.wav
```

`STTLOOP_CORPUS_ROOT` vaut par défaut `$STTLOOP_WORKSPACE/corpus`. Les noms sont basés sur SHA256 du clip, ce qui déduplique automatiquement les contenus identiques. Le répertoire `workspace/cache/` reste, lui, jetable.

**Frontière de durabilité :** dès qu'un segment sort du premier tri local, son WAV mono 16 kHz est créé dans le corpus durable **avant** que le fichier source soit marqué analysé. Le professeur, Vosk, l'interface humaine et les exports utilisent ensuite cette copie. Le WAV source peut donc être supprimé après archivage sans perdre le segment.

Pour migrer/auditer un workspace 0.1.0 avant une purge :

```bash
sttloop archive
sttloop status
```

`sttloop archive` promeut d'abord les anciens `cache/clips`, puis recrée les clips manquants depuis les sources encore disponibles. Elle retourne un code non nul s'il reste des segments non archivables.

Un WAV nouveau est ajouté au scan suivant. Un WAV disparu est marqué inactif, **mais ses clips archivés, transcriptions et validations restent utilisables et exportables**. Si le contenu d'un WAV est remplacé au même chemin, l'ancienne version est conservée comme historique et la nouvelle devient un nouvel enregistrement; les anciens segments ne sont plus supprimés.

À sauvegarder : la base `$STTLOOP_WORKSPACE/state.sqlite3` **et** `$STTLOOP_CORPUS_ROOT/`. Si le corpus est dans le workspace par défaut, sauvegarder tout `$STTLOOP_WORKSPACE/` suffit.

## Auto-update

Si le projet est un checkout Git :

```bash
sttloop self-update
```

fait un `git pull --ff-only` puis réinstalle le paquet dans `.venv`.

Pour une distribution par ZIP, publiez un ZIP construit avec :

```bash
./scripts/build_release.sh
```

puis mettez son URL dans `STTLOOP_UPDATE_URL`. `sttloop self-update` télécharge le ZIP, vérifie `URL.zip.sha256` s'il existe, refuse les archives avec path traversal, conserve `.env`, `.venv`, `sttloop-work/` et `audio/`, puis réinstalle.

Vous pouvez aussi faire :

```bash
sttloop self-update --url https://serveur/interne/albert-vosk-loop-0.2.1.zip
```

### Mise à jour locale depuis un ZIP

À partir de 0.2.3, le projet contient un script autonome utilisable directement depuis le répertoire du projet :

```bash
./update-from-zip.sh /chemin/albert-vosk-loop-0.2.4.zip
```

Il vérifie automatiquement le fichier `.sha256` adjacent s'il existe, refuse les archives dangereuses, refuse par défaut de modifier le code pendant qu'un `sttloop run` détient le verrou du workspace, sauvegarde les fichiers gérés, applique la release puis exécute `pip install -e` dans le `.venv`. En cas d'échec, les fichiers précédents sont restaurés.

Sont conservés : `.env`, `.venv`, les données/corpus externes et les fichiers utilisateur non gérés par la release. Le script Python `update-from-zip.py` est également autonome et peut servir pour amorcer une ancienne installation :

```bash
python3 update-from-zip.py /chemin/albert-vosk-loop-0.2.3.zip \
  --project-dir /srv/sttloop/albert-vosk-loop
```

Options utiles : `--no-reinstall` pour ne pas relancer pip et `--force` pour ignorer le verrou d'un `sttloop run` actif (déconseillé).

## Sécurité / données

Les segments sélectionnés sont envoyés au provider configuré (Albert ou Voxtral). Le corpus complet et la base SQLite restent locaux. Vérifiez vos règles de traitement de données avant d'envoyer des enregistrements contenant des données personnelles ou sensibles.


## 0.2.2

- Corrige l'interface de validation avec les versions récentes de FastAPI/Starlette (`TemplateResponse`).
- Port de revue par défaut: `8770`.
- Ajoute `STTLOOP_REVIEW_HOST` et `STTLOOP_REVIEW_PORT`.
- `sttloop review --port ...` reste prioritaire sur la configuration `.env`.


## 0.2.3

- Ajoute `update-from-zip.sh ZIP` pour mettre à jour le répertoire projet depuis une release locale.
- Ajoute `update-from-zip.py`, autonome (stdlib uniquement), utilisable pour amorcer une ancienne installation.
- Vérification SHA256 adjacente, protection path traversal/symlinks, verrou de mise à jour.
- Refuse par défaut l'update pendant un `sttloop run` actif.
- Sauvegarde/rollback automatiques et conservation de `.env` / `.venv`.


## 0.4.0

- Ajoute un arbitre LLM OpenAI-compatible, optionnel, exécuté uniquement sur les lots de review.
- Albert chat par défaut (`openai/gpt-oss-120b`) avec réutilisation de `ALBERT_API_KEY`; Mistral/générique supportés.
- Contexte voisin, glossaire métier optionnel, seuil de désaccord configurable.
- Stocke suggestion, confiance, justification, tokens douteux, provider/modèle et réponse brute dans SQLite.
- L'arbitre n'écrit jamais `human_text` et ne produit jamais de GOLD sans validation humaine.
- Interface avec boutons pour reprendre Albert, faster-whisper, Vosk ou la suggestion LLM.
- Commandes `sttloop adjudicate` et `sttloop adjudicator-quota`.


## OpenFST/OpenGRM dédié pour l’adaptation Vosk

Si le `Gr.fst` du modèle Vosk est de type compact `ngram`, évitez de mélanger les binaires OpenFST Ubuntu avec une extension NGramFst compilée séparément. Configurez une toolchain cohérente :

```dotenv
STTLOOP_OPENFST_BIN_DIR=/srv/sttloop/sttloop-tools/opengrm/bin
STTLOOP_OPENGRM_BIN_DIR=/srv/sttloop/sttloop-tools/opengrm/bin
STTLOOP_OPENFST_LIB_DIRS=/srv/sttloop/sttloop-tools/opengrm/lib
STTLOOP_OPENFST_NGRAM_LIB=/srv/sttloop/sttloop-tools/opengrm/lib/libfstngram.so.26
```

Utilisez une seule toolchain durable et homogène : ne mélangez pas `/usr/bin`, `/usr/local/bin` et des builds `/tmp`. Si `graph/words.txt` existe déjà, STTLoop ne relance pas `fstsymbols`. Le corpus LM est compilé en FST `vector`; les tokens absents de `words.txt` sont mappés vers `[unk]` et listés dans `exports/<nom>/oov.txt`.

## 0.4.3 — toolchain homogène et OOV robustes

- `farcompilestrings` utilise `--fst_type=vector` ;
- les mots hors vocabulaire utilisent `--unknown_symbol=[unk]` au lieu de faire échouer l'entraînement ;
- génération d'un rapport `oov.txt` trié par fréquence dans l'export d'entraînement ;
- configuration documentée pour la toolchain durable `/srv/sttloop/sttloop-tools/opengrm` ;
- conservation de la publication atomique de `refined/latest` uniquement après validation Vosk réussie.

## 0.4.2 — compatibilité OpenFST NGramFst

- support d’une toolchain OpenFST/OpenGRM dédiée via variables d’environnement ;
- n’extrait `words.txt` que s’il manque ;
- pipeline sans shell login pour éviter le mélange `/usr/bin` / toolchain dédiée.

## 0.4.1 — interface de review compacte

- actions `Valider / Ignorer / Audio inutilisable` disponibles en tête et en bas ;
- interface de review pleine largeur et plus dense ;
- transcriptions professeur/local/Vosk/LLM en grille sur desktop ;
- comportement responsive conservé sur petits écrans.
