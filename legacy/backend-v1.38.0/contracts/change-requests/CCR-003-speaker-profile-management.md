# CCR-003 — Gestion avancée et réversible des profils speakers

Status: released  
Requested by: Backend/Product backlog  
Created: 2026-08-26  
API target: v1.x  
Breaking requested: no  
Priority: P1

## UX need

Permettre à l'utilisateur de corriger durablement les erreurs de profils globaux : fusionner deux profils qui représentent la même personne, extraire un speaker de session incorrectement rattaché, consulter l'historique de ces opérations et les annuler lorsque cela reste sûr.

## Backend decision

Status: accepted-with-changes

- `merge` est non destructif : le profil source reste auditable avec `status=merged` et `merged_into_profile_id`.
- `split` porte sur un `(session_id, speaker_cluster)` et crée un nouveau profil.
- chaque mutation produit une opération auditée avec identifiant opaque ;
- `undo` est idempotent, mais retourne `409 speaker_operation_conflict` si les données ont été modifiées de façon incompatible depuis l'opération ;
- aucun profil n'est physiquement supprimé lors d'un merge.

## Final contract

- `POST /api/v1/speakers/{profile_id}/merge`
- `POST /api/v1/speakers/{profile_id}/split`
- `GET /api/v1/speaker-operations`
- `POST /api/v1/speaker-operations/{operation_id}/undo`

## Contract version

API 1.3.0

## Released in backend

ambient-transcriber 1.10.0
