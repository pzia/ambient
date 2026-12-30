# Persistance Record / Live — API 1.26 / backend 1.35

Ambient 1.35 distingue l'intention utilisateur durable de son miroir runtime :

- `recording_enabled` : `runtime_settings` SQLite ;
- `live_transcription_preference` : `runtime_settings.stt_mode` ;
- `control.json` : miroir rapide de Record lu par les workers de capture.

Au démarrage du daemon, SQLite est restauré vers `control.json` **avant** l'ouverture des captures.

Les quatre combinaisons sont conservées :

```text
Record ON  / Live ON  -> ON / ON
Record ON  / Live OFF -> ON / OFF
Record OFF / Live ON  -> OFF / ON (Live inactive tant que Record reste OFF)
Record OFF / Live OFF -> OFF / OFF
```

Pour une installation issue d'une version antérieure, si `recording_enabled` n'existe pas encore en SQLite mais qu'un `control.json` explicite existe, sa valeur est migrée une fois. Sinon `daemon.pause_on_start` sert uniquement de défaut de premier démarrage.
