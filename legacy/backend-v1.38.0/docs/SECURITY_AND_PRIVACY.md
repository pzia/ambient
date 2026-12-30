# Sécurité et confidentialité

- Audio live uniquement sous `/run/user/<uid>/ambient-transcriber`, permissions runtime 0700 et umask 0077.
- Rétention audio limitée dans le temps et en taille.
- Suppression du WAV après transcription réussie; suppression à expiration si le provider reste indisponible.
- Clé API dans `~/.config/ambient-transcriber/secrets.env` mode 0600, jamais dans SQLite.
- API de supervision liée à `127.0.0.1` par défaut.
- Services systemd avec `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict` et `ProtectHome=read-only`.
- Le texte et les futurs embeddings vocaux peuvent être des données personnelles; leur rétention doit être pilotable indépendamment de l'audio.
