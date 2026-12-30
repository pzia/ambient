from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv


@dataclass(slots=True)
class Settings:
    workspace: Path
    audio_root: Path
    corpus_root: Path
    teacher_provider: str
    teacher_api_key: str | None
    teacher_base_url: str
    teacher_model: str
    teacher_rpm: int
    teacher_rpd: int
    teacher_daily_audio_minutes: float
    teacher_workers: int
    teacher_timeout_s: float
    language: str
    local_model: str
    local_compute_type: str
    review_host: str
    review_port: int
    adjudicator_enabled: bool
    adjudicator_provider: str
    adjudicator_api_key: str | None
    adjudicator_base_url: str
    adjudicator_model: str
    adjudicator_rpm: int
    adjudicator_rpd: int
    adjudicator_timeout_s: float
    adjudicator_disagreement_threshold: float
    adjudicator_context_neighbors: int
    adjudicator_glossary_file: Path | None
    vosk_model: Path | None
    min_segment_s: float
    target_segment_s: float
    max_segment_s: float
    update_url: str | None
    train_min_new_gold: int
    train_models_root: Path
    train_base_model: Path | None
    train_include_silver: bool

    @property
    def db_path(self) -> Path:
        return self.workspace / "state.sqlite3"

    @property
    def clip_cache(self) -> Path:
        return self.workspace / "cache" / "clips"

    @property
    def corpus_dir(self) -> Path:
        return self.corpus_root

    @property
    def corpus_clips(self) -> Path:
        return self.corpus_dir / "clips"

    @property
    def corpus_tmp(self) -> Path:
        return self.corpus_dir / ".tmp"

    @property
    def export_dir(self) -> Path:
        return self.workspace / "exports"


def _teacher_defaults(provider: str, ws: Path) -> tuple[str | None, str, str, int, int]:
    provider = provider.lower().strip()
    if provider == "voxtral":
        # Mistral publishes account-specific limits; keep local caps opt-in by default.
        key = os.getenv("VOXTRAL_API_KEY") or os.getenv("MISTRAL_API_KEY")
        base = os.getenv("VOXTRAL_BASE_URL", "https://api.mistral.ai/v1").rstrip("/")
        model = os.getenv("VOXTRAL_MODEL", "voxtral-mini-latest")
        rpm = int(os.getenv("STTLOOP_TEACHER_RPM", "0"))
        rpd = int(os.getenv("STTLOOP_TEACHER_RPD", "0"))
        return key, base, model, rpm, rpd
    if provider == "albert":
        key = os.getenv("ALBERT_API_KEY")
        base = os.getenv("ALBERT_BASE_URL", "https://albert.api.etalab.gouv.fr/v1").rstrip("/")
        model = os.getenv("ALBERT_MODEL", "openai/whisper-large-v3")
        # Conservative defaults below the documented experimentation quota (50 RPM / 1000 RPD).
        rpm = int(os.getenv("STTLOOP_TEACHER_RPM", "40"))
        rpd = int(os.getenv("STTLOOP_TEACHER_RPD", "900"))
        return key, base, model, rpm, rpd
    if provider in {"openai-compatible", "generic"}:
        key = os.getenv("TEACHER_API_KEY")
        base = os.getenv("TEACHER_BASE_URL", "").rstrip("/")
        model = os.getenv("TEACHER_MODEL", "")
        rpm = int(os.getenv("STTLOOP_TEACHER_RPM", "0"))
        rpd = int(os.getenv("STTLOOP_TEACHER_RPD", "0"))
        return key, base, model, rpm, rpd
    raise RuntimeError(f"STTLOOP_TEACHER_PROVIDER inconnu: {provider}")




def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "oui"}


def _adjudicator_defaults(provider: str) -> tuple[str | None, str, str, int, int]:
    provider = provider.lower().strip()
    if provider == "albert":
        key = os.getenv("ALBERT_CHAT_API_KEY") or os.getenv("ALBERT_API_KEY")
        base = os.getenv("ALBERT_CHAT_BASE_URL") or os.getenv("ALBERT_BASE_URL", "https://albert.api.etalab.gouv.fr/v1")
        model = os.getenv("ALBERT_CHAT_MODEL", "openai/gpt-oss-120b")
        return key, base.rstrip("/"), model, int(os.getenv("STTLOOP_ADJUDICATOR_RPM", "10")), int(os.getenv("STTLOOP_ADJUDICATOR_RPD", "100"))
    if provider in {"mistral", "voxtral"}:
        key = os.getenv("MISTRAL_API_KEY")
        base = os.getenv("MISTRAL_CHAT_BASE_URL", "https://api.mistral.ai/v1")
        model = os.getenv("MISTRAL_CHAT_MODEL", "mistral-small-latest")
        return key, base.rstrip("/"), model, int(os.getenv("STTLOOP_ADJUDICATOR_RPM", "0")), int(os.getenv("STTLOOP_ADJUDICATOR_RPD", "0"))
    if provider in {"openai-compatible", "generic"}:
        key = os.getenv("ADJUDICATOR_API_KEY")
        base = os.getenv("ADJUDICATOR_BASE_URL", "")
        model = os.getenv("ADJUDICATOR_MODEL", "")
        return key, base.rstrip("/"), model, int(os.getenv("STTLOOP_ADJUDICATOR_RPM", "0")), int(os.getenv("STTLOOP_ADJUDICATOR_RPD", "0"))
    raise RuntimeError(f"STTLOOP_ADJUDICATOR_PROVIDER inconnu: {provider}")

