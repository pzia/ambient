# CCR-045 — Dissocier l’enregistrement de la transcription live

Status: **resolved**  
Requested by: **User / UI**  
Created: **2026-09-08**  
API target: **v1.21.0**  
Backend target: **v1.30.0**  
Breaking requested: **no**  
Priority: **P1**

## 1. Besoin UX

L’enregistrement audio et la transcription STT live doivent devenir deux contrôles distincts.

L’UI cible doit proposer :

- un bouton principal **Record** : active/désactive la capture/enregistrement audio ;
- lorsque Record est actif, un contrôle **Transcription live** : active/désactive le STT live sans arrêter l’enregistrement.

La préférence **Transcription live ON/OFF** doit être persistante.

Exemple : si l’utilisateur désactive le live, arrête Record puis redémarre Record plus tard, le live doit rester désactivé jusqu’à ce qu’il soit réactivé explicitement.

## 2. Sémantique proposée

Trois états distincts :

```text
recording_enabled
live_transcription_preference
live_transcription_active
```

avec :

```text
live_transcription_active =
    recording_enabled && live_transcription_preference
```

### Record OFF

- aucune nouvelle capture audio ;
- aucun nouveau segment live ;
- `live_transcription_preference` n’est pas modifiée.

### Record ON + Live OFF

- l’audio est capturé et conservé selon la politique normale ;
- aucun STT live n’est envoyé/exécuté ;
- la session reste éligible à un traitement batch ultérieur ;
- l’activation live ultérieure ne doit pas rétro-transcrire silencieusement l’audio déjà enregistré, sauf action explicite séparée.

### Record ON + Live ON

- capture audio normale ;
- STT live actif sur les nouveaux segments à partir de l’activation.

## 3. Persistance

`live_transcription_preference` doit survivre :

- à un stop/start de Record ;
- à un restart daemon/API ;
- à une reconnexion/rechargement de l’UI.

Le backend est l’autorité de cet état ; l’UI ne doit pas le conserver uniquement en localStorage.

Le mécanisme exact (SQLite/config dédiée) reste à arbitrer.

## 4. API proposée

État :

```http
GET /api/v1/capture/state
```

Réponse indicative :

```json
{
  "recording_enabled": true,
  "live_transcription_preference": false,
  "live_transcription_active": false
}
```

Contrôle Record :

```http
PATCH /api/v1/capture/state
```

```json
{"recording_enabled": true}
```

Contrôle live :

```http
PATCH /api/v1/capture/state
```

```json
{"live_transcription_preference": false}
```

Le contrat final peut séparer les endpoints, mais les deux états doivent rester indépendants.

## 5. CLI proposée

```bash
ambient-transcriber record start
ambient-transcriber record stop

ambient-transcriber live-transcription on
ambient-transcriber live-transcription off

ambient-transcriber capture-state
```

Les noms exacts peuvent être harmonisés avec la CLI existante.

## 6. UI

Surface principale recommandée :

```text
[ Record ● ]    [ Transcription live ON/OFF ]
```

Règles :

- le bouton Record contrôle uniquement la capture ;
- le toggle live ne détruit ni ne ferme la session ;
- lorsque Record est OFF, le toggle live reste visible ou consultable comme préférence, mais son état effectif est inactif ;
- au prochain Record ON, la préférence live précédente est réappliquée ;
- l’UI distingue clairement « préférence live ON » de « live actuellement actif ».

## 7. Interaction avec batch

Le mode **Record ON + Live OFF** est un cas nominal :

- l’audio doit rester disponible pour le batch ;
- aucune transcription live ne doit être créée ;
- après fermeture de session, l’auto-enqueue batch suit les règles batch normales ;
- CCR-043 reste applicable : une session déjà batchée n’est pas retraitée automatiquement.

## 8. Acceptance criteria

- [ ] Record peut être activé/désactivé sans changer la préférence live.
- [ ] Live peut être activé/désactivé pendant un enregistrement.
- [ ] Record ON + Live OFF continue d’enregistrer l’audio.
- [ ] Record ON + Live OFF n’exécute pas de STT live.
- [ ] La préférence live survit à un cycle Record OFF/ON.
- [ ] La préférence live survit à un restart des services.
- [ ] L’activation live en cours de session ne rétro-traite pas automatiquement l’audio antérieur.
- [ ] L’UI reflète séparément préférence et état effectif.
- [ ] Le batch reste utilisable pour une session enregistrée sans live.
- [ ] Évolution additive et capability-gated.


## Backend decision

Resolved in Ambient Transcriber **1.30.0 / API 1.21.0 / SQLite v21**.
