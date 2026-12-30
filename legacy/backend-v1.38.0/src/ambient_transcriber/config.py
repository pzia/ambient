from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, is_dataclass
from pathlib import Path
from typing import Any

from .util import default_data_dir, default_temp_dir, xdg_config_home, now_iso


@dataclass(slots=True)
class ProviderConfig:
    type: str = "openai_compatible"
    base_url: str = ""
    api_key_env: str = "TRANSCRIBER_API_KEY"
    timeout_seconds: int = 180
    failure_threshold: int = 2
    cooldown_seconds: float = 15.0
    max_cooldown_seconds: float = 300.0
    health_path: str = "/v1/models"
    # Network routing: system inherits HTTP(S)_PROXY, direct bypasses it, proxy requires proxy_url_env, auto falls back to direct on proxy network failure only.
    proxy_mode: str = "system"
    proxy_url_env: str = "AMBIENT_HTTPS_PROXY"
    allow_direct_fallback: bool = True
    route_cache_seconds: int = 300

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.api_key_env)


@dataclass(slots=True)
class LocalWhisperConfig:
    runtime: str = "faster-whisper"
    model: str = "large-v3-turbo"
    device: str = "auto"
    compute_type: str = "default"
    allow_download: bool = False
    download_root: str = ""
    cpu_threads: int = 0
    num_workers: int = 1
    beam_size: int = 5
    word_timestamps: bool = True


@dataclass(slots=True)
class LocalVoskConfig:
    model_path: str = ""
    word_timestamps: bool = True
    max_alternatives: int = 0
    sample_rate: int = 16000


@dataclass(slots=True)
class LocalMossConfig:
    # v1.17: le binaire ggml est le runtime local recommandé; le serveur 1.16 reste compatible.
    runtime: str = "auto"
    binary: str = "moss-transcribe"
    model_path: str = ""
    threads: int = 8
    device: str = "auto"
    # Compatibilité runtime serveur OpenAI-compatible de la 1.16.
    base_url: str = "http://127.0.0.1:8000"
    api_key_env: str = ""
    model: str = "OpenMOSS-Team/MOSS-Transcribe-Diarize"
    timeout_seconds: int = 300
    health_path: str = "/health"
    probe_cache_seconds: float = 3.0
    max_new_tokens: int = 8192
    # Les workers Ambient peuvent rester >1, mais une seule inférence MOSS C++
    # est lancée par défaut afin de protéger caches, RAM et réactivité API.
    max_concurrency: int = 1


@dataclass(slots=True)
class WhisperHallucinationGuardConfig:
    # Filtre conservateur: motifs connus + signal faible. Ne filtre jamais le mot
    # générique « sous-titrage » et n'agit que sur des moteurs Whisper.
    enabled: bool = True
    require_weak_signal: bool = True
    drop_non_lexical: bool = True
    max_avg_word_probability: float = 0.45
    min_no_speech_probability: float = 0.60
    max_avg_logprob: float = -1.0
    max_speech_ratio: float = 0.35


@dataclass(slots=True)
class STTComparisonConfig:
    # Protège l'UI d'un benchmark accidentel sur plusieurs heures d'audio retenu.
    max_audio_seconds: int = 180


@dataclass(slots=True)
class STTRoutingConfig:
    # fixed = backend actif uniquement. hybrid = backend local par défaut, provider en débordement.
    mode: str = "fixed"
    overflow_provider: str = "main"
    overflow_model: str = ""
    # Le routage passe au provider si l'un des seuils est franchi.
    offload_after_audio_seconds: float = 45.0
    offload_after_oldest_seconds: float = 30.0
    # Hystérésis: retour au local seulement sous ce niveau de backlog audio.
    recover_below_audio_seconds: float = 10.0
    # Ne jamais lancer plusieurs appels provider de débordement en parallèle par défaut.
    max_overflow_concurrency: int = 1


