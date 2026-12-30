# CCR-027 — Profils Whisper locaux côte à côte et benchmark reproductible

Status: resolved  
Created: 2026-09-03  
Resolved in: Ambient 1.22.0 / API 1.14.0  
Priority: P1  
Breaking: no

## Need

Installer `small` à côté de `large-v3-turbo`, sans écraser le modèle actif, et comparer vitesse/qualité entre tous les modèles STT paramétrés sur exactement le même audio.

## Delivered

- `ambient-transcriber stt-whisper-model-install <alias> --output-dir <path>` ;
- script `scripts/setup_whisper_small.sh` pour télécharger `small`, conserver `turbo` et enregistrer `speech.models.whisper-turbo` / `whisper-small` ;
- `stt-compare` ajoute `--warmup` et `--runs 1..5` ;
- chaque résultat sépare `load_ms` et latences d'inférence ;
- la statistique de comparaison est la médiane des runs ;
- `ranking.speed` classe les modèles par RTF ;
- si une référence humaine est fournie, `ranking.quality_then_speed` classe WER puis vitesse ;
- le comparateur reste non destructif et exécute les cibles séquentiellement pour ne pas fausser le benchmark CPU.

## Benchmark recommandé

Performance locale : 30–60 s de parole réelle, `--warmup --runs 2`, turbo + small seulement.

Qualité : corpus de 10–20 extraits représentatifs, référence humaine, puis comparaison de toutes les cibles configurées (provider inclus).

Sans référence humaine, l'accord inter-modèles n'est pas une mesure de vérité.
