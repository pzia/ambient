# STT routing statistics — API 1.16.0

## But

Mesurer la part réellement prise en charge par le provider de débordement quand `[speech.routing].mode = "hybrid"`.

```bash
ambient-transcriber stt-routing-stats
ambient-transcriber stt-routing-stats --session 128 --limit 20
```

API :

```http
GET /api/v1/stt/routing/stats?session_id=128&limit=20
```

## Métriques

- `percentages.overflow_audio` : part de l'audio frais routé vers le provider. C'est la jauge principale.
- `percentages.overflow_words` : part des mots générés par le provider.
- `percentages.overflow_chars` : contrôle complémentaire du volume textuel.
- `percentages.overflow_chunks` : part des unités de travail.

Les mots/caractères sont comptés après le garde anti-hallucination CCR-028. Ils ne concernent pas le raffinement LLM.

## Historique

Les événements 1.22/1.23 possèdent déjà route et durée : les stats audio sont rétrocompatibles. Les compteurs texte sont ajoutés en 1.24. Toujours consulter :

```json
"text_metrics": {
  "complete": true,
  "coverage_percent": 100.0
}
```

Si `complete=false`, l'UI doit indiquer que le pourcentage texte ne porte que sur les chunks disposant des nouveaux compteurs.
