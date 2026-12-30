# Frontend handoff — API 1.25.0 / backend 1.34.0

SQLite : **v23** (migration automatique depuis v22).

## Changement UI — progression batch

`BatchTranscription` ajoute de manière additive :

- `progress: number | null` — fraction `0..1` ;
- `audio_total_seconds: number | null` ;
- `audio_processed_seconds: number` ;
- `audio_remaining_seconds: number | null` ;
- `eta_seconds: number | null` ;
- `current_chunk`, `chunk_count` ;
- `effective_rtf`, `processing_elapsed_seconds`.

L’IHM peut afficher une barre uniquement quand `progress != null`. L’ETA est une estimation **backend** et doit rester masquée quand `eta_seconds == null`.

La progression avance uniquement après validation/persistance d’un chunk. En cas de restart, CCR-054 + SQLite v23 conservent le même `batch_id`, la progression déjà acquise et les checkpoints : les chunks terminés ne sont pas retranscrits.

Pour un batch `completed`, attendre `progress=1.0`, `audio_remaining_seconds=0`, `eta_seconds=0`. Pour `failed` ou `cancelled`, conserver visuellement la dernière progression retournée sans la transformer en 100 %.

Les CCR-051/052/053 sont des refactorings internes et ne demandent aucune adaptation frontend. Aucune route existante n’est supprimée ou renommée.
