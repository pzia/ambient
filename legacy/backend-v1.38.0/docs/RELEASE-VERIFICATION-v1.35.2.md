# Release verification — Ambient Transcriber 1.35.2

- Backend : **1.35.2**
- API : **1.26.0**
- SQLite : **v23**

## Correctif vérifié

- `diarization._join_words()` conserve les séparateurs fournis par les backends qui les embarquent dans `word`.
- Pour les backends renvoyant des mots nus, notamment Vosk, un séparateur est ajouté entre mots lorsque nécessaire.
- Le split de diarisation multi-speaker ne concatène plus les mots Vosk.
- La convention historique faster-whisper reste couverte par un test de non-régression.

## Validation

- Tests ciblés hotfix + régressions 1.35.1 : **5 OK**.
- Suite complète depuis les sources : **252 OK**.
- Suite complète depuis le ZIP de release : **252 OK**.
- OpenAPI JSON == YAML : **OK**.
- OpenAPI : **91 paths / 127 schemas**.
- API OpenAPI : **1.26.0**.
- SQLite : **23**.
- Smoke version depuis ZIP : **ambient-transcriber 1.35.2**.

Le contrat API et le schéma SQLite sont inchangés.
