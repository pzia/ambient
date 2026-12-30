# CCR-014 — Affectations complètes d'un profil speaker global

Status: resolved  
Requested by: UI / speaker maintenance  
Created: 2026-08-29  
API target: 1.11.0  
Backend target: 1.18.0  
Breaking requested: no  
Priority: P1

## UX need

Depuis un profil global, l'utilisateur doit pouvoir comprendre où cette identité est utilisée et corriger facilement une mauvaise affectation sans parcourir les sessions une par une.

## Current limitation

API 1.8.0 permet merge/split, désidentification d'un cluster dans une session et samples, mais ne publie pas une vue exhaustive des couples `(session_id, speaker_cluster)` associés à un profil global.

## Requested capability

Lister les affectations actives d'un profil avec, au minimum :

- `session_id`, titre/date de session ;
- `speaker_cluster` ;
- méthode et confiance d'association ;
- durée/nombre de segments ;
- sample/preview disponible si applicable ;
- provenance humaine/automatique ;
- contraintes/rejets pertinents.

## Proposed contract

```http
GET /api/v1/speakers/{profile_id}/assignments?limit=...&offset=...
```

Une mutation bulk pourra être discutée séparément ; la V1 peut réutiliser les mutations existantes de désidentification/split par affectation afin de conserver des corrections explicites et auditables.

## UX acceptance

L'UI peut afficher une vue « Utilisé dans » sur le profil global et permettre : écouter, ouvrir la session au passage concerné, désidentifier ou splitter l'affectation avec confirmation humaine.


## Resolution 1.18.0

Implémenté dans Ambient Transcriber 1.18.0 / API 1.11.0. Voir les release notes du contrat 1.11.0 pour les routes finales.
