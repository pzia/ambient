# ADR-017 — Isoler STT et diarisation derrière des runtimes locaux simples

Status: accepted — 2026-08-29

## Decision

1. `sherpa_onnx` est le backend externe de diarisation local officiel de la 1.17.
2. `local_moss` conserve son identifiant public mais privilégie `moss-transcribe.cpp` + GGUF ; le serveur loopback 1.16 reste compatible.
3. La diarisation externe est orthogonale au STT. Elle ne s'exécute que si le STT n'a pas déjà fourni de speaker.
4. Quand des timestamps mot existent, la fusion speaker peut scinder les segments aux frontières de mots ; sinon elle utilise le recouvrement dominant du segment.
5. Aucun package ML lourd n'entre dans les dépendances obligatoires du daemon.

## Consequences

- Whisper local peut désormais produire un transcript speaker-aware sans pyannote.audio/PyTorch.
- MOSS peut fonctionner avec un exécutable et un seul GGUF au runtime.
- Les labels de speaker restent locaux au chunk et sont réconciliés par le pipeline Ambient existant.
- Deux nouveaux endpoints read-only sont ajoutés au contrat API 1.10.0.
