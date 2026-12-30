# CCR-032 — Cohérence des commandes de cycle de vie

Status: **resolved**  
Backend target: **v1.27.0**

## Decision

Les commandes génériques pilotent désormais l'ensemble applicatif :

- `ambient-transcriber start` → daemon + API ;
- `ambient-transcriber stop` → daemon + API ;
- `ambient-transcriber restart` → daemon + API ;
- `enable/disable` concernent également les deux unités.

Des commandes fines sont disponibles : `daemon-start|stop|restart` et `api-start|stop|restart`.

Le chemin de configuration n'est pas figé dans les unités systemd afin de préserver `XDG_CONFIG_HOME` et `--config`. Le diagnostic du fichier réellement chargé est couvert par CCR-031 via `batch/status.config_source`.