@dataclass(slots=True)
class SpeechConfig:
    # provider | local_whisper | local_moss | local_vosk
    backend: str = "provider"
    provider: str = "main"
    # Modèle distant conservé indépendamment du backend actif afin que les
    # comparaisons A/B puissent toujours inclure le provider configuré.
    provider_model: str = ""
    # Compatibilité historique: modèle du backend actif / override local.
    model: str = ""
    # Registre optionnel de modèles nommés. Exemple TOML:
    # [speech.models.albert] backend="provider" provider="main" model="openai/whisper-large-v3"
    # [speech.models.whisper-local] backend="local_whisper"
    models: dict[str, dict[str, Any]] = field(default_factory=dict)
    hallucination_guard: WhisperHallucinationGuardConfig = field(default_factory=WhisperHallucinationGuardConfig)
    comparison: STTComparisonConfig = field(default_factory=STTComparisonConfig)
    routing: STTRoutingConfig = field(default_factory=STTRoutingConfig)
    language: str = "fr"
    response_format: str = "diarized_json"
    local_whisper: LocalWhisperConfig = field(default_factory=LocalWhisperConfig)
    local_moss: LocalMossConfig = field(default_factory=LocalMossConfig)
    local_vosk: LocalVoskConfig = field(default_factory=LocalVoskConfig)


@dataclass(slots=True)
class AudioRetentionConfig:
    # none | rolling | flagged-only | all
    mode: str = "rolling"
    keep_sessions: int = 5
    max_age_days: int = 3
    max_disk_mb: int = 2048


@dataclass(slots=True)
class AudioConfig:
    sample_rate: int = 16000
    channels: int = 1
    frame_ms: int = 20
    temp_root: Path = field(default_factory=default_temp_dir)
    max_temp_age_minutes: int = 60
    max_temp_mb: int = 256
    silence_rms_threshold: float = 120.0
    vad_min_rms: float = 180.0
    vad_noise_multiplier: float = 2.4
    vad_min_speech_ms: int = 300
    vad_end_silence_ms: int = 700
    vad_pre_roll_ms: int = 300
    vad_max_segment_seconds: float = 30.0
    stt_chunk_overlap_ms: int = 2000
    # V1.7 : le VAD produit des régions de parole, puis un buffer distinct choisit
    # la granularité envoyée au STT. Cela évite les appels Whisper de 1-4 secondes.
    asr_buffer_enabled: bool = True
    asr_min_chunk_seconds: float = 8.0
    asr_target_chunk_seconds: float = 18.0
    asr_max_chunk_seconds: float = 30.0
    # Après une région VAD, on laisse une courte chance à la phrase suivante de
    # rejoindre le même appel. Les très petits buffers attendent davantage.
    asr_flush_idle_seconds: float = 1.5
    asr_short_flush_idle_seconds: float = 4.0
    # Contexte injecté uniquement entre deux chunks ASR successifs. Le silence réel
    # entre les deux est préservé afin de garder les timestamps cohérents.
    asr_context_overlap_ms: int = 2500
    asr_context_max_gap_ms: int = 5000
    # Ancre de voix recopiée au début du chunk suivant après une coupure VAD naturelle.
    # Permet de raccorder les labels diarized_json entre appels sans embeddings.
    speaker_context_overlap_ms: int = 2000
    speaker_context_max_gap_ms: int = 5000
    source_poll_seconds: float = 1.0
    switch_overlap_ms: int = 200
    # Watchdog: un ffmpeg vivant qui ne produit plus de PCM est considéré figé.
    capture_stall_seconds: float = 6.0
    capture_restart_cooldown_seconds: float = 0.5
    session_retention: AudioRetentionConfig = field(default_factory=AudioRetentionConfig)


