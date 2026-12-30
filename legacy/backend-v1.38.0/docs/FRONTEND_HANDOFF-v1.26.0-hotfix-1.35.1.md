# Frontend handoff — API 1.26.0 / backend 1.35.1

SQLite : **v23 inchangé**. Contrat API : **aucun changement par rapport à 1.26.0**.

## Hotfix capture

La 1.35.0 pouvait laisser `capture_streams={}` et `stream_opens=0` avec `last_error="découverte streams: ManagedCapture() takes no arguments"`. La 1.35.1 restaure l’ouverture normale des captures.

Aucun changement UI n’est requis. Après mise à jour/restart, l’UI peut continuer à utiliser les mêmes endpoints 1.26.0.

## Hotfix Vosk

Lorsque `speech.backend=local_whisper` mais qu’un profil `local_vosk` est déclaré, le backend Vosk résout désormais son propre `speech.local_vosk.model_path`. Cela évite d’afficher/prober par erreur le chemin du modèle Whisper comme modèle Vosk.

Le contrat `local_vosk` / `vosk-refined` reste identique à celui publié en API 1.26.0.
