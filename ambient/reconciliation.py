from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .config import SAMPLE_RATE
from .timeline import AudioReference

SCHEMA_VERSION = 1
STATE_PREFIX = "reconciliation:"
CURRENT_KEY = "reconciliation:current"
CONFIDENCE_THRESHOLD = 0.8
ESCALATION_CONFIDENCE = 0.55
ESCALATION_RECOVERY_CONFIDENCE = 0.7
ESCALATION_COOLDOWN_SECONDS = 60.0
MAX_CONTEXT_HYPOTHESES = 8
SESSION_GAP_SAMPLES = 300 * SAMPLE_RATE
TIMER_POLICIES = {
    "capture": {
        "constraint": "continuity",
        "metrics": ["frames_read", "frames_lost", "track_restarts", "pending_age"],
    },
    "live": {
        "constraint": "interactive",
        "metrics": ["first_partial.p50", "first_partial.p95"],
    },
    "batch": {
        "constraint": "asynchronous",
        "metrics": ["tiny_final.p50", "tiny_final.p95", "job_duration", "rss_cpu"],
    },
}


class Entity(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, validate_assignment=True
    )


class SampleRange(Entity):
    start_sample: int = Field(ge=0)
    end_sample: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_range(self):
        if self.end_sample <= self.start_sample:
            raise ValueError("Invalid sample range")
        return self


class ReferenceInterval(SampleRange):
    confidence: float = Field(ge=0, le=1)
    provenance: str = Field(min_length=1)


class TimeMap(Entity):
    source: str = Field(min_length=1)
    clock_domain: str = Field(min_length=1)
    offset_samples: int
    drift_ppm: float = Field(default=0, ge=-100000, le=100000)
    confidence: float = Field(ge=0, le=1)
    provenance: str = Field(min_length=1)

    def map_sample(self, sample: int, sample_rate: int = SAMPLE_RATE) -> int:
        if sample < 0 or sample_rate <= 0:
            raise ValueError("Invalid source sample")
        scaled = sample * SAMPLE_RATE / sample_rate
        return self.offset_samples + round(scaled * (1 + self.drift_ppm / 1_000_000))

    def map_reference(self, reference: AudioReference) -> ReferenceInterval:
        if (
            reference.source != self.source
            or reference.clock_domain != self.clock_domain
            or reference.start_sample is None
            or reference.end_sample is None
        ):
            raise ValueError("TIME_MAP.RANGE_REQUIRED")
        return ReferenceInterval(
            start_sample=self.map_sample(
                reference.start_sample, reference.sample_rate
            ),
            end_sample=self.map_sample(reference.end_sample, reference.sample_rate),
            confidence=self.confidence,
            provenance=self.provenance,
        )


class EngineCapabilities(Entity):
    text: bool = True
    words: bool = False
    timestamps: bool = False
    confidence: bool = False
    streaming: bool = False


class Segmentation(Entity):
    version: int = Field(ge=1)
    input: SampleRange
    fresh: SampleRange
    leading_overlap_samples: int = Field(default=0, ge=0)
    trailing_overlap_samples: int = Field(default=0, ge=0)


class RecognitionRun(Entity):
    id: str = Field(min_length=1)
    sid: int = Field(gt=0)
    engine: str = Field(min_length=1)
    model: str = Field(min_length=1)
    version: str = Field(min_length=1)
    capabilities: EngineCapabilities
    input_assets: list[str] = Field(min_length=1)
    interval: ReferenceInterval
    segmentation: Segmentation
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    provenance: str = Field(min_length=1)
    sequence: int = Field(default=0, ge=0)
    status: Literal["running", "completed", "failed"] = "completed"


class HypothesisWord(Entity):
    text: str
    start_sample: int | None = Field(default=None, ge=0)
    end_sample: int | None = Field(default=None, ge=0)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_word(self):
        if (self.start_sample is None) != (self.end_sample is None):
            raise ValueError("Incomplete word range")
        if (
            self.start_sample is not None
            and self.end_sample is not None
            and self.end_sample <= self.start_sample
        ):
            raise ValueError("Invalid word range")
        return self


class TranscriptHypothesis(Entity):
    id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    sid: int = Field(gt=0)
    text: str
    interval: ReferenceInterval
    words: list[HypothesisWord] = []
    confidence: float | None = Field(default=None, ge=0, le=1)
    status: Literal["proposed", "contested", "validated", "corrected"] = "proposed"
    provenance: str = Field(min_length=1)
    sequence: int = Field(default=0, ge=0)


