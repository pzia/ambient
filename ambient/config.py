from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

STTProfile = Literal["tiny", "nano", "2b", "small", "turbo", "parakeet"]
PROFILES: tuple[STTProfile, ...] = ("tiny", "nano", "2b", "small", "turbo", "parakeet")

# #104 : politique de priorité de réconciliation explicite, indépendante de
# l'ordre d'arrivée. Un profil ne remplace une transcription existante que s'il
# est strictement plus prioritaire. Turbo est la référence qualité (#90).
PROFILE_PRIORITY: dict[str, int] = {
    "tiny": 1,  # live rapide, hypothèse de base
    "parakeet": 2,
    "small": 3,
    "nano": 4,
    "2b": 5,
    "turbo": 6,  # référence qualité Whisper large-v3-turbo
}

# #104 : capacités déclarées de chaque profil. Les capacités absentes ne sont
# jamais présentées comme des timestamps ou scores exacts.
PROFILE_CAPABILITIES: dict[str, dict] = {
    "tiny": {"text": True, "words": True, "timestamps": True, "streaming": True},
    "nano": {"text": True, "words": True, "timestamps": True, "streaming": False},
    "2b": {"text": True, "words": True, "timestamps": True, "streaming": False},
    "small": {"text": True, "words": False, "timestamps": False, "streaming": False},
    "turbo": {"text": True, "words": False, "timestamps": False, "streaming": False},
    "parakeet": {"text": True, "words": False, "timestamps": False, "streaming": False},
}
SAMPLE_RATE = 16000


@dataclass
class AudioConfig:
    sample_rate: int = SAMPLE_RATE
    frame_ms: int = 20
    vad_min_rms: float = 180
    vad_min_speech_ms: int = 180
    vad_end_silence_ms: int = 2000
    vad_pre_roll_ms: int = 280
    vad_max_segment_seconds: float = 30
    vad_noise_multiplier: float = 3
    stt_chunk_overlap_ms: int = 0
    speaker_context_overlap_ms: int = 0
    speaker_context_max_gap_ms: int = 0


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record: bool = False
    live: bool = True
    sources: list[str] = []
    profiles: list[STTProfile] = ["tiny"]
    nano_mode: Literal["verbatim", "clean"] = "verbatim"
    days: int = Field(default=7, ge=1, le=3650)
    idle_seconds: int = Field(default=15, ge=0, le=3600)
    threads: int = Field(default=2, ge=1, le=6)
    crisp_server: bool = False  # worker persistant CrispASR (#77), loopback seulement
    provider: str = ""
    summary_model: str = ""
    stt_model: str = ""
    allow_summary: bool = False
    allow_stt: bool = False

    @model_validator(mode="after")
    def validate_provider(self):
        if self.provider:
            url = HttpUrl(self.provider)
            if (
                url.username
                or url.password
                or url.query
                or url.fragment
                or (
                    url.scheme != "https" and url.host not in ("127.0.0.1", "localhost")
                )
            ):
                raise ValueError("URL invalide")
            self.provider = str(url).rstrip("/").removesuffix("/v1") + "/v1"
        if self.allow_summary and not (self.provider and self.summary_model):
            raise ValueError("Résumé non configuré")
        if self.allow_stt and not (self.provider and self.stt_model):
            raise ValueError("STT non configuré")
        return self

    volume: str = Field(default="", pattern=r"^[a-zA-Z0-9-]*$")
