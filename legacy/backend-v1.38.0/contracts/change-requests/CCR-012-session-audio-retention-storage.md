# CCR-012 — Session audio retention and persistent storage location

Status: accepted-with-changes  
API target: 1.8.0  
Backend target: 1.15.0  
Breaking: no

## Need

Conserver suffisamment d’audio de session pour pouvoir terminer ou retraiter une transcription après quota/panne STT, avec emplacement disque configurable. Permettre également de déplacer l’ensemble des données persistantes Ambient vers une nouvelle racine.

## Backend decision

Accepted with changes:

1. l’audio retenu est un flux WAV continu par stream rattaché à la session, séparé du spool STT ;
2. politique `none|rolling|flagged-only|all`, quota disque strict et protection `keep_audio` ;
3. lecture uniquement via un lease coordonné avec le daemon afin d’éviter la réingestion du playback ;
4. `storage.data_root` devient la racine logique des données persistantes et `storage.retained_audio_path` peut être sur un emplacement distinct ;
5. la migration physique reste une commande CLI locale, car elle doit arrêter les services, effectuer un backup SQLite WAL-safe, vérifier la copie, réécrire les chemins persistés puis redémarrer les services antérieurement actifs ;
6. l’ancienne arborescence est conservée par défaut. `--remove-source` est explicitement destructif.

## Public contract

- `GET /api/v1/audio-retention`
- `GET /api/v1/storage`
- `GET /api/v1/sessions/{session_id}/audio`
- `POST|DELETE /api/v1/sessions/{session_id}/audio/retain`
- `POST /api/v1/sessions/{session_id}/audio/{archive_id}/preview`
- média via le lease existant `/api/v1/audio-previews/{preview_id}/media`

## UI requirements

Afficher disponibilité, durée/taille, source, protection et politique de rétention. Le bouton lecture doit toujours créer une preview protégée avant de charger le média. La migration de stockage doit être présentée comme une opération CLI/administration locale, pas simulée par le frontend.
