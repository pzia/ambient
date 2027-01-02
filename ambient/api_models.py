from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .config import STTProfile
from .timeline import AudioReference
from .version import REVISION_UNKNOWN

JobStatus = Literal[
    "pending", "running", "completed", "cancelling", "cancelled", "failed"
]


class ResponseModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class DeviceList(ResponseModel):
    sources: list[str]
    volumes: list[str]


class SessionSummary(ResponseModel):
    id: int
    title: str
    rev: int
    pin: Literal[0, 1]
    active: float | None
    created: float
    is_open: bool = False  # #115 phase 1 : cible d'acquisition ouverte


class SessionTitleResponse(ResponseModel):
    id: int
    title: str


class SessionTitleSuggestResponse(ResponseModel):
    """#187 : proposition de titre locale (template), distincte du titre.

    ``title`` est None quand le transcript est vide (indisponible).
    """

    id: int
    title: str | None = None


class GlossaryEntryResponse(ResponseModel):
    """#94 : entrée du glossaire local (terme + correction optionnelle)."""

    id: int
    term: str
    replacement: str
    provenance: str
    created: float


class GlossaryListResponse(ResponseModel):
    entries: list[GlossaryEntryResponse]


class GlossarySuggestionResponse(ResponseModel):
    """#94 phase 2 : suggestion issue d'une observation de correction."""

    seq: int
    sid: int
    term: str
    replacement: str
    occurrences: int = 1
    sessions: int = 1


class GlossarySuggestionsResponse(ResponseModel):
    suggestions: list[GlossarySuggestionResponse]


class SpeakerAliasResponse(ResponseModel):
    """#235 : alias générique proposé pour l'attribution au passage."""

    alias: str


class SpeakerDetachResponse(ResponseModel):
    """#235 : résultat d'une désolidarisation de passage."""

    removed: int


class EmbeddingConsentResponse(ResponseModel):
    """#81 : consentement aux empreintes vocales locales."""

    granted: bool


class EmbeddingsEraseResponse(ResponseModel):
    """#81 : résultat de l'effacement des embeddings."""

    erased: int


class AttributionSuggestionResponse(ResponseModel):
    """#235 phase 2 : proposition d'attribution automatique au passage."""

    key: str
    line: int
    text: str
    asset: str | None = None
    suggested_alias: str
    reason: str
    profile_id: int | None = None


class AttributionsResponse(ResponseModel):
    suggestions: list[AttributionSuggestionResponse]


class AttributionAcceptResponse(ResponseModel):
    rev: int


class SessionTargetResponse(ResponseModel):
    """#115 phase 1 : état de la cible d'acquisition d'une session."""

    sid: int | None
    is_open: bool
    rev: int | None = None
    since: float | None = None


class SelectVersionResponse(ResponseModel):
    """#80 : résultat du choix explicite et réversible d'une version STT."""

    rev: int
    asset: str
    profile: str
    before: str
    after: str


class Passage(ResponseModel):
    id: str
    source: str | None
    start: float | None
    ms: int | None
    purged: Literal[0, 1]
    range: tuple[int, int] | None
    timeline: AudioReference


class Decoration(ResponseModel):
    start: int
    end: int
    kind: str
    origin: str
    state: str
    approximate: bool


class Transcript(ResponseModel):
    id: int
    title: str
    body: str
    rev: int
    pin: Literal[0, 1]
    active: float | None
    created: float
    is_open: bool = False  # #115 phase 1 : cible d'acquisition ouverte
    annotations: list[tuple[int, str]]
    tags: list[tuple[int, str]]
    speakers: list[tuple[int, str, str]]
    profiles: dict[str, int | None]
    passages: list[Passage]
    decorations: list[Decoration]


class AttachmentSummary(ResponseModel):
    id: str
    filename: str
    format: str
    sha256: str
    size: int
    created_at: float


class AttachmentDetail(AttachmentSummary):
    text: str


class MultipleProfilesConflict(ResponseModel):
    alias: str
    type: Literal["multiple_profiles"]
    assets: list[str]
    profile_ids: list[int]


class UnassignedLabelConflict(ResponseModel):
    alias: str
    type: Literal["unassigned_label"]
    message: str


SpeakerConflict = Annotated[
    MultipleProfilesConflict | UnassignedLabelConflict,
    Field(discriminator="type"),
]


class SpeakerAssignment(ResponseModel):
    id: int
    sid: int
    asset: str
    alias: str
    profile_id: int
    origin: str
    provenance: str
    created: float
    name: str | None
    embedding_model: str | None


class RawJob(ResponseModel):
    id: int
    asset: str
    profile: STTProfile
    state: JobStatus
    tries: int
    due: float
    result: str | None
    events: str | None


class JobVersion(ResponseModel):
    id: int
    result: str | None
    events: str | None
    created: float


class EngineResult(ResponseModel):
    result: str | None
    state: JobStatus


