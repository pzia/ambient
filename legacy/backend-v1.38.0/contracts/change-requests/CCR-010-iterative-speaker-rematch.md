# CCR-010 — Rematching itératif des speakers après corrections humaines

Status: released  
Requested by: user/UI workflow  
Created: 2026-08-28  
Decision: accepted-with-changes  
Contract version: 1.6.0  
Released in backend: 1.13.0

## Need

Après avoir identifié manuellement plusieurs extraits d'une même personne, les références globales du profil deviennent meilleures. Le backend doit pouvoir réexaminer les speakers encore `unresolved` des anciennes sessions en utilisant ces nouvelles preuves.

## Backend decision

Le rematching rescane uniquement les `speaker_observations` conservées. Il respecte les contraintes négatives humaines et plafonne l'influence des références d'un même device. Une suggestion LLM textuelle déjà persistée pour le même cluster/profil peut contribuer au score combiné, sans appel LLM implicite.

Le résultat est toujours une proposition. Aucun `speaker_profile_id` n'est modifié tant qu'un utilisateur n'accepte pas explicitement. Le rejet crée une contrainte négative persistante pour éviter la reproposition.

## Final contract

- `POST /api/v1/sessions/{session_id}/speaker-rematch`
- `GET /api/v1/sessions/{session_id}/speaker-rematch-suggestions`
- `POST /api/v1/sessions/{session_id}/speaker-rematch-suggestions/{suggestion_id}/accept`
- `POST /api/v1/sessions/{session_id}/speaker-rematch-suggestions/{suggestion_id}/reject`

L'UI peut proposer un workflow « Réanalyser les inconnus » puis une file de cartes accepter/rejeter avec scores acoustique, textuel, marge, nombre d'observations et diversité de devices.