@dataclass(slots=True)
class DaemonConfig:
    capture_microphone: bool = True
    capture_system_monitor: bool = True
    # Capture les defaults pour le mode ambiant, et ajoute les endpoints non-default
    # réellement ouverts par d'autres clients audio.
    capture_default_fallback: bool = True
    # En mode ambiant, ouvrir tous les microphones matériels présents, même suspendus/non-default.
    # 1.22: les micros secondaires ne sont plus capturés implicitement. L'UI peut
    # les activer individuellement via les préférences persistantes de source.
    capture_all_physical_microphones: bool = False
    capture_active_streams: bool = True
    capture_native_pipewire_streams: bool = True
    max_concurrent_capture_streams: int = 8
    stream_discovery_seconds: float = 1.0
    stream_close_grace_seconds: float = 2.0
    session_correlation_window_seconds: float = 30.0
    processing_workers: int = 2
    session_idle_close_seconds: int = 900
    job_max_attempts: int = 3
    status_interval_seconds: float = 2.0
    pause_on_start: bool = False
    deduplicate_cross_source: bool = True
    deduplicate_similarity: float = 0.88
    delete_audio_after_processing: bool = True


@dataclass(slots=True)
class RefinementConfig:
    provider: str = "main"
    model: str = "auto"
    temperature: float = 0.0
    max_completion_tokens: int = 4000
    batch_segments: int = 48
    batch_max_chars: int = 9000
    structured_output: bool = True
    retry_split_on_invalid_json: bool = True
    max_retry_calls: int = 2
    max_provider_calls_per_run: int = 24


@dataclass(slots=True)
class SherpaOnnxDiarizationConfig:
    binary: str = "sherpa-onnx-offline-speaker-diarization"
    segmentation_model: str = ""
    embedding_model: str = ""
    num_clusters: int = 0
    cluster_threshold: float = 0.90
    timeout_seconds: int = 300


@dataclass(slots=True)
class DiarizationConfig:
    # off | sherpa_onnx. Lorsqu'un backend externe est actif, il sert en priorité
    # à détecter les frontières de tours; un label speaker natif STT reste un prior
    # de provenance et n'est plus une autorité d'identité.
    backend: str = "off"
    # false = best-effort: une panne de diarisation ne bloque jamais la persistance STT.
    required: bool = False
    sherpa_onnx: SherpaOnnxDiarizationConfig = field(default_factory=SherpaOnnxDiarizationConfig)


@dataclass(slots=True)
class SpeakerConfig:
    enabled: bool = True
    diarization: DiarizationConfig = field(default_factory=DiarizationConfig)
    backend: str = "portable"  # portable | hybrid | neural
    neural_model: str = "wespeaker-resnet34"
    neural_allow_download: bool = False
    neural_auto_match_threshold: float = 0.68
    neural_proposed_match_threshold: float = 0.50
    neural_weight: float = 0.72
    min_quality: float = 0.16
    auto_match_threshold: float = 0.975
    proposed_match_threshold: float = 0.94
    # Samples courts persistants utilisés uniquement pour la préécoute d'identification.
    preview_samples_enabled: bool = True
    preview_sample_min_seconds: float = 2.0
    preview_sample_max_seconds: float = 15.0
    preview_samples_per_cluster: int = 3
    preview_pre_margin_ms: int = 300
    preview_post_margin_ms: int = 800
    preview_lease_seconds: int = 30
    preview_activation_timeout_seconds: float = 3.0
    # Matching cross-device / anti-drift.
    auto_match_margin: float = 0.02
    proposed_match_margin: float = 0.012
    max_matching_refs_per_device: int = 2
    # V1.25 : clustering intra-session piloté par les embeddings segmentaires.
    # Les labels speaker du STT/diarizer servent seulement de bootstrap/prior lorsque
    # le signal acoustique est absent ou ambigu.
    intra_session_recognition: bool = True
    intra_session_match_confidence: float = 0.80
    intra_session_split_confidence: float = 0.45
    intra_session_match_margin: float = 0.03
    # Assistance LLM explicite: ne déclenche jamais une attribution automatique.
    identity_llm_enabled: bool = True
    identity_provider: str = "main"
    identity_model: str = "auto"
    identity_max_completion_tokens: int = 2500
    identity_prompt: str = ""




