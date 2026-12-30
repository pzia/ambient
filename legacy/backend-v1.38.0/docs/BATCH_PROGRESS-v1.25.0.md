# Progression batch — API 1.25.0

## Contrat

Une `BatchTranscription` peut exposer :

```json
{
  "state": "running",
  "progress": 0.42,
  "audio_total_seconds": 3600.0,
  "audio_processed_seconds": 1512.0,
  "audio_remaining_seconds": 2088.0,
  "eta_seconds": 980,
  "current_chunk": 6,
  "chunk_count": 15,
  "effective_rtf": 0.47,
  "processing_elapsed_seconds": 710.6
}
```

`progress` et `eta_seconds` peuvent être `null` lorsqu’ils ne sont pas déterminables. L’UI ne recalcule pas son propre ETA.

## Invariant de checkpoint

La progression est basée uniquement sur les chunks terminés **et persistés** dans `batch_transcription_chunks`. Le chunk en cours ne fait pas avancer le compteur avant que son résultat soit validé.

Après crash/restart, le même job CCR-054 recharge ses checkpoints. Les segments/warnings/état de clustering déjà validés sont restaurés et le STT n’est pas rappelé pour ces tranches. La progression ne repart donc pas de zéro.

## ETA

Le backend utilise le débit réellement observé :

```text
effective_rtf = processing_elapsed_seconds / audio_processed_seconds
eta_seconds   = audio_remaining_seconds * effective_rtf
```

L’ETA est indicative. Pour un batch achevé : `progress=1.0`, restant `0`, ETA `0`.

## Endpoints

Les champs sont présents sur les représentations `BatchTranscription`, notamment :

- `GET /api/v1/batch/status` (`recent`) ;
- `GET /api/v1/sessions/{session_id}/batch-transcriptions` ;
- `GET /api/v1/batch-transcriptions/{batch_id}`.
