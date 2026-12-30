# CCR-062 — Filtrage des cibles de reference-benchmark

Statut : **Released** — backend 1.37.0.

## Besoin

Pouvoir limiter un benchmark de référence à quelques cibles STT sans créer une configuration dédiée.

## Décision

`ambient-transcriber reference-benchmark` accepte désormais `--target <id>` de façon répétable, avec les mêmes identifiants que `stt-compare`. Une cible inconnue produit une erreur explicite.

Exemple :

```bash
ambient-transcriber reference-benchmark \
  --selection diarization \
  --samples 5 \
  --target moss_q4k \
  --target ollitert \
  --work-dir ./bench-fr
```