def load_settings(workspace: str | Path | None = None, audio_root: str | Path | None = None) -> Settings:
    load_dotenv()
    ws = Path(workspace or os.getenv("STTLOOP_WORKSPACE", "./sttloop-work")).expanduser().resolve()
    root = Path(audio_root or os.getenv("STTLOOP_AUDIO_ROOT", "./audio")).expanduser().resolve()
    provider = os.getenv("STTLOOP_TEACHER_PROVIDER", "albert").lower().strip()
    api_key, base_url, model, rpm, rpd = _teacher_defaults(provider, ws)
    adj_provider = os.getenv("STTLOOP_ADJUDICATOR_PROVIDER", "albert").lower().strip()
    adj_key, adj_base, adj_model, adj_rpm, adj_rpd = _adjudicator_defaults(adj_provider)
    glossary_raw = os.getenv("STTLOOP_ADJUDICATOR_GLOSSARY")
    vosk_raw = os.getenv("STTLOOP_VOSK_MODEL")
    vosk_model = Path(vosk_raw).expanduser().resolve() if vosk_raw else None
    train_root_raw = os.getenv("STTLOOP_TRAIN_MODELS_ROOT")
    train_models_root = (
        Path(train_root_raw).expanduser().resolve()
        if train_root_raw
        else ((vosk_model.parent if vosk_model else ws / "models").resolve())
    )
    train_base_raw = os.getenv("STTLOOP_TRAIN_BASE_MODEL")
    train_base_model = Path(train_base_raw).expanduser().resolve() if train_base_raw else vosk_model
    return Settings(
        workspace=ws,
        audio_root=root,
        corpus_root=Path(os.getenv("STTLOOP_CORPUS_ROOT", str(ws / "corpus"))).expanduser().resolve(),
        teacher_provider=provider,
        teacher_api_key=api_key,
        teacher_base_url=base_url,
        teacher_model=model,
        teacher_rpm=rpm,
        teacher_rpd=rpd,
        teacher_daily_audio_minutes=float(os.getenv("STTLOOP_TEACHER_AUDIO_MINUTES_PER_DAY", "0")),
        teacher_workers=max(1, int(os.getenv("STTLOOP_TEACHER_WORKERS", "2"))),
        teacher_timeout_s=float(os.getenv("STTLOOP_TEACHER_TIMEOUT", "180")),
        language=os.getenv("STTLOOP_LANGUAGE", "fr"),
        local_model=os.getenv("STTLOOP_LOCAL_MODEL", "small"),
        local_compute_type=os.getenv("STTLOOP_LOCAL_COMPUTE", "int8"),
        review_host=os.getenv("STTLOOP_REVIEW_HOST", "127.0.0.1"),
        review_port=int(os.getenv("STTLOOP_REVIEW_PORT", "8770")),
        adjudicator_enabled=_bool_env("STTLOOP_ADJUDICATOR_ENABLED", False),
        adjudicator_provider=adj_provider,
        adjudicator_api_key=adj_key,
        adjudicator_base_url=adj_base,
        adjudicator_model=adj_model,
        adjudicator_rpm=adj_rpm,
        adjudicator_rpd=adj_rpd,
        adjudicator_timeout_s=float(os.getenv("STTLOOP_ADJUDICATOR_TIMEOUT", "180")),
        adjudicator_disagreement_threshold=float(os.getenv("STTLOOP_ADJUDICATOR_THRESHOLD", "0.18")),
        adjudicator_context_neighbors=max(0, int(os.getenv("STTLOOP_ADJUDICATOR_CONTEXT_NEIGHBORS", "2"))),
        adjudicator_glossary_file=Path(glossary_raw).expanduser().resolve() if glossary_raw else None,
        vosk_model=vosk_model,
        min_segment_s=float(os.getenv("STTLOOP_MIN_SEGMENT", "2.5")),
        target_segment_s=float(os.getenv("STTLOOP_TARGET_SEGMENT", "9.0")),
        max_segment_s=float(os.getenv("STTLOOP_MAX_SEGMENT", "18.0")),
        update_url=os.getenv("STTLOOP_UPDATE_URL") or None,
        train_min_new_gold=max(1, int(os.getenv("STTLOOP_TRAIN_MIN_NEW_GOLD", "20"))),
        train_models_root=train_models_root,
        train_base_model=train_base_model,
        train_include_silver=_bool_env("STTLOOP_TRAIN_INCLUDE_SILVER", True),
    )
