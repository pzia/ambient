# CCR-002 — Préécoute d’un speaker sans réingestion du playback

Status: proposed  
Requested by: UI  
Created: 2026-08-19  
API target: v1.x  
Breaking requested: no  
Priority: P1

## 1. UX need

Lorsqu’un speaker de session (`S1`, `S2`, …) est ambigu, l’utilisateur doit pouvoir écouter un court extrait audio **déjà capturé** pour confirmer ou corriger son identité.

Cette préécoute ne doit jamais être réenregistrée par le dispositif ambiant puis réinjectée dans STT, diarisation, embeddings ou création de nouveaux samples.

## 2. User story

> En tant qu’utilisateur, je veux écouter quelques secondes représentatives de `S1` avant de confirmer son identité, afin d’éviter un mauvais matching sans que la lecture du sample pollue la conversation en cours.

## 3. Current limitation

Le contrat actuel permet d’obtenir des métadonnées de samples de profils, mais ne définit pas un workflow de préécoute de l’audio existant coordonné avec la capture ambiante.

Un simple `<audio>` côté navigateur serait insuffisant : si les haut-parleurs rejouent le sample alors que le micro/captureur reste actif, le playback peut être repris comme une nouvelle parole, retranscrit et éventuellement utilisé pour de nouveaux embeddings.

## 4. Requested information / capability

Le backend doit fournir une capacité de **preview audio isolée** qui :

- lit uniquement un audio/sample déjà capturé ;
- ne relance aucun enregistrement, STT, diarisation ni calcul d’embedding pour cette lecture ;
- établit avant le début du playback une fenêtre d’exclusion connue du pipeline de capture ;
- termine cette exclusion à la fin/annulation du playback, avec timeout de sécurité ;
- applique une petite marge temporelle avant/après la lecture pour absorber latence et réverbération ;
- garantit que les frames capturées pendant cette fenêtre ne peuvent créer ni utterance, ni segment diarizé, ni sample, ni référence acoustique positive/négative ;
- ne dépend pas uniquement de l’echo cancellation/AEC, qui peut rester une protection complémentaire ;
- documente le comportement si une parole réelle survient simultanément pendant la preview.

La capacité doit fonctionner sans exposer au frontend l’accès direct aux fichiers audio internes.

## 5. Proposed contract (optional)

La forme exacte reste une décision backend. Une possibilité est un lease de preview :

### Start preview

```http
POST /api/v1/sessions/{session_id}/speaker-samples/{sample_id}/preview
```

Réponse indicative :

```json
{
  "preview_id": "opaque-id",
  "audio_url": "/api/v1/audio-previews/opaque-id/media",
  "expires_at": "2026-08-19T12:00:30Z"
}
```

Le backend ouvre la fenêtre d’exclusion **avant** de rendre le média lisible. `audio_url` doit rester relatif et local.

### End preview

```http
DELETE /api/v1/audio-previews/{preview_id}
```

La fermeture doit être idempotente. Un timeout backend ferme automatiquement une preview abandonnée (onglet fermé, crash navigateur, perte réseau locale).

### Alternative acceptable

Le backend peut proposer une autre forme de contrat si elle apporte les mêmes garanties atomiques « preview + exclusion capture ».

### Expected errors

À documenter au minimum : session inconnue, sample inconnu/non disponible, preview expirée, capture indisponible, conflit de preview si plusieurs lectures simultanées ne sont pas supportées.

## 6. UX expectations

- action `▶ Écouter un extrait` depuis le dialogue d’identification ;
- état de chargement court puis lecture/pause/stop ;
- aucun accès micro demandé par le frontend ;
- stop explicite lors de la fermeture du dialogue ;
- expiration/erreur de preview affichée sans modifier l’identité ;
- la lecture ne doit pas déplacer le scroll du transcript ;
- aucune retranscription visible de l’extrait joué.

## 7. Acceptance criteria