class ConsolidationRun(Entity):
    id: str = Field(min_length=1)
    sid: int = Field(gt=0)
    model: str = Field(min_length=1)
    version: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    hypothesis_ids: list[str]
    provenance: str = Field(min_length=1)
    sequence: int = Field(default=0, ge=0)
    status: Literal["running", "completed", "failed"] = "completed"


class TextOperation(Entity):
    span_id: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    before: str
    insert: str

    @model_validator(mode="after")
    def validate_operation(self):
        if self.end != self.start + len(self.before):
            raise ValueError("Operation range differs from before text")
        return self


class ConsolidationProposal(Entity):
    id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    sid: int = Field(gt=0)
    operations: list[TextOperation]
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    before_sha256: dict[str, str]
    after_sha256: dict[str, str]
    model: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    uncertainties: list[str] = []
    status: Literal["proposed", "accepted", "rejected"] = "proposed"
    reviewed_by: str | None = None
    provenance: str = Field(min_length=1)
    sequence: int = Field(default=0, ge=0)


class EscalationRequest(Entity):
    id: str = Field(min_length=1)
    sid: int = Field(gt=0)
    interval: ReferenceInterval
    motif: str = Field(min_length=1)
    hypothesis_ids: list[str]
    input_assets: list[str] = Field(min_length=1)
    engine: str = Field(min_length=1)
    model: str = Field(min_length=1)
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(pattern=r"^[0-9a-f]{64}$")
    cooldown_until: float
    remote: bool = False
    consent: bool = False
    budget: int = Field(ge=1)
    depth: int = Field(default=0, ge=0)
    max_depth: int = Field(default=2, ge=1)
    parent_id: str | None = None
    run_id: str | None = None
    status: Literal["pending", "completed", "rejected"] = "pending"
    provenance: str = Field(min_length=1)
    sequence: int = Field(default=0, ge=0)


class CanonicalSpan(Entity):
    id: str = Field(min_length=1)
    sid: int = Field(gt=0)
    interval: ReferenceInterval
    text: str
    status: Literal["proposed", "validated", "contested", "corrected"]
    hypothesis_ids: list[str] = []
    proposal_ids: list[str] = []
    provenance: str = Field(min_length=1)
    sequence: int = Field(default=0, ge=0)
    version: int = Field(default=1, ge=1)


class RecoveryMarker(Entity):
    engine: str = Field(min_length=1)
    interval: ReferenceInterval
    confidence: float = Field(ge=0, le=1)
    hypothesis_ids: list[str]
    sequence: int = Field(ge=0)


class ReconciliationState(Entity):
    version: Literal[1] = 1
    sid: int = Field(gt=0)
    sequence: int = Field(default=0, ge=0)
    time_maps: list[TimeMap] = []
    assets: dict[str, ReferenceInterval] = {}
    runs: list[RecognitionRun] = []
    hypotheses: list[TranscriptHypothesis] = []
    consolidation_runs: list[ConsolidationRun] = []
    proposals: list[ConsolidationProposal] = []
    escalations: list[EscalationRequest] = []
    spans: list[CanonicalSpan] = []
    recoveries: list[RecoveryMarker] = []


def state_key(sid: int) -> str:
    return f"{STATE_PREFIX}{sid}:v{SCHEMA_VERSION}"


def get_state(d, sid: int) -> ReconciliationState:
    row = d.execute("select value from runtime where key=?", (state_key(sid),)).fetchone()
    return (
        ReconciliationState.model_validate_json(row[0])
        if row
        else ReconciliationState(sid=sid)
    )


def save_state(d, state: ReconciliationState) -> None:
    d.execute(
        "insert or replace into runtime(key,value) values(?,?)",
        (state_key(state.sid), state.model_dump_json()),
    )


def load_state(d, sid: int, create: bool = False) -> ReconciliationState:
    state = get_state(d, sid)
    if create and not d.execute(
        "select 1 from runtime where key=?", (state_key(sid),)
    ).fetchone():
        if not d.execute("select 1 from sessions where id=?", (sid,)).fetchone():
            raise KeyError(sid)
        save_state(d, state)
    return state


def next_sequence(state: ReconciliationState) -> int:
    state.sequence += 1
    return state.sequence


