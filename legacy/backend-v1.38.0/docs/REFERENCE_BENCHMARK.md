# Benchmark de référence SUMM-RE

`ambient-transcriber reference-benchmark` compare les STT configurés et le backend de diarisation sur des fenêtres de réunion françaises avec référence humaine. La diarisation/audio provient du miroir SUMM-RE ; la référence textuelle alignée est récupérée depuis `linagora/SUMM-RE_minutes`, avec fallback Dataset Viewer résilient.

## Un échantillon

```bash
ambient-transcriber reference-benchmark --work-dir ./bench-fr
```

## Plusieurs échantillons agrégés (1.27)

```bash
ambient-transcriber reference-benchmark \
  --work-dir ./bench-fr-suite \
  --samples 5 \
  --warmup \
  --runs 2
```

Par défaut, le sélecteur diversifie les fenêtres entre réunions. Avec `--meeting`, il cherche plusieurs fenêtres non chevauchantes dans cette réunion. `--start` reste réservé au mode `--samples 1`.

Le rapport suite (`benchmark-suite.json`) conserve chaque rapport unitaire et ajoute :

- médiane WER/CER par cible STT ;
- médiane RTF et latence ;
- min/max WER ;
- médiane/min/max du DER approximatif interne.

Le DER reste une approximation frame-based sans collar ; il sert à comparer les runs et ne remplace pas un DER officiel `md-eval`/`pyannote.metrics`.

## Filtrer les backends (1.37.0)

`--target` est répétable et limite l'exécution aux identifiants STT demandés :

```bash
ambient-transcriber reference-benchmark \
  --selection diarization \
  --samples 5 \
  --target moss_q4k \
  --target ollitert \
  --work-dir ./bench-fr
```

Sans `--target`, toutes les cibles configurées sont comparées comme auparavant.
