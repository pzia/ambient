# CCR-011 — Reconnaissance speaker neural CPU et calibration

Status: accepted-with-changes
API target: 1.7.0
Released in backend: 1.14.0
Breaking: no

## Need
Améliorer la reconnaissance inter-session/inter-device et les doublons sans rendre l'identité automatique.

## Decision
- moteur portable conservé;
- moteur neural `speakeronnx`/WeSpeaker optionnel (`portable|hybrid|neural`);
- pas de téléchargement implicite: le modèle doit être disponible ou explicitement autorisé hors API;
- embeddings multi-modèles versionnés par `model`;
- benchmark/calibration locale persistée;
- reindex des samples persistants;
- suggestions de doublons enrichies mais fusion toujours humaine.

## Final contract
Routes `speaker-recognition/status`, `benchmark`, `reindex`; enrichissement additif de `speaker-duplicate-candidates`.
