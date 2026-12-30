# CCR-009 — Correction intra-segment multi-speaker

Status: released  
Requested by: user/UI workflow  
Created: 2026-08-28  
Decision: accepted-with-changes  
Contract version: 1.6.0  
Released in backend: 1.13.0

## Need

Un segment STT/diarisation peut contenir les paroles de deux personnes sous un seul label. Réattribuer tout le cluster ne permet pas de corriger ce cas.

## Backend decision

Le backend permet de scinder manuellement un segment en 2 à 8 parties. Le segment original est conservé comme parent d'audit mais devient `is_superseded=1` et n'est plus exposé dans le transcript courant. Les parties ont des clusters manuels indépendants (`Mx`) si l'UI n'en fournit pas et peuvent recevoir directement un `speaker_profile_id` confirmé.

Faute de timing audio exact, les timestamps sont répartis proportionnellement au texte et chaque enfant expose `timing_approximate=true`. L'opération est réversible tant qu'aucun enfant n'a lui-même été superseded par une correction ultérieure.

## Final contract

- `POST /api/v1/segments/{segment_id}/split`
- `GET /api/v1/sessions/{session_id}/segment-splits`
- `POST /api/v1/segment-split-operations/{operation_id}/undo`

L'UI doit signaler visuellement les timings approximatifs et proposer l'undo depuis l'historique de correction.