def merge_states(
    target: ReconciliationState, source: ReconciliationState, target_sid: int
) -> ReconciliationState:
    """#174 : fusionne l'état de réconciliation d'une session source dans
    la cible lors d'une fusion de sessions, dans la même transaction.

    Tous les objets de la source passent à ``target_sid`` ; les identifiants
    d'assets sont immuables et uniques, les intervalles temporels restent
    valides car l'audio brut est immuable. Retourne l'état fusionné.
    """
    merged = target.model_copy(deep=True)
    merged.sid = target_sid
    for asset_id, interval in source.assets.items():
        merged.assets[asset_id] = interval
    for run in source.runs:
        run.sid = target_sid
        merged.runs.append(run)
    for hyp in source.hypotheses:
        hyp.sid = target_sid
        merged.hypotheses.append(hyp)
    for crun in source.consolidation_runs:
        crun.sid = target_sid
        merged.consolidation_runs.append(crun)
    for prop in source.proposals:
        prop.sid = target_sid
        merged.proposals.append(prop)
    for esc in source.escalations:
        esc.sid = target_sid
        merged.escalations.append(esc)
    for span in source.spans:
        span.sid = target_sid
        merged.spans.append(span)
    merged.recoveries.extend(source.recoveries)
    # Cartes temporelles : concatène sans doublon (source + domaine d'horloge)
    seen = {(t.source, t.clock_domain) for t in merged.time_maps}
    for tm in source.time_maps:
        if (tm.source, tm.clock_domain) not in seen:
            merged.time_maps.append(tm)
            seen.add((tm.source, tm.clock_domain))
    merged.sequence = max(target.sequence, source.sequence)
    return merged


def partition_for_split(
    state: ReconciliationState, moved_assets: set[str], new_sid: int
) -> tuple[ReconciliationState, ReconciliationState]:
    """#174 : répartit l'état de réconciliation lors d'une scission.

    Les objets entièrement liés aux assets déplacés suivent vers la nouvelle
    session (``sid`` mis à jour) ; les autres restent dans l'ancienne. Tout
    objet qui référence des assets des DEUX côtés, ou toute carte temporelle
    partagée entre les deux, est ambigu : ``Conflict`` est levé pour refuser
    la scission sans perte plutôt que de corrompre l'état.
    Retourne ``(old_state, new_state)``.
    """
    from .core import Conflict

    moved = set(moved_assets)
    old = state.model_copy(deep=True)
    old.sid = state.sid
    new = ReconciliationState(sid=new_sid)

    def side(refs) -> str:
        flags = {r in moved for r in refs}
        if flags == {True}:
            return "new"
        if flags in ({False}, set()):
            return "old"
        raise Conflict(
            "réconciliation ambiguë : références d'extraits des deux côtés"
        )

    # assets : partition directe par identifiant
    old.assets = {k: v for k, v in old.assets.items() if k not in moved}
    new.assets = {k: v for k, v in state.assets.items() if k in moved}

    # runs et escalations : partition par input_assets
    old.runs, new.runs = [], []
    for run in old.runs:
        target = new if side(run.input_assets) == "new" else old
        if target is new:
            run.sid = new_sid
            new.runs.append(run)
        else:
            old.runs.append(run)
    old.escalations, new.escalations = [], []
    for esc in old.escalations:
        target = new if side(esc.input_assets) == "new" else old
        if target is new:
            esc.sid = new_sid
            new.escalations.append(esc)
        else:
            old.escalations.append(esc)

    # hypotheses : suivent leur run parent
    run_side = {r.id: side(r.input_assets) for r in state.runs}
    old.hypotheses, new.hypotheses = [], []
    for hyp in old.hypotheses:
        target = new if run_side.get(hyp.run_id) == "new" else old
        if target is new:
            hyp.sid = new_sid
            new.hypotheses.append(hyp)
        else:
            old.hypotheses.append(hyp)
    hyp_side = {h.id: run_side.get(h.run_id, "old") for h in state.hypotheses}

    # consolidation runs : suivent leurs hypotheses parentes
    old.consolidation_runs, new.consolidation_runs = [], []
    for crun in old.consolidation_runs:
        target = new if side(hyp_side.get(h, "old") for h in crun.hypothesis_ids) == "new" else old
        if target is new:
            crun.sid = new_sid
            new.consolidation_runs.append(crun)
        else:
            old.consolidation_runs.append(crun)
    crun_side = {
        c.id: ("new" if c.sid == new_sid else "old") for c in new.consolidation_runs
    }
    crun_side.update(
        {c.id: "old" for c in old.consolidation_runs}
    )

    # proposals : suivent leur consolidation run parent
    old.proposals, new.proposals = [], []
    for prop in old.proposals:
        target = new if crun_side.get(prop.run_id) == "new" else old
        if target is new:
            prop.sid = new_sid
            new.proposals.append(prop)
        else:
            old.proposals.append(prop)
    prop_side = {p.id: crun_side.get(p.run_id, "old") for p in state.proposals}

    # spans : suivent leurs hypotheses et proposals parentes
    old.spans, new.spans = [], []
    for span in old.spans:
        refs = list(span.hypothesis_ids) + list(span.proposal_ids)
        sides = {hyp_side.get(h, prop_side.get(h, "old")) for h in refs}
        if sides == {"new"}:
            span.sid = new_sid
            new.spans.append(span)
        elif sides <= {"old"}:
            old.spans.append(span)
        else:
            raise Conflict(
                "réconciliation ambiguë : span lié aux deux côtés de la coupure"
            )

    # recoveries : suivent leurs hypotheses parentes
    old.recoveries, new.recoveries = [], []
    for rec in old.recoveries:
        sides = {hyp_side.get(h, "old") for h in rec.hypothesis_ids}
        if sides == {"new"}:
            new.recoveries.append(rec)
        elif sides <= {"old"}:
            old.recoveries.append(rec)
        else:
            raise Conflict(
                "réconciliation ambiguë : recovery liée aux deux côtés"
            )

    # time maps : partagés entre les deux côtés => ambigu, sinon rattachés au
    # seul côté présent. On refuse si des assets des deux côtés existent et
    # qu'au moins une time map est présente (impossible à répartir sans perte).
    if state.time_maps and old.assets and new.assets:
        raise Conflict(
            "réconciliation ambiguë : cartes temporelles partagées entre les "
            "deux sessions après scission"
        )
    if new.assets:
        new.time_maps = old.time_maps
        old.time_maps = []

    old.sequence = state.sequence
    new.sequence = state.sequence
    return old, new


