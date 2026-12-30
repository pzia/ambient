# Release verification — Ambient Transcriber 1.37.0

- Backend : **1.37.0**
- API : **1.28.0**
- SQLite : **v24**

## Fonctionnalités vérifiées

- Externalisation atomique et durable des documents, avec remplacement stable.
- Nettoyage LLM batch découplé du STT, chunké, reprenable et avec retry/backoff.
- Conservation simultanée du transcript batch brut et de la version nettoyée.
- Rendu batch avec ou sans locuteurs sans perte de la donnée interne.
- Documents de contexte utilisables pendant le nettoyage LLM.
- Frontière de session basée sur l'écart horaire réel, compatible suspend/hibernate.
- `reference-benchmark --target` répétable.

## Validation

- Suite complète depuis les sources : **309 OK**.
- OpenAPI JSON == YAML : **OK**.
- OpenAPI : **92 paths / 127 schemas**.
- API OpenAPI : **1.28.0**.
- SQLite : **24**.
- Suite complète depuis le ZIP de release : **309 OK**.
- Archive : chemins sûrs, aucun `__pycache__` / `.pyc`.
- Smoke version : **ambient-transcriber 1.37.0**.
