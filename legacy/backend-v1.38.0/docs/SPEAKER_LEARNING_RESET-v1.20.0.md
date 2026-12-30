# Reset global de l’apprentissage speaker — API 1.20.0

Backend minimal : Ambient Transcriber 1.29.0.

```http
POST /api/v1/speaker-recognition/reset
```

Le dry-run est volontairement la valeur par défaut.

```json
{ "scope": "acoustic", "dry_run": true }
```

## `acoustic`

Conserve les profils, noms et décisions humaines. Le backend avance `learning_generation`, invalide les embeddings/observations acoustiques antérieurs et remet à zéro les calibrations dépendantes. Les samples historiques restent consultables/auditables mais sont exclus de l’apprentissage et du `reindex` standard.

## `full`

Inclut `acoustic`, puis retire les identités/affectations globales actives. Le texte, les sessions, l’audio, les documents/PJ et les batch transcripts ne sont jamais supprimés.

Après exécution, `GET /api/v1/speaker-recognition/status` expose la génération courante, le nombre de samples historiques exclus et un résumé du dernier reset. Aucun restart n’est requis.
