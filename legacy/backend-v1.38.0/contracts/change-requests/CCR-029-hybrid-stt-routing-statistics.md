# CCR-029 — Hybrid STT routing statistics

Status: **resolved**  
API target: **v1.16.0**  
Backend target: **v1.24.0**  
SQLite: **v18 (unchanged)**

## Problem

CCR-026 permet de délester les nouveaux chunks STT vers un provider lorsque Whisper local ne suit plus le backlog. L'état instantané indique la route courante, mais l'utilisateur et l'UI ne disposent pas d'un agrégat persistant répondant à une question simple : **quelle part de la transcription a réellement été déportée ?**

## Decision

Ajouter une observabilité persistante read-only du routage effectif, calculée à partir des événements `asr_chunk_transcribed`.

### API

```http
GET /api/v1/stt/routing/stats
GET /api/v1/stt/routing/stats?session_id={id}&limit=20
```

Le résultat expose :

- `percentages.overflow_audio` : part des secondes audio fraîches traitées par le provider — **métrique principale de charge** ;
- `percentages.overflow_words` : part des mots post-garde transcrits par le provider ;
- `percentages.overflow_chars` : équivalent en caractères ;
- `percentages.overflow_chunks` : part des chunks ;
- agrégats `local`, `overflow`, `other` : chunks, audio, texte, latence, RTF ;
- `overflow_reasons` et `route_reasons` ;
- transitions observées `local -> overflow-provider` et retour ;
- `recent[]` : dernières décisions effectives avec moteur et métriques.

### CLI

```bash
ambient-transcriber stt-routing-stats
ambient-transcriber stt-routing-stats --session 42 --limit 50
```

## Text metric provenance / backward compatibility

Depuis le backend 1.24, chaque événement `asr_chunk_transcribed` persiste `output_word_count` et `output_char_count` **après le garde anti-hallucination**. Aucun texte complet supplémentaire n'est dupliqué dans `session_events`.

Les événements CCR-026 produits par les versions 1.22/1.23 contiennent déjà route et durées audio, donc les pourcentages `overflow_audio` et `overflow_chunks` restent rétrocompatibles. Ils ne contiennent pas toujours les compteurs texte : `text_metrics.coverage_percent` indique explicitement la couverture. L'UI ne doit pas présenter `overflow_words` comme exhaustif tant que `text_metrics.complete=false`.

## Non-goals

- Gemma/LLM de raffinement n'est pas compté comme overflow STT : il ne retranscrit pas l'audio.
- Aucun coût monétaire n'est estimé dans ce CCR.
- Aucun changement des seuils ou décisions du routeur CCR-026.
- Aucun changement de schéma SQLite.

## UI guidance

Affichage recommandé :

```text
STT hybride — session
Local        75.3 % audio
API overflow 24.7 % audio
Texte API    25.2 % (couverture 100 %)
3 bascules vers API · 3 retours local
```

La jauge principale doit utiliser `overflow_audio`; `overflow_words` est une métrique complémentaire.