def find_time_map(state: ReconciliationState, reference: AudioReference) -> TimeMap | None:
    return next(
        (
            time_map
            for time_map in state.time_maps
            if time_map.source == reference.source
            and time_map.clock_domain == reference.clock_domain
        ),
        None,
    )


def register_audio_reference(
    d, sid: int, aid: str, reference: AudioReference
) -> ReferenceInterval | None:
    if (
        reference.segmentation_version < 2
        or reference.start_sample is None
        or reference.end_sample is None
    ):
        return None
    state = load_state(d, sid, create=True)
    time_map = find_time_map(state, reference)
    if time_map is None:
        session = d.execute(
            "select created from sessions where id=?", (sid,)
        ).fetchone()
        if not session:
            raise KeyError(sid)
        source_start = round(
            reference.start_sample * SAMPLE_RATE / reference.sample_rate
        )
        existing_end = max(
            (item.end_sample for item in state.assets.values()), default=0
        )
        offset = existing_end - source_start
        provenance = "initial-range-anchor"
        if reference.time_base == "unix" and reference.start_unix is not None:
            candidate = round(
                (reference.start_unix - session["created"]) * SAMPLE_RATE
            ) - source_start
            if 0 <= candidate + source_start <= existing_end + SESSION_GAP_SAMPLES:
                offset = candidate
                provenance = "initial-unix-anchor"
        time_map = TimeMap(
            source=reference.source,
            clock_domain=reference.clock_domain,
            offset_samples=offset,
            confidence=0.5,
            provenance=provenance,
        )
        state.time_maps.append(time_map)
    interval = time_map.map_reference(reference)
    state.assets[aid] = interval
    save_state(d, state)
    d.execute(
        "insert or replace into runtime(key,value) values(?,?)",
        (CURRENT_KEY, str(sid)),
    )
    return interval


def find_conversation(d, reference: AudioReference) -> tuple[int | None, bool]:
    if (
        reference.segmentation_version < 2
        or reference.start_sample is None
        or reference.end_sample is None
    ):
        return None, False
    current = d.execute("select value from runtime where key=?", (CURRENT_KEY,)).fetchone()
    if not current:
        return None, False
    sid = int(current[0])
    state = get_state(d, sid)
    time_map = find_time_map(state, reference)
    if time_map is None:
        return None, False
    try:
        interval = time_map.map_reference(reference)
    except ValueError:
        return None, False
    if not state.assets:
        return sid, True
    starts = [item.start_sample for item in state.assets.values()]
    ends = [item.end_sample for item in state.assets.values()]
    if interval.end_sample < min(starts):
        gap = min(starts) - interval.end_sample
    elif interval.start_sample > max(ends):
        gap = interval.start_sample - max(ends)
    else:
        gap = 0
    return (sid if gap <= SESSION_GAP_SAMPLES else None), True


