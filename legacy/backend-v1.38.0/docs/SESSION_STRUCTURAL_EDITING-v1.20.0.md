# Édition structurelle des sessions — API 1.20.0

Backend minimal : Ambient Transcriber 1.29.0.

## Split

```http
POST /api/v1/sessions/{session_id}/split
```

```json
{
  "before_segment_id": 812,
  "dry_run": true
}
```

La frontière canonique est le premier segment actif de la partie droite. Le backend refuse une frontière qui traverserait un autre segment actif. Le dry-run retourne les compteurs gauche/droite, disponibilité audio, documents/PJ/batchs conservés sur la source et avertissements.

L’exécution (`dry_run:false`) crée deux nouvelles sessions. La source reste conservée et devient superseded par l’opération. Les archives audio disponibles sont découpées exclusivement côté backend. Sans média exploitable, un résultat transcript-only reste autorisé et n’est pas présenté comme rebatchable.

## Merge

```http
POST /api/v1/sessions/merge
```

```json
{
  "session_ids": [42, 43],
  "order": [42, 43],
  "dry_run": true
}
```

La V1 fusionne exactement deux sessions fermées, chronologiquement ordonnées et sans chevauchement. Une troisième session est créée ; les deux sources restent auditables. Les labels locaux `S1/S2` sont remappés indépendamment par source et ne valent jamais identité globale. Les `speaker_profile_id` déjà confirmés sont conservés.

Le résultat fusionné ne reçoit de média batchable que si les deux sessions sources ont une couverture audio utilisable. Une couverture partielle produit volontairement une session transcript-only avec avertissement.

## Historique / audit

```http
GET /api/v1/session-structure-operations
GET /api/v1/session-structure-operations/{operation_id}
```

Documents, PJ et versions batch historiques restent sur les sessions sources. Ils ne sont jamais découpés/fusionnés silencieusement.
