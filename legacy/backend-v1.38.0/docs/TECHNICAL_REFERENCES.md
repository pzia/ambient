# Références techniques

- PipeWire / WirePlumber : graphe audio, sources, sinks et monitors.
- PulseAudio compatibility layer : accès FFmpeg aux sources PipeWire par noms `pactl`.
- FFmpeg / ffprobe : capture, inspection et normalisation médias.
- SQLite WAL / FTS5 : stockage, file et recherche plein texte.
- API compatible OpenAI : `/v1/models`, `/v1/audio/transcriptions`, `/v1/chat/completions` selon capacités du provider choisi.

- faster-whisper / CTranslate2 : backend `local_whisper`, chargement in-process, timestamps segment/mot.
- OpenMOSS MOSS-Transcribe-Diarize : backend `local_moss`, transcription+diarisation via `/v1/audio/transcriptions` et `verbose_json`.
- SGLang Omni : runtime hors-processus recommandé pour servir MOSS, probe `/health`.
