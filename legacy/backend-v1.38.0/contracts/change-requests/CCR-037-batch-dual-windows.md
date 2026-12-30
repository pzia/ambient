# CCR-037 — Deux classes de fenêtres d'exécution batch

Status: **resolved**  
API target: **v1.19.0**  
Backend target: **v1.28.0**  
SQLite: **v19 unchanged**

## Problem

La planification batch 1.26–1.27 ne possédait qu'une classe de fenêtre. Les garde-fous `pause_when_live_session_open` et `require_idle_processing_queue` s'appliquaient donc de la même manière pendant toute la plage autorisée.

Le besoin est de pouvoir réserver une plage de nuit pendant laquelle le batch est autorisé même en présence d'activité, tout en conservant des plages plus larges où il ne travaille que si le poste est libre.

## Decision

Deux ensembles sont ajoutés sous `[batch]` :

```toml
guarded_windows = ["19:00-23:00", "07:00-09:00"]
unrestricted_windows = ["23:00-07:00"]
```

### Mode `guarded`

Les deux garde-fous existants continuent de s'appliquer :

- `pause_when_live_session_open` ;
- `require_idle_processing_queue`.

### Mode `unrestricted`

Le batch peut engager et poursuivre une tranche même si une session live est ouverte ou si la queue de traitement prioritaire est occupée. Les autres règles du batch restent inchangées (mode activé, session fermée, audio disponible, retries, rétention, etc.).

### Priorité

En cas de chevauchement entre les deux classes, `unrestricted` gagne.

### Compatibilité

La clé historique `windows` reste acceptée. Si `guarded_windows` est absente, `windows` devient la plage protégée effective. Une installation existante conserve donc son comportement après mise à jour.

### API

`GET /api/v1/batch/status` ajoute :

```json
{
  "schedule": {
    "guarded_windows": ["19:00-23:00", "07:00-09:00"],
    "unrestricted_windows": ["23:00-07:00"],
    "active_mode": "unrestricted",
    "block_reason": "none",
    "legacy_windows_in_use": false
  }
}
```

`active_mode` vaut `closed`, `guarded` ou `unrestricted`. En mode protégé, `block_reason` rend observable `live_session_open` ou `processing_queue_busy`.

Pour compatibilité API 1.18, le champ racine `windows` est conservé et contient les `guarded_windows` effectives.
