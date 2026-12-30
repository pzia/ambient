# CCR-028 — Garde anti-hallucination Whisper sur faible parole

Status: resolved  
Created: 2026-09-03  
API target: v1.15.0  
Backend target: v1.23.0  
Priority: P1  
Breaking requested: no

## Need

Whisper peut produire sur silence, bruit ou parole très faible des crédits de sous-titrage récurrents tels que `Sous-titrage ST' 501`, `Sous-titrage Société Radio-Canada` ou des sorties non lexicales comme `...`. Ces segments polluent le transcript, créent de faux interlocuteurs et déclenchent inutilement la diarisation/voiceprint.

Le backend doit pouvoir écarter ces sorties sans filtrer naïvement tout texte contenant le mot « sous-titrage » et sans modifier le WAV source.

## Capability

Le garde s'exécute **après le STT Whisper et avant diarisation/persistance**. Il ne s'applique qu'à un moteur dont la provenance indique Whisper.

Deux classes sont prises en charge :

1. sortie sans contenu lexical (`...`, ponctuation seule) : suppression directe ;
2. motif de crédit Whisper connu : suppression seulement si au moins un signal faible est présent par défaut.

Signaux faibles pris en compte lorsqu'ils existent :

- probabilité moyenne des mots faible ;
- `no_speech_prob` élevé ;
- `avg_logprob` faible ;
- faible ratio de frames VAD speech / total ;
- RMS du WAV sous le seuil de silence, lu uniquement pour un motif connu si aucun autre signal n'a déjà tranché.

Les motifs sont volontairement étroits. Le mot générique `sous-titrage` n'est jamais une règle de suppression.

## Configuration

```toml
[speech.hallucination_guard]
enabled = true
require_weak_signal = true
drop_non_lexical = true
max_avg_word_probability = 0.45
min_no_speech_probability = 0.60
max_avg_logprob = -1.0
max_speech_ratio = 0.35
```

`require_weak_signal=true` est le mode recommandé et le défaut.

## Observability

Chaque segment supprimé produit un événement persistant `stt_segment_discarded` dans la session avec au minimum :

```json
{
  "job_id": 501,
  "stt_engine": "local_whisper:faster-whisper:/models/small",
  "discarded_reason": "known_whisper_hallucination",
  "pattern_id": "subtitle_credit_st501",
  "text": "Sous-titrage ST' 501",
  "start": 0.0,
  "end": 2.1,
  "signals": {
    "no_speech_prob": 0.92,
    "speech_ratio": 0.18,
    "weak_reasons": ["high_no_speech_probability", "low_vad_speech_ratio"]
  }
}
```

`discarded_reason` vaut actuellement :

- `known_whisper_hallucination` ;
- `non_lexical_output`.

Le daemon expose aussi les compteurs runtime `stt_segments_suppressed` et `stt_chunks_suppressed`.

## API

Nouvelle lecture :

```http
GET /api/v1/stt/hallucination-guard?session_id=42&limit=20
```

`session_id` est optionnel. La réponse expose la configuration effective, les seuils, les compteurs persistants, les regroupements par raison/motif et les événements récents.

Aucune mutation HTTP n'est ajoutée : la politique reste une configuration locale.

## Consistency rules

- un segment supprimé n'est jamais inséré dans `segments` ;
- si tous les segments d'un chunk sont supprimés, la diarisation externe et les voiceprints ne sont pas lancés pour ce chunk ;
- le job STT est néanmoins terminé normalement et reste observable via `asr_chunk_transcribed` avec `suppressed_segment_count` ;
- le WAV source n'est jamais modifié par le garde ;
- la suppression ne doit pas s'appliquer à MOSS ou à un moteur non-Whisper ;
- un motif connu sans signal faible est conservé en mode conservateur.

## Acceptance criteria

1. `Sous-titrage ST' 501` + `no_speech_prob` élevé est supprimé.
2. `Sous-titrage Société Radio-Canada` + signal faible est supprimé.
3. `...` est supprimé comme sortie non lexicale.
4. « Nous allons parler du sous-titrage aujourd'hui » n'est jamais supprimé par correspondance générique.
5. Un motif connu prononcé avec signaux STT/audio forts est conservé avec `require_weak_signal=true`.
6. Un backend non-Whisper n'est pas filtré.
7. L'UI peut afficher le nombre de segments filtrés et les derniers événements via l'API read-only.
8. Aucun changement SQLite n'est requis : les événements utilisent `session_events` existant ; SQLite reste v18.
