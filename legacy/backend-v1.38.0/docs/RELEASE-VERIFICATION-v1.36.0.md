# Release verification — Ambient Transcriber 1.36.0

- Backend : **1.36.0**
- API : **1.27.0**
- SQLite : **v23**

## Fonctionnalités vérifiées

- Export Markdown brut via `GET /api/v1/sessions/{session_id}/transcript.md`.
- Aucun appel LLM pendant l'export brut.
- `timestamps=false` masque les timestamps relatifs.
- `documents.provider` vide hérite de `refinement.provider`.

## Validation

- Nouveaux tests 1.36.0 : **4 OK**.
- Suite complète depuis les sources : **256 OK**.
- Suite complète depuis le ZIP de release : **256 OK**.
- OpenAPI JSON == YAML : **OK**.
- OpenAPI : **92 paths / 127 schemas**.
- API OpenAPI : **1.27.0**.
- SQLite : **23**.
- Smoke version : **ambient-transcriber 1.36.0**.

