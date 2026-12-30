# CCR-015 — Retraitement depuis l'audio de session retenu

Status: resolved  
Requested by: UI / recovery workflow  
Created: 2026-08-29  
API target: 1.11.0  
Backend target: 1.18.0  
Breaking requested: no  
Priority: P1

## UX need

CCR-012 conserve l'audio continu notamment pour récupérer d'une panne réseau/quota et permettre un retraitement précis. L'UI doit pouvoir fermer cette boucle sans importer/réenregistrer l'audio retenu.

## Current limitation

API 1.8.0 permet de lire, retenir et libérer les WAV de session, mais ne contracte pas d'action de retraitement depuis cet audio.

## Requested capability

Déclencher explicitement un job de reprocessing à partir d'un ou plusieurs `session_audio` déjà stockés, avec :

- plage temporelle optionnelle ;
- choix du traitement (`stt`, diarisation, pipeline complet) si le backend le permet ;
- stratégie de remplacement/révision des segments existants ;
- job id, progression et résultat ;
- idempotence / prévention des doublons ;
- provenance reliant les nouveaux segments au média retenu et au job.

## Proposed contract direction

```http
POST /api/v1/sessions/{session_id}/audio/reprocess
```

avec un body explicite et un job asynchrone observable via le mécanisme de jobs existant ou une ressource dédiée.

## Safety / acceptance

- aucune capture micro ni réingestion via playback ;
- le média source est le fichier retenu côté backend ;
- les périodes de preview speaker remplacées par du silence restent telles quelles ;
- aucun doublon de transcript ne doit être créé silencieusement ;
- l'utilisateur doit voir clairement ce qui sera remplacé, ajouté ou révisé avant une opération destructive.


## Resolution 1.18.0

Implémenté dans Ambient Transcriber 1.18.0 / API 1.11.0. Voir les release notes du contrat 1.11.0 pour les routes finales.