class EngineComparison(ResponseModel):
    tiny: EngineResult | None
    nano: EngineResult | None
    two_b: EngineResult | None = Field(alias="2b")
    small: EngineResult | None
    turbo: EngineResult | None
    parakeet: EngineResult | None


class DocumentVersion(ResponseModel):
    sid: int
    rev: int
    kind: str
    source: str
    value: str


class OperationEvent(ResponseModel):
    rev: int
    origin: str
    payload: str


class CaptureTrack(ResponseModel):
    frames_read: int
    frames_lost: int
    write_errors: int
    restarts: int
    last: float | None = None  # #175 : tick de dernière trame (CLOCK_BOOTTIME)


class CaptureStats(ResponseModel):
    state: Literal["stopped", "no_source", "degraded", "ok"]
    cause: Literal[
        "stopped",
        "no_space",
        "enum_error",
        "no_source",
        "write_error",
        "frame_loss",
        "restart",
    ] | None = None
    frames_read: int
    frames_lost: int
    track_restarts: int
    write_errors: int
    tracks: dict[str, CaptureTrack]
    wanted: list[str] | None = None  # #175 : sources voulues à la publication
    updated: float


class CaptureSource(ResponseModel):
    """#175 : fraîcheur/présence d'une source (statut par source de doctor)."""

    status: Literal["ok", "starting", "blocked", "lost"]
    silent_s: float | None = None


class LatencySummary(ResponseModel):
    count: int
    last: int | None
    p50: int | None
    p95: int | None


class LatencySummaries(ResponseModel):
    first_partial: LatencySummary
    tiny_final: LatencySummary


class JobCount(ResponseModel):
    profile: STTProfile
    state: JobStatus
    count: int
    # #206 : arriéré audio (s) et ancienneté (s) du segment (profil, état).
    # None quand la donnée n'existe pas (jamais convertie en zéro).
    backlog_seconds: float | None = None
    oldest_age_s: float | None = None
    # #206 phase 2 : ventilation par origine des jobs actifs du segment
    # (clés « live », « reprocess », « unknown »). Dict vide pour les
    # segments terminés.
    by_origin: dict[str, int] = Field(default_factory=dict)


class DoctorWorker(ResponseModel):
    worker: str
    state: str
    heartbeat: float | None
    retry_count: int
    next_retry_at: float | None
    last_error_code: str | None
    updated: float | None


class ModelAvailability(ResponseModel):
    tiny: bool
    nano: bool
    two_b: bool = Field(alias="2b")
    small: bool
    turbo: bool
    parakeet: bool


class ResourceBudget(ResponseModel):
    reserved_bytes: int
    rss_bytes: int
    budget_bytes: int
    processes: int
    preempt_requested: bool
    over_budget: bool


class JobLastError(ResponseModel):
    """#137 : dernier événement d'erreur de job (borné, sans texte ni chemin)."""

    code: str
    attempt: int
    profile: str
    job: int
    at: float


class JobErrors(ResponseModel):
    """#137 : compteurs par code stable, dernier événement, tries des échecs.

    ``by_code`` compte les événements d'erreur (retries et échecs terminaux,
    comme le journal) depuis l'activation de l'instrumentation ; ``failed_tries``
    est la distribution des ``tries`` des jobs en état failed (base courante).
    """

    by_code: dict[str, int] = Field(default_factory=dict)
    last: JobLastError | None = None
    failed_tries: dict[str, int] = Field(default_factory=dict)


class DoctorResponse(ResponseModel):
    version: str
    revision: str = REVISION_UNKNOWN
    sqlite: str
    integrity: str
    heavy_admission: Literal[
        "POWER_OR_LOAD", "IDLE_UNAVAILABLE", "DESKTOP_ACTIVE", "OK", "RESOURCE_BUDGET"
    ]
    pending_clips: int
    pending_oldest_age_s: float | None
    capture: CaptureStats | None
    capture_assessment: Literal[
        "capture_stopped",
        "unknown",
        "no_source",
        "capture_degraded",
        "stt_failure",
        "capture_ok",
        "capture_stale",
        "capture_starting",
        "capture_blocked",
        "capture_no_space",
        "capture_enum_error",
        "capture_source_lost",
        "capture_source_blocked",
    ]
    capture_sources: dict[str, CaptureSource] | None = None
    job_errors: JobErrors | None = None
    backlog_seconds: float
    oldest_job_age: float | None = None  # #186 : âge du plus ancien job non terminé
    suggested_profiles: list[STTProfile]
    space: bool
    purge_blocked: int
    disk_free: int
    ffmpeg: bool
    sources: int
    mounted: bool
    record: bool
    live: bool
    streams: int
    models: ModelAvailability
    tiny_empty: int
    latency_ms: LatencySummaries
    jobs: list[JobCount]
    workers: list[DoctorWorker]
    resource_budget: ResourceBudget | None = None
