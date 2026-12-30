# CCR-026 — Routage STT hybride local vers provider en cas de backlog

Status: resolved  
Created: 2026-09-03  
Resolved in: Ambient 1.22.0 / API 1.14.0  
Priority: P0  
Breaking: no

## Need

Garder le STT local comme chemin nominal tout en utilisant le provider distant lorsque le poste n'arrive plus à tenir le temps réel, sans migrer ni interrompre un job déjà commencé.

## Delivered

Nouveau `[speech.routing]` :

- `mode = fixed | hybrid` ;
- `overflow_provider` / `overflow_model` ;
- `offload_after_audio_seconds` ;
- `offload_after_oldest_seconds` ;
- `recover_below_audio_seconds` (hystérésis) ;
- `max_overflow_concurrency`.

En mode `hybrid`, chaque **nouveau** job live est routé au moment de son démarrage :

- local tant que la file reste sous les seuils ;
- provider lorsque la pression audio (pending + jobs déjà claim/running) ou l'âge du plus ancien job pending dépasse le seuil ;
- retour au local seulement après descente sous le seuil de récupération.

Un provider bloqué/quota indisponible n'est pas utilisé. Les segments conservent `stt_engine` du moteur qui les a réellement produits. Les événements `asr_chunk_transcribed` exposent `stt_route`, `stt_route_reason` et `stt_engine`.

`GET /api/v1/stt/routing` expose état, seuils et backlog.

## Acceptance

1. Aucun job déjà lancé ne change de moteur.
2. Le provider prend les nouveaux jobs lorsqu'un seuil est franchi.
3. Le retour au local utilise une hystérésis pour éviter le flapping.
4. Un bloc/quota provider force le fallback local.
5. La provenance par segment reste explicite.
