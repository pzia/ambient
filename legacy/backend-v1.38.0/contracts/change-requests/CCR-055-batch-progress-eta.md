# CCR-055 — Progression et ETA des batchs

Status: **resolved**  
Requested by: **UI**  
Created: **2026-09-09**  
API target: **v1.25.0 (proposed)**  
Backend target: **v1.34.0 (proposed)**  
Breaking requested: **no**  
Priority: **P1**

## 1. Besoin UX

L’UI peut aujourd’hui afficher l’état d’un batch (`pending`, `running`, `cancelling`, `cancelled`, `completed`, `failed`), lancer un `Run now` et annuler un traitement, mais elle ne dispose d’aucune métrique contractée permettant d’afficher une progression fiable.

L’UI ne doit donc pas inventer de pourcentage, de durée restante ni d’ETA à partir du seul temps écoulé.

## 2. Contrat demandé

Étendre `BatchTranscription` de manière additive avec :

```json
{
  "progress": 0.42,
  "audio_total_seconds": 3600.0,
  "audio_processed_seconds": 1512.0,
  "audio_remaining_seconds": 2088.0,
  "eta_seconds": 980
}
```

Règles :

- `progress`: `0.0` à `1.0`, ou `null` si indéterminable ;
- `audio_total_seconds`: durée audio totale ;
- `audio_processed_seconds`: durée des chunks effectivement terminés ;
- `audio_remaining_seconds`: `max(total - processed, 0)` ;
- `eta_seconds`: estimation backend, ou `null` tant qu’elle n’est pas suffisamment fiable.

## 3. Sémantique

La progression avance uniquement sur les **chunks terminés et persistés**. Le chunk en cours n’est pas considéré comme traité avant validation.

Cette règle garantit une progression monotone et évite les reculs artificiels.

## 4. Restart / recovery

Compatible CCR-054 :

- conserver les chunks déjà terminés après restart ;
- reprendre le même `batch_id` ;
- ne pas remettre la progression à zéro ;
- recalculer l’ETA à partir de l’état repris.

## 5. ETA

L’ETA est dérivée du débit observé côté backend, par exemple :

```text
effective_rtf = processing_elapsed_seconds / audio_processed_seconds
eta_seconds   = audio_remaining_seconds * effective_rtf
```

avec lissage si nécessaire.

Tant que l’échantillon est insuffisant :

```json
{"eta_seconds": null}
```

## 6. Champs complémentaires optionnels

```json
{
  "current_chunk": 6,
  "chunk_count": 15,
  "effective_rtf": 0.47
}
```

## 7. API / SSE

Exposer ces champs au minimum dans :

- `GET /api/v1/batch/status` ;
- `GET /api/v1/sessions/{id}/batch-transcriptions` ;
- toute représentation détaillée d’un batch existante.

Si le SSE transporte les changements d’état batch, publier aussi la progression à une fréquence raisonnable.

## 8. UI expectations

L’UI peut :

- afficher une barre seulement si `progress != null` ;
- afficher le pourcentage depuis `progress` ;
- afficher durée traitée/restante ;
- afficher l’ETA uniquement si `eta_seconds != null` ;
- rester en état indéterminé sinon.

## 9. Acceptance criteria

- [x] Un batch `running` expose une progression backend fiable.
- [x] La progression est monotone.
- [x] Elle est basée sur les chunks terminés/persistés.
- [x] Un restart ne remet pas artificiellement la progression à zéro.
- [x] `eta_seconds` peut être `null`.
- [x] L’UI n’a pas à estimer elle-même le débit.
- [x] La progression atteint `1.0` pour un batch `completed`.
- [x] Les états `cancelled`/`failed` conservent la dernière progression connue.
- [x] Le contrat reste additif pour les anciens clients.


---

## Backend decision

Status: **resolved**

Released in **backend 1.34.0 / API 1.25.0 / SQLite v23**.

La mise en œuvre reste additive et conserve les façades/interfaces publiques nécessaires à la compatibilité.
