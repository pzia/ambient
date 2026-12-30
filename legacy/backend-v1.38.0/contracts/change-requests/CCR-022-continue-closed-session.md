# CCR-022 — Continuer une session fermée disposant encore de son enregistrement

Status: resolved  
Requested by: UI / session lifecycle workflow  
Created: 2026-09-03  
API target: 1.13.0  
Priority: P1  
Breaking requested: no

## Need

L’utilisateur doit pouvoir reprendre une ancienne session de capture fermée et la remettre comme session courante afin que la conversation continue dans **la même session** : même `session_id`, mêmes pièces jointes, documents, speakers et transcript historique.

Cette action ne doit être proposée que si l’enregistrement historique de la session est encore réellement disponible.

## Current contract

API 1.11.0 permet :

```http
POST /api/v1/sessions
```

pour créer une nouvelle session live, éventuellement avec `replace_active=true`, mais ne permet pas de réouvrir une session existante fermée.

`POST /api/v1/control/resume` reprend la capture globale après une pause ; il ne choisit pas une ancienne session comme cible.

L’état audio existant permet déjà de vérifier la présence d’archives via :

```http
GET /api/v1/sessions/{session_id}/audio
```

avec `audio_retained` et `archives[].available`.

## Requested capability

Mutation proposée :

```http
POST /api/v1/sessions/{session_id}/continue
```

Body :

```json
{
  "replace_active": false
}
```

`replace_active` reprend la sémantique de création de session : `false` par défaut ; si une autre session live est active, l’opération échoue avec conflit. Avec `true`, le backend ferme proprement la session active après flush/ACK du daemon puis réactive la session demandée dans une seule transition coordonnée.

## Eligibility

La continuation n’est autorisée que si toutes les conditions sont vraies :

- la session existe ;
- son statut courant est fermé (`closed` ou valeur contractuelle équivalente publiée par le backend) ;
- son origine est `live_capture` ;
- `GET /sessions/{session_id}/audio` indique qu’au moins une archive historique possède `available=true` ;
- aucun job ou lease incompatible ne rend la session occupée ;
- le daemon de capture peut ACK la transition.

La seule présence du transcript ne suffit pas. Si l’audio a été purgé, la session reste consultable mais n’est plus continuable.

## Audio retention rule

Au moment d’accepter la continuation, le backend doit empêcher que l’archive historique éligible disparaisse pendant la transition. Il peut la protéger implicitement contre une purge rolling, ou utiliser un verrou équivalent, tant que le comportement est explicite et observable via l’état audio.

La reprise crée une **nouvelle archive audio** pour la nouvelle période de capture. Les archives historiques ne sont ni concaténées ni réécrites.

## Timeline semantics

- `session_id` reste inchangé ;
- `started_at` reste la date de début historique de la session ;
- pendant la nouvelle période active, `ended_at` redevient `null` ;
- lors de la fermeture suivante, `ended_at` prend la date de fin la plus récente ;
- les nouveaux `started_at_ms` / `ended_at_ms` restent relatifs au `started_at` original et reflètent donc le temps réel écoulé, y compris le hiatus entre les deux périodes ;
- l’historique des périodes de capture reste observable via les `archives[].started_at` / `ended_at` distincts.

Cela préserve la correspondance entre l’affichage « heure réelle » et les timestamps du transcript.

## Proposed response

`200 OK` après ACK du daemon :

```json
{
  "id": 42,
  "origin": "live_capture",
  "status": "open",
  "title": "Réunion projet",
  "started_at": "2026-09-03T08:00:00Z",
  "ended_at": null,
  "continued_at": "2026-09-03T13:15:00Z",
  "previous_ended_at": "2026-09-03T09:12:00Z",
  "replaced_session_id": null
}
```

`continued_at` et `previous_ended_at` peuvent être propres à la réponse de mutation ; aucune réécriture de l’historique audio n’est nécessaire.

## Concurrency / replacement

Si une autre session live est active :

- `replace_active=false` -> `409 active_session_conflict` ;
- `replace_active=true` -> flush et fermeture propre de la session active, puis ouverture de la session cible ;
- si le daemon n’ACK pas l’ensemble de la transition, la cible ne doit pas être laissée faussement `open`.

La transition doit être sérialisée avec `POST /sessions` afin qu’il n’existe jamais deux sessions live courantes après succès.

## Errors

- `400 invalid_session_id`
- `404 session_not_found`
- `409 session_not_closed`
- `409 session_origin_not_continuable`
- `409 session_audio_unavailable`
- `409 active_session_conflict`
- `409 session_busy`
- `503 capture_coordination_unavailable`

Les erreurs utilisent le format normalisé avec `request_id`.

## UI acceptance

1. Une session fermée live avec archive disponible affiche **Continuer cette session**.
2. Une session sans audio disponible n’affiche pas l’action active ; un tooltip peut indiquer **Enregistrement d’origine indisponible**.
3. Après succès, la navigation reste sur le même `session_id` et son statut devient `open`.
4. Les anciens transcript, interlocuteurs, PJ et documents restent inchangés.
5. Les nouveaux passages apparaissent à la suite, avec leur heure réelle correcte malgré le hiatus.
6. Si une autre session est active, l’UI demande explicitement l’autorisation de la remplacer avant d’envoyer `replace_active=true`.
7. L’UI ne simule jamais cette fonction en créant une nouvelle session puis en fusionnant les données.

## UI compatibility

La v0.18.0 reste sur API 1.11.0 et ne peut pas réouvrir effectivement une session fermée. Le code UI peut être préparé par capability detection, mais l’action ne doit devenir active qu’après publication de cet endpoint dans une Contract Release/OpenAPI.


## Resolution

Published in Contract Release 1.13.0 / Ambient Transcriber 1.21.0.