def calibrate_time_map(
    d,
    sid: int,
    source: str,
    clock_domain: str,
    offset_samples: int,
    drift_ppm: float,
    confidence: float,
    provenance: str,
) -> None:
    state = load_state(d, sid, create=True)
    time_map = next(
        (
            item
            for item in state.time_maps
            if item.source == source and item.clock_domain == clock_domain
        ),
        None,
    )
    if time_map is None:
        raise KeyError(clock_domain)
    time_map.offset_samples = offset_samples
    time_map.drift_ppm = drift_ppm
    time_map.confidence = confidence
    time_map.provenance = provenance
    save_state(d, state)


def record_recognition(
    d, run: RecognitionRun, hypothesis: TranscriptHypothesis
) -> None:
    if run.sid != hypothesis.sid or hypothesis.run_id != run.id:
        raise ValueError("RECOGNITION.PROVENANCE")
    state = load_state(d, run.sid, create=True)
    existing = next((item for item in state.runs if item.id == run.id), None)
    if existing:
        existing_hypothesis = next(
            (item for item in state.hypotheses if item.run_id == run.id), None
        )
        if (
            existing.input_sha256 != run.input_sha256
            or not existing_hypothesis
            or existing_hypothesis.id != hypothesis.id
            or existing_hypothesis.text != hypothesis.text
            or existing_hypothesis.interval != hypothesis.interval
        ):
            raise ValueError("RECOGNITION.CONFLICT")
        return
    if any(item.id == hypothesis.id for item in state.hypotheses):
        raise ValueError("RECOGNITION.CONFLICT")
    if not run.capabilities.words and hypothesis.words:
        raise ValueError("RECOGNITION.WORDS_UNDECLARED")
    if not run.capabilities.timestamps and any(
        word.start_sample is not None for word in hypothesis.words
    ):
        raise ValueError("RECOGNITION.TIMESTAMPS_UNDECLARED")
    if not run.capabilities.confidence and hypothesis.confidence is not None:
        raise ValueError("RECOGNITION.CONFIDENCE_UNDECLARED")
    if (
        hypothesis.interval.confidence != run.interval.confidence
        or hypothesis.interval.provenance != run.interval.provenance
    ):
        raise ValueError("RECOGNITION.TIME_PROVENANCE")
    if (
        hypothesis.interval.start_sample < run.interval.start_sample
        or hypothesis.interval.end_sample > run.interval.end_sample
    ):
        raise ValueError("RECOGNITION.INTERVAL")
    state.runs.append(run.model_copy(update={"sequence": next_sequence(state)}))
    state.hypotheses.append(
        hypothesis.model_copy(update={"sequence": next_sequence(state)})
    )
    save_state(d, state)


def normalized_text(text: str) -> str:
    return " ".join(text.split()).casefold()


def overlap_ratio(left: SampleRange, right: SampleRange) -> float:
    intersection = max(
        0,
        min(left.end_sample, right.end_sample)
        - max(left.start_sample, right.start_sample),
    )
    shortest = min(
        left.end_sample - left.start_sample,
        right.end_sample - right.start_sample,
    )
    return intersection / shortest if shortest else 0