@dataclass(slots=True)
class BatchSTTConfig:
    # STT batch indépendant du backend live. faster-whisper small/int8 est le
    # profil local par défaut; aucun débordement provider implicite.
    backend: str = "local_whisper"
    provider: str = "main"
    provider_model: str = ""
    model: str = ""
    language: str = "fr"
    response_format: str = "verbose_json"
    local_whisper: LocalWhisperConfig = field(default_factory=lambda: LocalWhisperConfig(
        model="small", compute_type="int8", beam_size=3, word_timestamps=True
    ))
    local_moss: LocalMossConfig = field(default_factory=LocalMossConfig)
    local_vosk: LocalVoskConfig = field(default_factory=LocalVoskConfig)


@dataclass(slots=True)
class BatchTranscriptConfig:
    # Les informations de locuteur restent toujours conservées en base.
    # Ce flag pilote uniquement le rendu documentaire final.
    include_speakers: bool = True


@dataclass(slots=True)
class BatchTranscriptCleanupConfig:
    # Nettoyage documentaire post-STT. Le batch STT reste terminé même si le LLM
    # est indisponible : le nettoyage est persisté en attente et repris ensuite.
    enabled: bool = True
    provider: str = ""  # vide = documents.provider puis refinement.provider
    model: str = "auto"
    use_context_documents: bool = True
    temperature: float = 0.0
    max_completion_tokens: int = 6000
    # 0 = tentative d'auto-détection depuis /v1/models, puis fallback_chars.
    max_input_tokens: int = 0
    fallback_input_chars: int = 24000
    context_chars: int = 12000
    carry_chars: int = 600
    retry_initial_seconds: int = 60
    retry_max_seconds: int = 3600
    # 0 = retries illimités (recommandé pour une indisponibilité ponctuelle).
    max_attempts: int = 0
    prompt: str = ""


@dataclass(slots=True)
class BatchDocumentsConfig:
    # Une fois le transcript batch final (nettoyé si activé), crée les documents
    # manquants via la file asynchrone de génération documentaire.
    generate_conversation: bool = True
    generate_summary: bool = True
    only_if_missing: bool = True


@dataclass(slots=True)
class BatchConfig:
    enabled: bool = False
    auto_enqueue_closed_sessions: bool = True
    # Par défaut, une session qui possède déjà au moins un batch completed
    # n'est jamais retraitée automatiquement, même si le modèle/config a changé.
    auto_reprocess_completed_sessions: bool = False
    # Compatibilité <=1.27 : `windows` reste la plage historique. Lorsque
    # `guarded_windows` est absent (None), elle est utilisée comme plage protégée.
    windows: list[str] = field(default_factory=lambda: ["22:00-04:00"])
    # Plages protégées : respectent session live ouverte et queue de traitement.
    # None = utiliser `windows`; [] explicite = 24/7 protégé.
    guarded_windows: list[str] | None = None
    # Plages libres : le batch peut engager/continuer une tranche malgré live/queue.
    # [] = aucune plage libre. En cas de chevauchement, unrestricted gagne.
    unrestricted_windows: list[str] = field(default_factory=list)
    timezone: str = "local"
    scan_interval_seconds: float = 60.0
    max_enqueue_per_scan: int = 200
    max_attempts: int = 3
    # Un batch traite l'audio en tranches afin de céder entre deux inférences si
    # le live redevient prioritaire.
    chunk_seconds: int = 300
    pause_when_live_session_open: bool = True
    require_idle_processing_queue: bool = True
    # Protège l'audio rolling pendant l'attente nocturne / les retries.
    retention_hours: int = 168
    stt: BatchSTTConfig = field(default_factory=BatchSTTConfig)
    transcript: BatchTranscriptConfig = field(default_factory=BatchTranscriptConfig)
    transcript_cleanup: BatchTranscriptCleanupConfig = field(default_factory=BatchTranscriptCleanupConfig)
    documents: BatchDocumentsConfig = field(default_factory=BatchDocumentsConfig)


