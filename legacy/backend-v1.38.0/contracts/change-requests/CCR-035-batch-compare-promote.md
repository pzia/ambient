# CCR-035 — Comparaison et promotion explicite d'un batch

Status: **resolved**  
API target: **v1.18.0**  
Backend target: **v1.27.0**

## Decision

Un batch reste indépendant du transcript live jusqu'à une action utilisateur explicite.

### Comparaison

`GET /api/v1/batch-transcriptions/{batch_id}/comparison` compare le texte batch au transcript live visible courant. La réponse contient nombre de mots, distance d'édition, taux d'accord et jusqu'à 100 blocs de changements normalisés.

### Promotion

`POST /api/v1/batch-transcriptions/{batch_id}/promote` promeut un batch `completed` non vide en **nouvelle révision** du transcript principal. `{"dry_run":true}` retourne uniquement le plan.

La promotion marque les segments live visibles courants `is_superseded=1`, puis crée de nouveaux segments depuis le batch en préservant timestamps et informations speaker disponibles. Les anciennes révisions restent en base ; il n'y a aucune promotion automatique.
