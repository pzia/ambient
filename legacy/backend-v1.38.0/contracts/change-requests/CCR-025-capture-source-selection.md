# CCR-025 — Sélection persistante des sources de capture et de retraitement

Status: resolved  
Created: 2026-09-03  
Resolved in: Ambient 1.22.0 / API 1.14.0 / SQLite v18  
Priority: P0  
Breaking: no

## Need

Éviter de transcrire simultanément plusieurs microphones portant la même conversation (ex. micro PC + smartphone) et permettre à l'UI de montrer clairement quelles sources sont utilisées.

## Delivered

- `GET /api/v1/capture-sources` : inventaire des microphones/sorties, préférence explicite et sélection effective ;
- `PATCH /api/v1/capture-sources/preferences` : applique atomiquement une liste `{key, enabled}` ;
- préférences persistées dans SQLite (`capture_source_preferences`) ;
- une préférence explicite `false` neutralise la découverte automatique ;
- une préférence explicite `true` force l'observation de la source même non-default ;
- `capture_all_physical_microphones` passe à `false` par défaut pour les nouvelles configurations ;
- les archives de session exposent `source_key` ;
- `POST /sessions/{id}/audio/reprocess` accepte `source_keys` en plus de `archive_ids`.

Les clés sont stables dans la forme `input:<node>` ou `output:<sink>`.

## Acceptance

1. Désactiver le micro smartphone empêche de nouveaux chunks STT issus de cette source.
2. Le micro par défaut reste actif sans préférence explicite.
3. Une source explicitement activée peut être capturée même si elle n'est pas default.
4. L'UI peut afficher la différence entre auto/default et préférence utilisateur.
5. Le retraitement peut cibler seulement les archives d'une source donnée.