def canonicalize(d, sid: int) -> None:
    state = load_state(d, sid, create=True)
    for hypothesis in sorted(
        state.hypotheses, key=lambda item: (item.interval.start_sample, item.sequence)
    ):
        if any(
            hypothesis.id in span.hypothesis_ids for span in state.spans
        ):
            continue
        overlaps = [
            span
            for span in state.spans
            if overlap_ratio(hypothesis.interval, span.interval) > 0
        ]
        same = [
            span
            for span in overlaps
            if normalized_text(span.text) == normalized_text(hypothesis.text)
            and overlap_ratio(hypothesis.interval, span.interval)
            >= CONFIDENCE_THRESHOLD
        ]
        if any(span.status in ("validated", "corrected") for span in same):
            continue
        merge = next(
            (
                span
                for span in same
                if span.status == "proposed"
                and span.interval.confidence >= CONFIDENCE_THRESHOLD
                and hypothesis.interval.confidence >= CONFIDENCE_THRESHOLD
            ),
            None,
        )
        if merge:
            merge.hypothesis_ids.append(hypothesis.id)
            merge.interval = ReferenceInterval(
                start_sample=min(
                    merge.interval.start_sample, hypothesis.interval.start_sample
                ),
                end_sample=max(merge.interval.end_sample, hypothesis.interval.end_sample),
                confidence=min(
                    merge.interval.confidence, hypothesis.interval.confidence
                ),
                provenance=merge.interval.provenance
                + "+"
                + hypothesis.interval.provenance,
            )
            merged = [
                item
                for item in state.hypotheses
                if item.id in merge.hypothesis_ids
            ]
            if all(
                item.confidence is not None
                and item.confidence >= ESCALATION_RECOVERY_CONFIDENCE
                for item in merged
            ):
                run_engines = {run.id: run.engine for run in state.runs}
                engines = {
                    run_engines[item.run_id]
                    for item in merged
                    if item.run_id in run_engines
                }
                for engine in sorted(engines):
                    state.recoveries.append(
                        RecoveryMarker(
                            engine=engine,
                            interval=merge.interval.model_copy(deep=True),
                            confidence=min(
                                item.confidence or 0 for item in merged
                            ),
                            hypothesis_ids=list(merge.hypothesis_ids),
                            sequence=next_sequence(state),
                        )
                    )
            continue
        status: Literal["proposed", "contested"] = (
            "proposed"
            if hypothesis.interval.confidence >= CONFIDENCE_THRESHOLD and not overlaps
            else "contested"
        )
        state.spans.append(
            CanonicalSpan(
                id=f"span:{sid}:{next_sequence(state)}",
                sid=sid,
                interval=hypothesis.interval,
                text=hypothesis.text,
                status=status,
                hypothesis_ids=[hypothesis.id],
                provenance=hypothesis.provenance,
                sequence=next_sequence(state),
            )
        )
    save_state(d, state)


def digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()


def request_escalation(
    d,
    sid: int,
    interval: ReferenceInterval,
    hypothesis_ids: list[str],
    engine: str,
    model: str,
    motif: str,
    now_unix: float,
    explicit: bool = False,
    remote: bool = False,
    consent: bool = False,
    budget: int = 1,
    depth: int = 0,
    max_depth: int = 2,
    parent_id: str | None = None,
) -> str:
    if interval.confidence < CONFIDENCE_THRESHOLD:
        raise ValueError("ESCALATION.TIME_CONFIDENCE")
    if not 1 <= len(hypothesis_ids) <= MAX_CONTEXT_HYPOTHESES:
        raise ValueError("ESCALATION.CONTEXT")
    if remote and not consent:
        raise ValueError("ESCALATION.CONSENT")
    if depth >= max_depth or depth + 1 > budget:
        raise ValueError("ESCALATION.BUDGET")
    state = load_state(d, sid, create=True)
    hypotheses = [
        next((item for item in state.hypotheses if item.id == hid), None)
        for hid in hypothesis_ids
    ]
    if any(item is None for item in hypotheses):
        raise KeyError("hypothesis")
    selected = [item for item in hypotheses if item is not None]
    if any(overlap_ratio(interval, item.interval) <= 0 for item in selected):
        raise ValueError("ESCALATION.INTERVAL")
    run_ids = {item.run_id for item in selected}
    input_assets = sorted(
        {
            aid
            for run in state.runs
            if run.id in run_ids
            for aid in run.input_assets
        }
    )
    if not input_assets:
        raise ValueError("ESCALATION.INPUT")
    if parent_id:
        parent = next(
            (item for item in state.escalations if item.id == parent_id), None
        )
        if not parent or depth <= parent.depth:
            raise ValueError("ESCALATION.ACYCLIC")
    if not explicit:
        run_engines = {run.id: run.engine for run in state.runs}
        engines = {run_engines.get(item.run_id) for item in selected}
        low_confidence = any(
            item.confidence is not None and item.confidence < ESCALATION_CONFIDENCE
            for item in selected
        )
        disagreement = len({normalized_text(item.text) for item in selected}) > 1
        if not {"tiny", "nano"}.issubset(engines) or not (
            low_confidence or disagreement
        ):
            raise ValueError("ESCALATION.NOT_NEEDED")
    input_sha256 = digest(
        {
            "hypotheses": [
                item.model_dump(mode="json")
                for item in sorted(selected, key=lambda value: value.id)
            ],
            "interval": interval.model_dump(mode="json"),
            "engine": engine,
            "model": model,
        }
    )
    idempotency_key = digest(
        {
            "sid": sid,
            "interval": [interval.start_sample, interval.end_sample],
            "engine": engine,
            "model": model,
            "input": input_sha256,
        }
    )
    existing = next(
        (item for item in state.escalations if item.idempotency_key == idempotency_key),
        None,
    )
    if existing:
        return existing.id
    previous = next(
        (
            item
            for item in reversed(state.escalations)
            if item.engine == engine and overlap_ratio(interval, item.interval) > 0
        ),
        None,
    )
    if previous:
        if previous.cooldown_until > now_unix:
            return previous.id
        recovered = any(
            marker.sequence > previous.sequence
            and overlap_ratio(interval, marker.interval) > 0
            for marker in state.recoveries
        )
        if not explicit and not recovered:
            return previous.id
    request = EscalationRequest(
        id=f"escalation:{sid}:{next_sequence(state)}",
        sid=sid,
        interval=interval,
        motif=motif,
        hypothesis_ids=hypothesis_ids,
        input_assets=input_assets,
        engine=engine,
        model=model,
        input_sha256=input_sha256,
        idempotency_key=idempotency_key,
        cooldown_until=now_unix + ESCALATION_COOLDOWN_SECONDS,
        remote=remote,
        consent=consent,
        budget=budget,
        depth=depth,
        max_depth=max_depth,
        parent_id=parent_id,
        provenance="bounded-escalation-v1",
        sequence=next_sequence(state),
    )
    state.escalations.append(request)
    save_state(d, state)
    return request.id


