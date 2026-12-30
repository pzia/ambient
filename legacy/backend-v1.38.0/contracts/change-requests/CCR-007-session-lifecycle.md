# CCR-007 — Cycle de vie explicite des sessions

Status: released  
Requested by: UI  
Created: 2026-08-27  
Decision: accepted-with-changes  
Contract version: 1.5.0  
Released in backend: 1.12.0

## Backend decision

La création est coordonnée avec le daemon. `replace_active` est explicite et vaut `false` par défaut. Une création n'est confirmée qu'après ACK du daemon.

La suppression est physique et métier, seulement pour une session fermée/non occupée. Elle nettoie transcript, jobs/spool, samples, PJ, documents, suggestions et données locales de speaker. Les profils globaux ne sont jamais supprimés du seul fait de la suppression d'une session. Les embeddings confirmés sont conservés en détachant leur provenance de session; les opérations d'audit dépendantes deviennent non-undoables.

## Final contract

- `POST /api/v1/sessions`
- `DELETE /api/v1/sessions/{session_id}`

Voir `openapi.yaml` et les release notes API 1.5.0 pour le détail des erreurs.
