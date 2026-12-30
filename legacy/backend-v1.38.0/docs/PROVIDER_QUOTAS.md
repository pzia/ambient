# Provider quotas — API 1.11.0

Backend minimal : Ambient Transcriber 1.18.0.

## Endpoint

```http
GET /api/v1/provider-quotas
```

La réponse est strictement en lecture. Une entrée est exposée par provider/service et, lorsqu'elle est connue, par unité de quota (`requests`, `tokens`, etc.).

Champs UI importants :

- `provider_name`, `service` (`stt|llm`) ;
- `period` : période publiée explicitement par le provider, sinon `null` ;
- `used`, `limit`, `remaining`, `unit` : `null` si le provider ne publie pas la métrique ;
- `resets_at` : date de reset connue, sinon `null` ;
- `status` : `ok | warning | exhausted | unknown` ;
- `provenance` et `freshness_at` ;
- `provider_block_kind` pour corréler un blocage runtime.

## Règle UI

Ne jamais calculer une valeur manquante. `status=unknown` et les valeurs `null` sont un état normal du contrat. Un provider qui ne publie pas ses quotas doit rester affichable sans jauge chiffrée.

Les métriques connues sont capturées depuis les headers de réponse provider ; aucune clé API ou secret n'est exposé par l'endpoint.