def complete_escalation(
    d, sid: int, request_id: str, run: RecognitionRun, hypothesis: TranscriptHypothesis
) -> str:
    state = load_state(d, sid)
    request = next(
        (item for item in state.escalations if item.id == request_id), None
    )
    if not request:
        raise KeyError(request_id)
    if request.status == "completed":
        if not request.run_id:
            raise ValueError("ESCALATION.STATE")
        return request.run_id
    if request.status != "pending":
        raise ValueError("ESCALATION.STATE")
    if request.engine != run.engine or request.model != run.model:
        raise ValueError("ESCALATION.ENGINE")
    if not set(run.input_assets).issubset(set(request.input_assets)):
        raise ValueError("ESCALATION.INPUT")
    if (
        run.interval.start_sample < request.interval.start_sample
        or run.interval.end_sample > request.interval.end_sample
    ):
        raise ValueError("ESCALATION.INTERVAL")
    record_recognition(d, run, hypothesis)
    state = load_state(d, sid)
    request = next(item for item in state.escalations if item.id == request_id)
    request.status = "completed"
    request.run_id = run.id
    save_state(d, state)
    return run.id


def request_batch(
    d,
    sid: int,
    interval: ReferenceInterval,
    hypothesis_ids: list[str],
    now_unix: float,
    model: str = "whisper-large-v3-turbo",
) -> str:
    pinned = d.execute("select pin from sessions where id=?", (sid,)).fetchone()
    if not pinned or not pinned[0]:
        raise ValueError("BATCH.RETENTION")
    state = load_state(d, sid)
    hypotheses = [
        next((item for item in state.hypotheses if item.id == hid), None)
        for hid in hypothesis_ids
    ]
    if any(item is None for item in hypotheses):
        raise KeyError("hypothesis")
    run_ids = {item.run_id for item in hypotheses if item is not None}
    asset_ids = {
        aid
        for run in state.runs
        if run.id in run_ids
        for aid in run.input_assets
    }
    retained = {
        row[0]
        for row in d.execute("select id from assets where sid=?", (sid,)).fetchall()
    }
    if not asset_ids or not asset_ids.issubset(retained):
        raise ValueError("BATCH.AUDIO")
    if any(
        aid not in state.assets
        or overlap_ratio(interval, state.assets[aid]) <= 0
        for aid in asset_ids
    ):
        raise ValueError("BATCH.INTERVAL")
    return request_escalation(
        d,
        sid,
        interval,
        hypothesis_ids,
        "turbo",
        model,
        "batch-targeted",
        now_unix,
        explicit=True,
    )