- [ ] Le sample lu provient d’un audio déjà capturé et ne déclenche aucun nouveau traitement STT/diarisation/embedding.
- [ ] La fenêtre d’exclusion est active avant le premier son audible et reste active jusqu’à la fin plus marge définie.
- [ ] Si le sample contient « Bonjour Jean » et est joué alors que la capture ambiante est active, aucun nouvel utterance/segment/sample correspondant à « Bonjour Jean » n’est créé par ce playback.
- [ ] Aucun embedding issu du playback n’est ajouté à un profil ou à une contrainte négative.
- [ ] L’arrêt manuel et le timeout sont idempotents et ferment l’exclusion.
- [ ] Le frontend n’utilise ni `getUserMedia` ni `MediaRecorder` pour cette fonctionnalité.
- [ ] Le contrat documente la stratégie adoptée lorsque parole réelle et preview se chevauchent.

## 8. Compatibility

Évolution additive et backward-compatible attendue dans API v1.x. L’UI n’affichera le bouton de preview que lorsque le contrat publié indiquera la capacité.

## 9. Performance / volume assumptions

- extrait typique : 5 à 15 secondes ;
- une seule preview active par session suffit pour la V1 UX ;
- lecture locale, sans dépendance Internet ;
- le backend peut limiter le nombre et la durée des samples conservés selon sa politique de rétention.

## 10. Open questions

- Le backend conserve-t-il l’audio complet temporairement ou uniquement des samples déjà extraits ?
- Quelle marge avant/après playback est nécessaire selon le pipeline de capture ?
- Peut-on préserver la parole humaine simultanée au lieu de l’exclure, et avec quelle garantie ?
- Faut-il exposer plusieurs samples classés par qualité pour un même cluster ?

---

---

# Backend decision

Status: accepted-with-changes

## Decision

Le besoin est accepté avec les garanties suivantes :

1. Ambient conserve uniquement quelques **samples audio courts** dédiés à la preview, distincts du spool STT et de l'audio complet de session.
2. Les samples sont rattachés à `session_id + speaker_cluster` et sont disponibles même si aucun profil global n'est encore confirmé.
3. La preview utilise un **lease opaque**. Une seule preview Ambient peut être active à la fois.
4. Avant de rendre le média lisible, l'API demande une exclusion ; le daemon active une **gate globale d'ingestion**, abandonne les buffers VAD/ASR courants, puis accuse réception en base. L'API ne retourne `audio_url` qu'après cet ACK et la marge pré-playback.
5. Pendant l'exclusion, PipeWire/ffmpeg continuent à lire les flux mais les frames sont jetées avant VAD/ASR. Elles ne peuvent donc produire ni transcript, diarisation, embedding, sample ni contrainte positive/négative.
6. Le `DELETE` de preview est idempotent et maintient la gate pendant `post_margin_ms`. Un timeout backend expire également le lease.
7. En V1, **une parole réelle simultanée à la preview est volontairement perdue**. C'est la seule garantie forte sans source separation/AEC de référence. L'AEC pourra rester une optimisation future, jamais la barrière de sécurité.
8. Les anciennes sessions dont l'audio temporaire a déjà été supprimé n'acquièrent pas rétroactivement de sample preview.

## Final contract

### Samples disponibles pour un speaker de session

```http
GET /api/v1/sessions/{session_id}/speakers/{speaker_cluster}/samples
```

### Démarrer une preview

```http
POST /api/v1/sessions/{session_id}/speaker-samples/{sample_id}/preview
```

Réponse `201` :

```json
{
  "preview_id": "opaque-id",
  "audio_url": "/api/v1/audio-previews/opaque-id/media",
  "expires_at": "2026-08-21T18:30:00+02:00",
  "pre_margin_ms": 300,
  "post_margin_ms": 800
}
```

### Lire le média

```http
GET /api/v1/audio-previews/{preview_id}/media
```

Supporte `Range: bytes=...` et `206 Partial Content`.

### Terminer la preview

```http
DELETE /api/v1/audio-previews/{preview_id}
```

Idempotent pour un lease existant.

### Errors

- `400 invalid_session_id`
- `400 invalid_sample_id`
- `404 session_not_found`
- `404 speaker_cluster_not_found`
- `404 speaker_sample_not_found`
- `404 preview_not_found`
- `409 preview_conflict`
- `409 sample_not_previewable`
- `409 preview_not_active`
- `410 preview_expired`
- `503 capture_coordination_unavailable`

## Contract version

API **1.2.0** — MINOR additive, backward-compatible.

## Released in backend

Ambient Transcriber **1.9.0**.
