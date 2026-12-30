# Whisper hallucination guard — Ambient 1.23

Le garde anti-hallucination est activé par défaut pour les moteurs Whisper. Il cible uniquement des sorties non lexicales ou des crédits de sous-titrage connus confirmés par un signal faible.

Configuration recommandée :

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

Le filtre intervient après transcription et avant sherpa-onnx. Un chunk entièrement filtré ne déclenche donc pas de diarisation externe.

Observabilité :

```bash
ambient-transcriber stt-hallucination-status
ambient-transcriber stt-hallucination-status --session 42 --limit 50
```

API :

```text
GET /api/v1/stt/hallucination-guard
GET /api/v1/stt/hallucination-guard?session_id=42&limit=20
```

Les événements supprimés restent auditables sous `stt_segment_discarded`; ils ne deviennent pas des segments de transcript.
