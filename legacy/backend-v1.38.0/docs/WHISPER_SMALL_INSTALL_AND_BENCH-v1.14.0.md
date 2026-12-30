# Mode opératoire — Whisper small à côté de turbo + benchmark

Cible : Ambient Transcriber 1.22.0 / API 1.14.0.

Objectif : conserver `large-v3-turbo`, installer `small` séparément, placer les modèles sur le stockage chaud SSD et comparer les modèles sur exactement le même audio.

## 1. Vérifier le stockage chaud

```bash
ambient-transcriber storage-status
```

Idéalement `hot_root` pointe vers le SSD local. Si les données sont encore intégralement sur USB :

```bash
cd /chemin/vers/ambient-transcriber-v1.22.0
./scripts/configure_hot_cold_storage.sh \
  --archive-root /media/hbernard/KDATAS/AudioWork
```

Le premier appel est un dry-run. Appliquer ensuite :

```bash
./scripts/configure_hot_cold_storage.sh \
  --archive-root /media/hbernard/KDATAS/AudioWork \
  --apply
```

## 2. Installer small sans remplacer turbo

```bash
cd /chemin/vers/ambient-transcriber-v1.22.0
./scripts/setup_whisper_small.sh --copy-turbo-hot
```

Le script :

1. vérifie/installe `faster-whisper` dans le venv Ambient ;
2. télécharge `small` sous `<hot_root>/models/whisper/small` ;
3. copie le turbo actuel vers `<hot_root>/models/whisper/large-v3-turbo` avec `--copy-turbo-hot` ;
4. met à jour le chemin actif turbo vers le SSD ;
5. ajoute les cibles `whisper-turbo` et `whisper-small` sans changer le modèle actif.

Vérifier :

```bash
ambient-transcriber stt-comparison-targets
ambient-transcriber stt-status
```

Installation + benchmark local en une commande :

```bash
./scripts/setup_whisper_small.sh --copy-turbo-hot --bench /tmp/conversation-45s.wav
```

Le script arrête temporairement le daemon pendant le benchmark afin de ne pas fausser les temps CPU, puis restaure son état. Ajouter `--reference /tmp/conversation-45s.txt` pour WER/CER, ou `--all` pour inclure aussi les autres cibles configurées (provider/MOSS).

## 3. Benchmark rapide sur un vrai extrait français

Prendre 30 à 60 secondes de parole représentative, idéalement issue d'une session réelle.

```bash
ambient-transcriber stt-compare /tmp/conversation-45s.wav \
  --target whisper-turbo \
  --target whisper-small \
  --warmup \
  --runs 2 \
  --output /tmp/bench-whisper-local.json
```

Le comparateur exécute les cibles séquentiellement. La mesure retenue est la médiane des runs après warmup.

Décision vitesse : viser d'abord `rtf < 1` pour le backend live.

## 4. Benchmark qualité

Créer manuellement un transcript de référence exact :

```text
/tmp/conversation-45s.txt
```

Puis :

```bash
ambient-transcriber stt-compare /tmp/conversation-45s.wav \
  --target whisper-turbo \
  --target whisper-small \
  --reference /tmp/conversation-45s.txt \
  --warmup \
  --runs 2 \
  --output /tmp/bench-whisper-quality.json
```

Comparer `WER`, puis `RTF`. Pour une décision solide, utiliser 10 à 20 extraits français couvrant micro PC, audio système, noms propres, chiffres et parole moins nette.

## 5. Inclure Albert/API

Si un profil provider est paramétré dans `[speech.models.*]` ou via `speech.provider_model` :

```bash
ambient-transcriber stt-compare /tmp/conversation-45s.wav \
  --warmup --runs 2 \
  --reference /tmp/conversation-45s.txt \
  --output /tmp/bench-all.json
```

Sans `--target`, toutes les cibles configurées sont comparées.

## 6. Basculer le live sur small si retenu

Après benchmark seulement, mettre le chemin du modèle small dans `[speech.local_whisper].model`, puis :

```bash
systemctl --user restart ambient-transcriber.service ambient-transcriber-api.service
ambient-transcriber stt-status
```

Le registre `[speech.models.*]` continue de conserver les deux modèles pour les futurs comparatifs.
