# Frontend handoff — API 1.19.0 / Backend 1.28.0

Source de vérité : `contracts/openapi.yaml`. Ce document décrit uniquement les changements nécessaires au projet UI par rapport à l'API 1.18.0.

## 1. Sélecteur STT

Découverte :

```http
GET /api/v1/stt/models
```

Utiliser `items[].id` comme valeur technique et `items[].display_name` comme libellé. Afficher au minimum `backend`, `model`, `selectable`, ainsi que `active.live` et `active.batch`.

Ne proposer une action de sélection que lorsque `selectable === true`.

Mutation :

```http
PATCH /api/v1/stt
Content-Type: application/json

{"scope":"live","model_id":"whisper-turbo"}
```

ou :

```json
{"scope":"batch","model_id":"whisper-small"}
```

Le choix live et le choix batch sont indépendants.

Après succès, si `restart_required=true`, afficher clairement que les services doivent être redémarrés. `restart_components` donne les unités concernées. `GET /api/v1/stt` permet de rafraîchir l'état et détecte également une divergence avec le snapshot daemon lorsqu'il est disponible.

Erreurs attendues :

- `400 unknown_stt_model` : l'ID n'existe plus ; rafraîchir le catalogue ;
- `409 stt_model_not_available` : profil connu mais indisponible sur cette machine.

## 2. Planning batch à deux classes

`GET /api/v1/batch/status` reste la source unique de vérité.

Nouveaux champs :

```json
{
  "schedule": {
    "guarded_windows": ["19:00-23:00", "07:00-09:00"],
    "unrestricted_windows": ["23:00-07:00"],
    "active_mode": "unrestricted",
    "block_reason": "none",
    "legacy_windows_in_use": false
  }
}
```

Libellés UI recommandés :

- `guarded_windows` → **Batch si machine libre** ;
- `unrestricted_windows` → **Batch autorisé même en activité**.

`active_mode` :

- `closed` : aucune plage ouverte ;
- `guarded` : plage ouverte, garde-fous live/queue appliqués ;
- `unrestricted` : plage ouverte, garde-fous live/queue ignorés.

En mode `guarded`, afficher `block_reason` si différent de `none` : `live_session_open` ou `processing_queue_busy`.

Le champ racine `windows` reste présent pour compatibilité 1.18 mais une UI 1.19 doit privilégier `schedule.guarded_windows` / `schedule.unrestricted_windows`.

## 3. Compatibilité

- Fonctionnalités CCR-036/037 : API >= 1.19.0.
- Les fonctionnalités batch API 1.18 restent inchangées (cartes, suppression pending, comparaison, promotion, documents/PJ).
- Vérifier la version via `/api/v1/health.api_version` avant d'afficher le sélecteur STT ou le planning dual.
