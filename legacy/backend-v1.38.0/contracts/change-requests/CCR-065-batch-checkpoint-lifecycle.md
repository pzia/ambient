# CCR-065 — Cycle de vie des checkpoints batch

Statut : **Released** — backend 1.38.0 / API 1.29.0 / SQLite v25.

`batch_transcription_chunks` sert uniquement à la reprise d'un batch STT incomplet. Les checkpoints sont supprimés lors du commit final du batch afin d'éviter la conservation répétée des snapshots `cluster_state_json`. Une commande de maintenance bornée permet de purger les anciennes bases sans transaction géante ni WAL incontrôlé.