@dataclass(slots=True)
class AttachmentConfig:
    max_upload_mb: int = 20
    max_extracted_chars: int = 120000
    llm_context_chars: int = 24000


@dataclass(slots=True)
class DocumentExportConfig:
    # Dépôt documentaire externe indépendant du cycle de vie SQLite.
    enabled: bool = False
    root: str = ""
    tree_pattern: str = "{YYYY}/{MM}/{DD}"
    # session_slug vaut toujours "session-<id>" et reste stable si le titre change.
    filename_pattern: str = "{date}-{session_slug}-{document_type}.md"
    types: list[str] = field(default_factory=lambda: ["summary", "conversation", "batch_transcript", "raw_transcript"])


@dataclass(slots=True)
class DocumentJobsConfig:
    enabled: bool = True
    retry_initial_seconds: int = 60
    retry_max_seconds: int = 3600
    # 0 = retries illimités.
    max_attempts: int = 0
    poll_seconds: float = 1.0


@dataclass(slots=True)
class DocumentConfig:
    # Vide = réutilise refinement.provider. Évite de coupler les documents à un provider nommé "main".
    provider: str = ""
    model: str = "auto"
    temperature: float = 0.0
    max_completion_tokens: int = 6000
    conversation_prompt: str = ""
    summary_prompt: str = ""
    export: DocumentExportConfig = field(default_factory=DocumentExportConfig)
    jobs: DocumentJobsConfig = field(default_factory=DocumentJobsConfig)


@dataclass(slots=True)
class ApiConfig:
    host: str = "127.0.0.1"
    port: int = 8766
    cors_origins: list[str] = field(default_factory=lambda: [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ])
    max_page_size: int = 200
    sse_poll_seconds: float = 1.0


@dataclass(slots=True)
class StorageConfig:
    # data_root reste l'alias historique. hot_root héberge DB/spool/modèles;
    # archive_root peut pointer vers un volume lent/USB pour les gros WAV retenus.
    data_root: Path = field(default_factory=default_data_dir)
    hot_root: Path = field(default_factory=default_data_dir)
    archive_root: Path = field(default_factory=default_data_dir)
    database_path: Path = field(default_factory=lambda: default_data_dir() / "transcriber.sqlite3")
    event_log_path: Path = field(default_factory=lambda: default_data_dir() / "pipewire-events.jsonl")
    retained_audio_path: Path = field(default_factory=lambda: default_data_dir() / "retained-audio")
    retained_audio_staging_path: Path = field(default_factory=lambda: default_data_dir() / "retained-audio-staging")
    # Si true, l'audio live est écrit sur staging (SSD) puis archivé en tâche de fond.
    archive_on_close: bool = False


