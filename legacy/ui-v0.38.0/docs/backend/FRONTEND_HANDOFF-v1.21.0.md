# Frontend handoff — API 1.21.0 / backend 1.30.0

## Capacités UI à intégrer

### 1. Batch — Run now

Afficher **Lancer maintenant** lorsqu’une session fermée est batchable. Utiliser `POST /api/v1/batch/run-now`. Ne jamais modifier `guarded_windows` / `unrestricted_windows` depuis ce parcours. Afficher un badge « exécution forcée » si `run_now` est vrai.

### 2. Batch — Arrêter

Pour un batch `pending|running|cancelling`, utiliser `POST /api/v1/batch-transcriptions/{id}/cancel` :

- `pending` peut revenir directement `cancelled` ;
- `running` peut répondre `202` avec `state=cancelling` : rafraîchir jusqu’à un état terminal.

Ne jamais afficher un batch `cancelled` comme résultat exploitable/completed.

### 3. Sessions déjà batchées

`BatchStatus.auto_reprocess_completed_sessions` vaut `false` par défaut. L’UI ne doit pas interpréter un changement de modèle comme une demande automatique de retraitement. Exposer une action distincte **Retraiter** qui crée explicitement une nouvelle version.

### 4. Merge

Le dry-run peut retourner `pending_batch_jobs_to_cancel`. Ces jobs **ne rendent pas le merge incompatible**. Après confirmation, ils sont annulés et, si l’audio est complet, `new_batch` identifie le batch créé sur la session fusionnée.

Un batch `running`/`cancelling` reste bloquant ; `session_structure_busy.error.details.blockers` indique le job responsable. Si l’UI supporte l’annulation batch, proposer de l’arrêter puis relancer le dry-run.

### 5. Record / Live

Source d’autorité : `GET /api/v1/capture/state`.

Présenter deux contrôles :

- **Record** → `recording_enabled` ;
- **Transcription live** → `live_transcription_preference`.

Ne pas déduire l’état du toggle Live uniquement de `live_transcription_active` : quand Record est OFF, l’activité effective est forcément false mais la préférence doit rester visible/persistante.

PATCH partiel :

```json
{"recording_enabled":true}
```

ou :

```json
{"live_transcription_preference":false}
```

### 6. Contrat

Utiliser `openapi.json|yaml` API 1.21.0 et les types TypeScript fournis. Les nouvelles surfaces sont additives ; une UI 1.20 peut continuer à fonctionner sans elles.
