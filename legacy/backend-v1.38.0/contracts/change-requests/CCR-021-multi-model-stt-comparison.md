# CCR-021 — Comparaison reproductible de tous les modèles STT configurés

Status: resolved  
Delivered: Ambient Transcriber 1.20.0 / API 1.12.0  
Priority: P1  
Breaking: no

## Need

Comparer sur le même audio les backends/modèles STT configurés (provider, faster-whisper, MOSS, et profils nommés), sans modifier le transcript de session.

## Capability

- `GET /api/v1/stt/comparison-targets`
- `POST /api/v1/sessions/{session_id}/stt-comparisons`
- `GET /api/v1/sessions/{session_id}/stt-comparisons`
- `GET /api/v1/stt-comparison-jobs/{job_id}`
- CLI `ambient-transcriber stt-comparison-targets`
- CLI `ambient-transcriber stt-compare AUDIO [--reference REF.txt]`

Les jobs utilisent exactement le même clip audio retenu et exécutent les cibles séquentiellement. Ils sont non destructifs.

Sans référence humaine, Ambient calcule l'accord lexical pairwise et la distance d'édition mais ne déclare pas automatiquement un modèle « meilleur ». Avec `reference_text`, chaque résultat expose WER et CER.

Chaque résultat expose aussi latence, RTF, nombre de mots/caractères, moteur, labels speakers natifs éventuels et erreur normalisée par cible.

## Configuration

`speech.provider_model` conserve le modèle provider indépendamment du backend actif. Le registre optionnel `[speech.models.<id>]` permet de nommer les cibles ou de configurer plusieurs modèles d'un même backend.
