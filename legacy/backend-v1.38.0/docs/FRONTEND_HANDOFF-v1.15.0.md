# Frontend handoff — API 1.15.0

Backend minimal : **Ambient Transcriber 1.23.0**. SQLite reste **v18**.

## CCR-028

L'UI peut afficher une observabilité légère du garde Whisper via :

```http
GET /api/v1/stt/hallucination-guard
GET /api/v1/stt/hallucination-guard?session_id={id}&limit=20
```

Champs UI utiles :

- `suppressed_segments` : compteur de segments filtrés ;
- `suppressed_chunks` : nombre de chunks concernés ;
- `by_reason` / `by_pattern` : agrégats ;
- `recent[]` : audit récent, incluant `discarded_reason`, texte, moteur et signaux.

Recommandation : afficher ces éléments comme **diagnostic STT**, jamais comme lignes de transcript. Une suppression n'est pas une erreur de job.

`discarded_reason` est actuellement strict :

- `known_whisper_hallucination` ;
- `non_lexical_output`.

Le contrat reste additif. Les clients TypeScript stricts doivent être régénérés pour les nouveaux schémas.
