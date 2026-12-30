from __future__ import annotations

import array
import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import AudioConfig


@dataclass(slots=True)
class SpeechSegment:
    pcm: bytes
    started_at: datetime
    ended_at: datetime
    speech_frames: int
    total_frames: int
    threshold_rms: float
    forced_max_duration: bool = False
    leading_overlap_ms: int = 0
    trailing_overlap_ms: int = 0
    fresh_speech_frames: int = 0


def frame_rms(frame: bytes) -> float:
    if not frame:
        return 0.0
    samples = array.array("h")
    samples.frombytes(frame)
    if not samples:
        return 0.0
    squares = sum(v * v for v in samples)
    return math.sqrt(squares / len(samples))


class EnergyVADSegmenter:
    """VAD léger avec overlap de continuité et ancre de speaker.

    - Une coupure forcée conserve un overlap immédiat pour éviter les mots coupés.
    - Une coupure naturelle peut conserver une courte ancre acoustique du speaker
      précédent. Si la parole reprend rapidement, cette ancre est recopiée au début
      du chunk suivant, avec le silence réellement écoulé entre les deux. Le STT
      diarized peut ainsi raccorder les labels entre deux appels distincts.

    Les trames d'overlap ne comptent jamais comme nouvelle parole : un chunk
    constitué uniquement de contexte n'est pas envoyé.
    """

    def __init__(self, cfg: AudioConfig) -> None:
        self.cfg = cfg
        self.frame_ms = cfg.frame_ms
        self.pre_roll_frames = max(0, cfg.vad_pre_roll_ms // self.frame_ms)
        self.overlap_frames = max(0, cfg.stt_chunk_overlap_ms // self.frame_ms)
        self.speaker_context_frames = max(
            0, cfg.speaker_context_overlap_ms // self.frame_ms
        )
        self.speaker_context_max_gap_frames = max(
            0, cfg.speaker_context_max_gap_ms // self.frame_ms
        )
        self.end_silence_frames = max(1, cfg.vad_end_silence_ms // self.frame_ms)
        self.min_speech_frames = max(1, cfg.vad_min_speech_ms // self.frame_ms)
        self.max_frames = max(
            1, round(cfg.vad_max_segment_seconds * 1000 / self.frame_ms)
        )
        # tuple = (PCM, timestamp, is_speech)
        self.pre_roll: deque[tuple[bytes, datetime, bool]] = deque(
            maxlen=max(1, self.pre_roll_frames)
        )
        self.active: list[tuple[bytes, datetime, bool]] = []
        self.noise_floor = max(
            20.0, cfg.vad_min_rms / max(cfg.vad_noise_multiplier, 1.1) * 0.5
        )
        self.speech_frames = 0
        self.fresh_speech_frames = 0
        self.trailing_silence = 0
        self.leading_overlap_frames = 0
        self.context_tail: list[tuple[bytes, datetime, bool]] = []
        self.context_bridge: list[tuple[bytes, datetime, bool]] = []
        self.last_threshold = cfg.vad_min_rms

    def _is_speech(self, rms: float) -> bool:
        threshold = max(
            self.cfg.vad_min_rms, self.noise_floor * self.cfg.vad_noise_multiplier
        )
        self.last_threshold = threshold
        speech = rms >= threshold
        if not speech and not self.active:
            self.noise_floor = 0.97 * self.noise_floor + 0.03 * rms
        return speech

    def feed(self, frame: bytes, timestamp: datetime) -> list[SpeechSegment]:
        rms = frame_rms(frame)
        speech = self._is_speech(rms)
        item = (frame, timestamp, speech)
        completed: list[SpeechSegment] = []

        if not self.active:
            self.pre_roll.append(item)
            if self.context_tail:
                self.context_bridge.append(item)
                if (
                    self.speaker_context_max_gap_frames <= 0
                    or len(self.context_bridge) > self.speaker_context_max_gap_frames
                ):
                    self.context_tail = []
                    self.context_bridge = []
            if speech:
                if self.context_tail:
                    self.active = list(self.context_tail) + list(self.context_bridge)
                    self.leading_overlap_frames = len(self.context_tail)
                else:
                    self.active = list(self.pre_roll)
                    self.leading_overlap_frames = 0
                self.pre_roll.clear()
                self.context_tail = []
                self.context_bridge = []
                self.speech_frames = sum(1 for _, _, flag in self.active if flag)
                # Le contexte peut contenir de la parole ancienne. Seule la parole
                # qui déclenche ce nouveau chunk compte comme fraîche.
                self.fresh_speech_frames = 1
                self.trailing_silence = 0
            return completed

        self.active.append(item)
        if speech:
            self.speech_frames += 1
            self.fresh_speech_frames += 1
            self.trailing_silence = 0
        else:
            self.trailing_silence += 1

        if self.trailing_silence >= self.end_silence_frames:
            segment = self._finalize(forced=False)
            if segment:
                completed.append(segment)
        elif len(self.active) >= self.max_frames:
            segment = self._finalize(forced=True)
            if segment:
                completed.append(segment)
        return completed

    def reset(self) -> None:
        """Abandonne tout contexte VAD sans émettre de segment.

        Utilisé lors d'une exclusion de capture (preview UI) : aucune trame avant,
        pendant ou juste après la lecture ne doit être raccordée à une parole réelle.
        """
        self.pre_roll.clear()
        self.active = []
        self.speech_frames = 0
        self.fresh_speech_frames = 0
        self.trailing_silence = 0
        self.leading_overlap_frames = 0
        self.context_tail = []
        self.context_bridge = []

    def flush(self) -> SpeechSegment | None:
        return self._finalize(forced=False)

    def _finalize(self, *, forced: bool) -> SpeechSegment | None:
        if not self.active:
            return None
        frames = self.active
        speech_frames = self.speech_frames
        fresh_speech_frames = self.fresh_speech_frames

        # Un segment post-overlap sans nouvelle parole ne doit pas être envoyé.
        if fresh_speech_frames < self.min_speech_frames:
            tail = frames[-self.pre_roll_frames :] if self.pre_roll_frames else []
            self.active = []
            self.speech_frames = 0
            self.fresh_speech_frames = 0
            self.trailing_silence = 0
            self.leading_overlap_frames = 0
            self.context_tail = []
            self.context_bridge = []
            for item in tail:
                self.pre_roll.append(item)
            return None

        started_at = frames[0][1]
        ended_at = frames[-1][1] + timedelta(milliseconds=self.frame_ms)
        leading_count = self.leading_overlap_frames
        overlap_count = 0
        if forced and self.overlap_frames:
            # Toujours garder moins qu'un chunk complet pour garantir la progression.
            overlap_count = min(self.overlap_frames, max(0, len(frames) - 1))
        segment = SpeechSegment(
            pcm=b"".join(item[0] for item in frames),
            started_at=started_at,
            ended_at=ended_at,
            speech_frames=speech_frames,
            total_frames=len(frames),
            threshold_rms=round(self.last_threshold, 2),
            forced_max_duration=forced,
            leading_overlap_ms=leading_count * self.frame_ms,
            trailing_overlap_ms=overlap_count * self.frame_ms,
            fresh_speech_frames=fresh_speech_frames,
        )

        if forced and overlap_count:
            retained = frames[-overlap_count:]
            self.active = retained
            self.speech_frames = sum(1 for _, _, flag in retained if flag)
            self.fresh_speech_frames = 0
            trailing = 0
            for _, _, flag in reversed(retained):
                if flag:
                    break
                trailing += 1
            self.trailing_silence = trailing
            self.leading_overlap_frames = overlap_count
        else:
            # Pour une coupure VAD naturelle, conserver une courte queue contenant
            # idéalement la fin de la voix précédente + le silence terminal. Elle
            # sera réutilisée uniquement si la parole reprend avant max_gap.
            context_count = (
                min(self.speaker_context_frames, len(frames))
                if self.speaker_context_frames
                else 0
            )
            retained_context = frames[-context_count:] if context_count else []
            if retained_context and any(flag for _, _, flag in retained_context):
                self.context_tail = list(retained_context)
                self.context_bridge = []
            else:
                self.context_tail = []
                self.context_bridge = []
            self.active = []
            self.speech_frames = 0
            self.fresh_speech_frames = 0
            self.trailing_silence = 0
            self.leading_overlap_frames = 0
        return segment
