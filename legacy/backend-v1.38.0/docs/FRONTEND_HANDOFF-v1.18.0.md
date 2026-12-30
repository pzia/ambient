# Frontend handoff — API 1.18.0 / Backend 1.27.0

Ce document est le handoff principal pour le projet UI. La source contractuelle reste `contracts/openapi.yaml`.

## 1. Cartes batch

Utiliser `GET /api/v1/sessions/{session_id}/batch-transcriptions`.

Titre recommandé : `item.display_name` (ex. `Whisper small`). Afficher ensuite l'état, `created_at`, `started_at`, `completed_at`. Garder `config_hash` dans une zone détails/diagnostic, pas comme titre principal.

Les versions de modèles/configurations différentes sont des versions batch distinctes et doivent rester visibles.

## 2. Job pending : suppression

Afficher une action **Annuler / supprimer de la file** seulement pour `state === "pending"` :

```http
DELETE /api/v1/batch-transcriptions/{batch_id}
```

Un `409 batch_not_deletable` signifie que le job n'est plus pending. Cette action ne supprime jamais la session ni les documents déjà générés.

## 3. Fenêtre batch / diagnostic config

`GET /api/v1/batch/status` est la seule source de vérité.

Afficher `windows` exactement dans l'ordre reçu. Ex. `19:00-09:00` signifie une fenêtre traversant minuit et ne doit jamais être réécrit `09:00-19:00`.

Champs utiles :

- `window_open` : booléen effectif ;
- `timezone` ;
- `config_source.path` ;
- `config_source.loaded_at` ;
- `config_source.stale`.

Si `stale=true`, afficher un diagnostic du type « configuration modifiée depuis le démarrage du service API — restart requis ».

## 4. Titre automatique

Lorsqu'une session était `Sans titre`, la completion d'un batch peut mettre à jour `session.title`. L'UI doit donc rafraîchir la session après passage d'un batch à `completed`. Ne pas supposer que le titre est immuable.

## 5. Comparaison live ↔ batch

```http
GET /api/v1/batch-transcriptions/{batch_id}/comparison
```

Les champs `word_agreement`, `word_edit_distance`, `change_count` servent au résumé. `changes` permet une vue diff avancée. La comparaison est textuelle/normalisée et ne prétend pas aligner les segmentations temporelles 1:1.

## 6. Promotion vers le transcript principal

Toujours demander une confirmation utilisateur. Prévisualiser avec :

```http
POST /api/v1/batch-transcriptions/{batch_id}/promote
Content-Type: application/json

{"dry_run": true}
```

Puis, après confirmation :

```http
POST /api/v1/batch-transcriptions/{batch_id}/promote
Content-Type: application/json

{"dry_run": false}
```

Après succès, rafraîchir le transcript de session et les détails session. La promotion crée une nouvelle révision et supersède les segments visibles précédents ; elle ne détruit pas l'historique.

## 7. Documents/PJ

Le comportement API 1.17 reste inchangé : un batch terminé publie un `SessionDocument` avec `mode=batch_transcript`, `filename` et `download_url` via la liste des documents.

## 8. Compatibilité

Le frontend doit vérifier `/api/v1/health.api_version`. Les fonctions comparaison/promotion/suppression pending et `config_source` nécessitent API >= 1.18.0.
