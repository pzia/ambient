# Mise à jour 1.35.1 → 1.35.2

L’API reste **1.26.0** et SQLite reste en **v23**.

Ce patch corrige la perte d'espaces dans certains segments Vosk reconstruits après diarisation.

```bash
ambient-transcriber self-update ~/Téléchargements/ambient-transcriber-v1.35.2.zip \
  --sha256 ~/Téléchargements/ambient-transcriber-v1.35.2.zip.sha256
ambient-transcriber restart
ambient-transcriber --version
```

Attendu : backend `1.35.2`, API `1.26.0`, SQLite `23`.

Aucune modification de configuration n'est nécessaire.
