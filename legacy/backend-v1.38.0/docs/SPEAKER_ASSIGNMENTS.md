# Speaker profile assignments — API 1.11.0

Backend minimal : Ambient Transcriber 1.18.0.

## Endpoint

```http
GET /api/v1/speakers/{profile_id}/assignments?limit=100&offset=0
```

Cette ressource alimente la vue UI « Utilisé dans » d'un profil global.

Chaque affectation regroupe un couple session / `speaker_cluster` et expose notamment :

- session, titre, dates ;
- cluster ;
- nombre de segments et durée ;
- méthodes et plage de confiance disponibles ;
- provenance `human|automatic` ;
- disponibilité de previews/samples ;
- contraintes/rejets pertinents.

## Règle UI

Une affectation n'est pas un nouveau mécanisme de mutation bulk. Pour corriger une identité complète de cluster, réutiliser les mutations speaker existantes. Pour corriger seulement certains passages, utiliser la réaffectation ciblée API 1.11.0.
