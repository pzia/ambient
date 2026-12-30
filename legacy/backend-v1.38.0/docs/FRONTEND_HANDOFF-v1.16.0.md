# Frontend handoff — API 1.16.0

Backend minimal : **Ambient Transcriber 1.24.0**. SQLite reste **v18**.

## CCR-029 — stats routage STT hybride

Nouvelle lecture :

```http
GET /api/v1/stt/routing/stats
GET /api/v1/stt/routing/stats?session_id={id}&limit=20
```

### Affichage recommandé

Utiliser `percentages.overflow_audio` comme métrique principale :

```text
STT hybride
Local        75.3 %
API overflow 24.7 %
Texte API    25.2 %
```

Compléments utiles :

- `local.audio_seconds` / `overflow.audio_seconds` ;
- `local.words` / `overflow.words` ;
- `transitions.to_overflow` / `transitions.to_local` ;
- `overflow_reasons` pour expliquer les délestages ;
- `recent[]` pour un panneau diagnostic.

### Important : couverture historique

Les durées/routes sont disponibles sur les événements existants depuis CCR-026. Les compteurs mots/caractères sont ajoutés par le backend 1.24.

Avant d'afficher le `% texte` comme valeur exhaustive :

```ts
if (!stats.text_metrics.complete) {
  // afficher par exemple « texte: 25.2 % (couverture 63 %) »
}
```

### Sémantique

`overflow` désigne uniquement le **provider STT de débordement**. Un Gemma/LLM Android utilisé ensuite pour résumé/nettoyage n'est pas inclus.

Le contrat est additif : aucun endpoint CCR-026/CCR-028 n'est cassé.
