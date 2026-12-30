from __future__ import annotations

import json
import wave
from pathlib import Path


def model_signature(model_dir: Path) -> str:
    model_dir = model_dir.resolve()
    total = 0
    newest = 0
    files = 0
    for p in model_dir.rglob("*"):
        if p.is_file():
            st = p.stat(); total += st.st_size; newest = max(newest, st.st_mtime_ns); files += 1
    return f"{model_dir}#{files}:{total}:{newest}"


class VoskStudent:
    def __init__(self, model_dir: Path):
        try:
            import vosk
        except ImportError as e:
            raise RuntimeError("Backend Vosk demandé mais paquet 'vosk' absent. Installez: pip install vosk") from e
        self.vosk = vosk
        self.model_dir = model_dir.resolve()
        self.signature = model_signature(self.model_dir)
        self.model = vosk.Model(str(self.model_dir))

    def transcribe(self, wav16k_mono: Path) -> str:
        with wave.open(str(wav16k_mono), "rb") as wf:
            if wf.getnchannels() != 1 or wf.getsampwidth() != 2 or wf.getframerate() != 16000:
                raise RuntimeError("Le clip Vosk doit être PCM16 mono 16 kHz")
            rec = self.vosk.KaldiRecognizer(self.model, wf.getframerate())
            while True:
                data = wf.readframes(4000)
                if not data:
                    break
                rec.AcceptWaveform(data)
            raw = json.loads(rec.FinalResult())
            return str(raw.get("text", "")).strip()
