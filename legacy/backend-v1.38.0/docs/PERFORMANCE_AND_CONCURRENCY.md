# Performance et concurrence — 1.19

La 1.19 sépare explicitement les chemins de lecture UI/API des opérations SQLite de migration/diagnostic et protège les backends locaux lourds contre la concurrence involontaire.

## SQLite / UI

Avant 1.19, de nombreuses fonctions de lecture rappelaient `initialize_database()`. Cette routine rejouait le DDL de compatibilité puis `PRAGMA integrity_check`, y compris depuis des requêtes HTTP ordinaires.

En 1.19 :

- `ensure_database_ready()` crée/migre au plus une fois par processus et ne lance aucun scan d'intégrité ;
- `initialize_database()` reste l'opération explicite de diagnostic (`db-init`, vérification, migration) ;
- les principaux GET UI utilisent des connexions `PRAGMA query_only=ON` ;
- `/api/v1/status` réutilise en priorité la queue déjà présente dans le snapshot daemon ;
- la liste des sessions page d'abord la table `sessions`, puis agrège uniquement les segments des lignes réellement affichées ;
- SSE (`/api/v1/events`) reste en lecture et ne provoque plus de migration/scan d'intégrité ;
- le daemon systemd tourne avec `Nice=5`, tandis que l'API conserve la priorité normale, afin que l'UI reste manipulable pendant une inférence locale CPU lourde.

Cette optimisation a été livrée en 1.19 avec SQLite **v15** / API **1.11.0**. La 1.20 conserve ces chemins rapides tout en passant à SQLite **v16** / API **1.12.0** pour les jobs de comparaison STT.

## MOSS local

`moss-transcribe.cpp` est un processus externe potentiellement très consommateur de CPU et de bande passante mémoire. En 1.19 :

```toml
[speech.local_moss]
max_concurrency = 1
```

Ce verrou est propre au backend MOSS : `daemon.processing_workers` peut rester supérieur à 1 pour les autres travaux, mais un seul décodage MOSS C++ est lancé par défaut à la fois.

Le statut `ready` exécute aussi réellement :

```text
moss-transcribe  # probe racine sans argument
```

avec cache court. Une dépendance dynamique manquante (`libggml.so.*`, etc.) est donc signalée avant qu'un job soit réclamé.

## Mesure locale

Après mise à jour :

```bash
curl -s -o /dev/null -w 'status:   %{time_total}s\n' \
  http://127.0.0.1:8766/api/v1/status

curl -s -o /dev/null -w 'sessions: %{time_total}s\n' \
  'http://127.0.0.1:8766/api/v1/sessions?limit=50'
```

Refaire les mesures pendant une inférence locale. L'objectif de la 1.19 est de supprimer les pauses dues aux migrations/scans SQLite et de laisser le scheduler privilégier l'API ; elle ne garantit pas une latence fixe si la machine est en saturation extrême ou en swap.


## Priorité du batch 1.26

Le worker batch est inférieur au live : il ne démarre pas de tranche si une session live est ouverte (`pause_when_live_session_open`) ni si la queue `processing_jobs` contient du pending/running (`require_idle_processing_queue`). Les conditions de fenêtre et de pression sont revérifiées entre les tranches `batch.chunk_seconds`; une inférence déjà engagée n'est pas interrompue brutalement. Pour une machine CPU contrainte, `local_whisper small + int8` et des tranches de 120–300 s constituent le profil recommandé.
