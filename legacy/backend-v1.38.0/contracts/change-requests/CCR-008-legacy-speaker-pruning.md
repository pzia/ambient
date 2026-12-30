# CCR-008 — Nettoyage contrôlé des profils speakers historiques parasites

Status: released  
Requested by: backend/user workflow  
Created: 2026-08-28  
Decision: accepted-with-changes  
Contract version: 1.6.0  
Released in backend: 1.13.0

## Need

Les versions antérieures ont pu créer de nombreux profils globaux `unknown` rendus dans l'UI comme « Profil #N ». Il faut permettre un nettoyage sans SQL manuel et sans perdre les preuves acoustiques encore réutilisables.

## Backend decision

La purge est toujours explicite et précédée d'un dry-run côté UI/CLI. Un profil est protégé s'il est nommé/confirmé, s'il porte une attribution humaine, ou s'il est référencé par une opération speaker auditée. Les embeddings récupérables sont convertis en `speaker_observations` session-local avant suppression du profil; les segments sont détachés et restent dans le transcript.

## Final contract

- `GET /api/v1/speaker-prune-candidates`
- `POST /api/v1/speaker-prune`

L'UI doit afficher la liste/compteurs du dry-run et demander une confirmation destructive avant `dry_run=false`.