def apply_operations(
    text: str, operations: list[TextOperation], reverse: bool = False
) -> str:
    points = list(text)
    transformed = []
    for operation in operations:
        if reverse:
            operation = operation.model_copy(
                update={
                    "end": operation.start + len(operation.insert),
                    "before": operation.insert,
                    "insert": operation.before,
                }
            )
        transformed.append(operation)
    ordered = sorted(transformed, key=lambda item: item.start)
    for previous, current in zip(ordered, ordered[1:], strict=False):
        if current.start == previous.start or current.start < previous.end:
            raise ValueError("CONSOLIDATION.OVERLAP")
    for operation in reversed(ordered):
        if operation.start > len(points) or operation.end > len(points):
            raise ValueError("CONSOLIDATION.STALE")
        if points[operation.start : operation.end] != list(operation.before):
            raise ValueError("CONSOLIDATION.STALE")
        points[operation.start : operation.end] = list(operation.insert)
    return "".join(points)


def create_consolidation(
    d,
    sid: int,
    operations: list[TextOperation],
    model: str,
    prompt_version: str,
    confidence: float,
    uncertainties: list[str],
) -> str:
    if not operations:
        raise ValueError("CONSOLIDATION.EMPTY")
    state = load_state(d, sid, create=True)
    if not state.hypotheses:
        raise ValueError("CONSOLIDATION.INPUT")
    spans = [span for span in state.spans if span.status != "corrected"]
    by_id = {span.id: span for span in spans}
    if any(operation.span_id not in by_id for operation in operations):
        raise ValueError("CONSOLIDATION.HUMAN")
    before = {span.id: span.text for span in spans}
    before_hashes = {sid_: digest(text) for sid_, text in before.items()}
    after = {
        span_id: apply_operations(
            text, [operation for operation in operations if operation.span_id == span_id]
        )
        for span_id, text in before.items()
    }
    input_sha256 = digest(
        {
            "hypotheses": [
                item.model_dump(mode="json")
                for item in sorted(state.hypotheses, key=lambda value: value.id)
            ],
            "spans": [
                item.model_dump(mode="json")
                for item in sorted(spans, key=lambda value: value.id)
            ],
        }
    )
    run = ConsolidationRun(
        id=f"consolidation-run:{sid}:{next_sequence(state)}",
        sid=sid,
        model=model,
        version="text-consolidation-v1",
        prompt_version=prompt_version,
        input_sha256=input_sha256,
        hypothesis_ids=[item.id for item in state.hypotheses],
        provenance="global-snapshot-v1",
        sequence=next_sequence(state),
    )
    proposal = ConsolidationProposal(
        id=f"consolidation-proposal:{sid}:{next_sequence(state)}",
        run_id=run.id,
        sid=sid,
        operations=operations,
        input_sha256=input_sha256,
        before_sha256=before_hashes,
        after_sha256={sid_: digest(text) for sid_, text in after.items()},
        model=model,
        prompt_version=prompt_version,
        confidence=confidence,
        uncertainties=uncertainties,
        provenance="reversible-text-diff-v1",
        sequence=next_sequence(state),
    )
    state.consolidation_runs.append(run)
    state.proposals.append(proposal)
    save_state(d, state)
    return proposal.id


def review_proposal(
    d, sid: int, proposal_id: str, accepted: bool, reviewer: str
) -> None:
    if not reviewer.strip():
        raise ValueError("CONSOLIDATION.REVIEWER")
    state = load_state(d, sid)
    proposal = next(
        (item for item in state.proposals if item.id == proposal_id), None
    )
    if not proposal:
        raise KeyError(proposal_id)
    if proposal.status != "proposed":
        raise ValueError("CONSOLIDATION.REVIEWED")
    proposal.status = "accepted" if accepted else "rejected"
    proposal.reviewed_by = reviewer
    save_state(d, state)


def render_proposal(
    d, sid: int, proposal_id: str, reviewer: str, revert: bool = False
) -> dict[str, str]:
    if not reviewer.strip():
        raise ValueError("CONSOLIDATION.REVIEWER")
    state = load_state(d, sid)
    proposal = next(
        (item for item in state.proposals if item.id == proposal_id), None
    )
    if not proposal or proposal.status != "accepted":
        raise ValueError("CONSOLIDATION.REVIEW")
    spans = {span.id: span for span in state.spans}
    expected = proposal.after_sha256 if revert else proposal.before_sha256
    result = {}
    for span_id, text_hash in expected.items():
        span = spans.get(span_id)
        if not span or digest(span.text) != text_hash:
            raise ValueError("CONSOLIDATION.STALE")
        operations = [
            operation
            for operation in proposal.operations
            if operation.span_id == span_id
        ]
        result[span_id] = apply_operations(span.text, operations, reverse=revert)
    return result