@dataclass(slots=True)
class AppConfig:
    providers: dict[str, ProviderConfig] = field(default_factory=lambda: {"main": ProviderConfig()})
    speech: SpeechConfig = field(default_factory=SpeechConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    daemon: DaemonConfig = field(default_factory=DaemonConfig)
    refinement: RefinementConfig = field(default_factory=RefinementConfig)
    speaker: SpeakerConfig = field(default_factory=SpeakerConfig)
    batch: BatchConfig = field(default_factory=BatchConfig)
    attachments: AttachmentConfig = field(default_factory=AttachmentConfig)
    documents: DocumentConfig = field(default_factory=DocumentConfig)
    api: ApiConfig = field(default_factory=ApiConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    # Diagnostic only: source réellement chargée par ce processus.
    loaded_config_path: Path | None = None
    loaded_config_at: str | None = None
    loaded_config_mtime_ns: int | None = None

    def provider(self, name: str) -> ProviderConfig:
        try:
            return self.providers[name]
        except KeyError as exc:
            raise ValueError(f"Provider inconnu: {name}") from exc




def _load_secrets_env() -> None:
    """Charge le petit EnvironmentFile utilisateur pour les commandes CLI.

    Les variables déjà présentes dans l'environnement ont priorité. Le format
    produit par `configure-key` est volontairement simple KEY="VALUE".
    """
    path = xdg_config_home() / "ambient-transcriber" / "secrets.env"
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1].replace('\\"', '"').replace('\\\\', '\\')
        if key and key not in os.environ:
            os.environ[key] = value


def default_config_path() -> Path:
    return xdg_config_home() / "ambient-transcriber" / "config.toml"


def _merge_dataclass(instance: Any, values: dict[str, Any]) -> Any:
    for key, value in values.items():
        if not hasattr(instance, key):
            continue
        current = getattr(instance, key)
        if isinstance(current, Path):
            setattr(instance, key, Path(value).expanduser())
        elif is_dataclass(current) and isinstance(value, dict):
            _merge_dataclass(current, value)
        else:
            setattr(instance, key, value)
    return instance


def load_config(path: Path | None = None) -> AppConfig:
    _load_secrets_env()
    cfg = AppConfig()
    selected = (path or default_config_path()).expanduser().resolve()
    cfg.loaded_config_path = selected
    cfg.loaded_config_at = now_iso()
    try:
        cfg.loaded_config_mtime_ns = selected.stat().st_mtime_ns
    except OSError:
        cfg.loaded_config_mtime_ns = None
    if not selected.is_file():
        return cfg
    with selected.open("rb") as handle:
        payload = tomllib.load(handle)

    providers = payload.get("providers", {})
    if isinstance(providers, dict):
        cfg.providers = {}
        for name, values in providers.items():
            if isinstance(values, dict):
                cfg.providers[str(name)] = _merge_dataclass(ProviderConfig(), values)
        if not cfg.providers:
            cfg.providers["main"] = ProviderConfig()

    _merge_dataclass(cfg.speech, payload.get("speech", {}))
    _merge_dataclass(cfg.audio, payload.get("audio", {}))
    _merge_dataclass(cfg.daemon, payload.get("daemon", {}))
    _merge_dataclass(cfg.refinement, payload.get("refinement", {}))
    _merge_dataclass(cfg.speaker, payload.get("speaker", {}))
    _merge_dataclass(cfg.batch, payload.get("batch", {}))
    _merge_dataclass(cfg.attachments, payload.get("attachments", {}))
    _merge_dataclass(cfg.documents, payload.get("documents", {}))
    _merge_dataclass(cfg.api, payload.get("api", {}))
    storage_values = payload.get("storage", {})
    if isinstance(storage_values, dict):
        _merge_dataclass(cfg.storage, storage_values)
        # Compatibilité 1.14.x : si data_root n'existait pas, le parent de la DB
        # est l'arborescence persistante historique.
        if "data_root" not in storage_values:
            cfg.storage.data_root = cfg.storage.database_path.parent
        root = cfg.storage.data_root.expanduser()
        hot = cfg.storage.hot_root.expanduser() if "hot_root" in storage_values else root
        archive = cfg.storage.archive_root.expanduser() if "archive_root" in storage_values else root
        cfg.storage.hot_root = hot
        cfg.storage.archive_root = archive
        if "database_path" not in storage_values:
            cfg.storage.database_path = hot / "transcriber.sqlite3"
        if "event_log_path" not in storage_values:
            cfg.storage.event_log_path = hot / "pipewire-events.jsonl"
        if "retained_audio_path" not in storage_values:
            cfg.storage.retained_audio_path = archive / "retained-audio"
        if "retained_audio_staging_path" not in storage_values:
            cfg.storage.retained_audio_staging_path = hot / "retained-audio-staging"
    return cfg
