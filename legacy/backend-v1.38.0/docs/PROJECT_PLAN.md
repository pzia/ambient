# Plan projet après 1.4.0

## Release 1.4.0 — coût et identité speaker

- raffinement idempotent et quota-aware ;
- cache des capacités structured-output ;
- voiceprints CPU locaux et profils globaux ;
- matching inter-session conservateur.

## Prochaines étapes

1. calibrer les seuils voiceprint sur plusieurs personnes et devices ;
2. backend neuronal optionnel ECAPA/WeSpeaker CPU ;
3. workflow de confirmation/rejet des propositions de match ;
4. consolidation 30–60 s ;
5. mesure réelle du switch audio <500 ms ;
6. STT local de secours CPU. — **DONE 1.16 (`local_whisper`)**
7. STT local diarized — **DONE 1.16 (`local_moss`)**

8. Diarisation locale indépendante du STT via sherpa-onnx + runtime MOSS C++/GGUF. — **DONE 1.17**
