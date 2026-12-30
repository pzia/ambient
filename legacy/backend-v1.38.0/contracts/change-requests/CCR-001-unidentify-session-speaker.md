# CCR-001 — Désidentifier un speaker de session

Status: released  
Requested by: UI  
Created: 2026-08-19  
API target: v1.x  
Breaking requested: no  
Priority: P1

## 1. UX need

Permettre à l'utilisateur de supprimer explicitement l'association entre un speaker de session (`S1`, `S2`, …) et un profil global, sans supprimer le profil global lui-même.

## 2. Current limitation

Le contrat 1.0.1 permet uniquement `POST /api/v1/sessions/{session_id}/speaker-matches` pour créer/confirmer une association. Il n'existe aucune mutation publique pour revenir à l'état non identifié.

## 3. Requested capability

- retirer l'identité globale de tout le cluster intra-session ;
- conserver le profil global ;
- après rejet d'un matching automatique incorrect, empêcher que la même association soit immédiatement reproposée automatiquement.

## 4. Backend decision

Status: accepted-with-changes

Le backend publie :

```http
DELETE /api/v1/sessions/{session_id}/speaker-matches/{speaker_cluster}
```

La suppression est **idempotente**. Elle :

1. met `speaker_profile_id = null` sur tous les segments du cluster ;
2. met `speaker_match_method = user-unidentified` ;
3. ne supprime aucun `speaker_profile` ;
4. conserve les embeddings concernés mais les marque non éligibles au matching positif ;
5. crée une contrainte négative persistante `(session_id, speaker_cluster, rejected_profile_id)` ;
6. utilise les références acoustiques négatives de la session pour bloquer la reproposition immédiate du profil rejeté même si un nouveau chunk apparaît d'abord sous un cluster provisoire distinct ;
7. autorise un futur `POST` manuel vers ce même profil : la confirmation humaine est autoritaire et lève alors uniquement le rejet correspondant.

## 5. Error behavior

- `400 invalid_session_id` : identifiant de session non entier ;
- `404 session_not_found` : session inexistante ;
- `404 speaker_cluster_not_found` : cluster inexistant ;
- cluster déjà désidentifié : `200`, `already_unidentified=true`.

## 6. Contract version

API **1.1.0** (MINOR, backward-compatible).

## 7. Released in backend

Ambient Transcriber **1.8.0**.
