from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .scoring import local_interest, text_key


@dataclass(slots=True)
class Candidate:
    start: float
    end: float
    text: str
    avg_logprob: float | None
    no_speech: float | None
    score: float


def _chunks_from_words(words: list, min_s: float, target_s: float, max_s: float) -> Iterable[tuple[float, float, str, list]]:
    cur = []
    chunk_start = None
    for w in words:
        ws, we = float(w.start), float(w.end)
        if chunk_start is None:
            chunk_start = ws
        cur.append(w)
        dur = we - chunk_start
        boundary = str(w.word).strip().endswith((".", "?", "!", ";", ":"))
        if dur >= max_s or (dur >= target_s and boundary):
            txt = "".join(str(x.word) for x in cur).strip()
            if dur >= min_s and txt:
                yield chunk_start, we, txt, list(cur)
            cur, chunk_start = [], None
    if cur and chunk_start is not None:
        end = float(cur[-1].end)
        txt = "".join(str(x.word) for x in cur).strip()
        if end - chunk_start >= min_s and txt:
            yield chunk_start, end, txt, list(cur)


class LocalTranscriber:
    """Charge faster-whisper une seule fois pour tout un cycle."""
    def __init__(self, model_name: str, compute_type: str, language: str, min_s: float, target_s: float, max_s: float):
        from faster_whisper import WhisperModel
        self.model = WhisperModel(model_name, device="cpu", compute_type=compute_type)
        self.language = language
        self.min_s = min_s
        self.target_s = target_s
        self.max_s = max_s

    def candidates(self, path: Path) -> list[Candidate]:
        segments, _info = self.model.transcribe(
            str(path), language=self.language, vad_filter=True, word_timestamps=True,
            beam_size=3, condition_on_previous_text=False,
            vad_parameters={"min_silence_duration_ms": 350},
        )
        out: list[Candidate] = []
        for seg in segments:
            words = list(seg.words or [])
            if words:
                pieces = list(_chunks_from_words(words, self.min_s, self.target_s, self.max_s))
                for start, end, txt, _ in pieces:
                    score = local_interest(seg.avg_logprob, seg.no_speech_prob, end-start, txt)
                    out.append(Candidate(start, end, txt, seg.avg_logprob, seg.no_speech_prob, score))
            else:
                start, end, txt = float(seg.start), float(seg.end), str(seg.text).strip()
                dur = end - start
                if self.min_s <= dur <= self.max_s and txt:
                    score = local_interest(seg.avg_logprob, seg.no_speech_prob, dur, txt)
                    out.append(Candidate(start, end, txt, seg.avg_logprob, seg.no_speech_prob, score))
        seen = set()
        deduped = []
        for c in out:
            key = text_key(c.text)
            if not key or key in seen:
                continue
            seen.add(key)
            deduped.append(c)
        return deduped
