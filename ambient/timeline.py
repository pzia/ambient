from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .config import SAMPLE_RATE
from .vad import SpeechSegment

SEGMENTATION_VERSION = 2
VAD_VERSION = "energy-v1"


class AudioReference(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    source: str
    clock_domain: str
    time_base: Literal["unix", "source-relative"]
    start_sample: int | None = Field(default=None, ge=0)
    end_sample: int | None = Field(default=None, ge=0)
    start_unix: float | None = None
    sample_rate: int = Field(default=SAMPLE_RATE, gt=0)
    pcm_samples: int = Field(ge=0)
    lead_in_samples: int = Field(default=0, ge=0)
    segmentation_version: int = Field(ge=1)
    vad_version: str
    frame_ms: int | None = Field(default=None, gt=0)
    forced_max_duration: bool = False
    leading_overlap_samples: int = Field(default=0, ge=0)
    trailing_overlap_samples: int = Field(default=0, ge=0)
    threshold_rms: float | None = Field(default=None, ge=0)
    legacy: bool = False
    legacy_start: float | None = None
    legacy_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_reference(self):
        if (
            self.start_sample is not None
            and self.end_sample is not None
            and self.end_sample <= self.start_sample
        ):
            raise ValueError("Invalid sample range")
        if self.segmentation_version >= SEGMENTATION_VERSION:
            if self.start_sample is None or self.end_sample is None:
                raise ValueError("Sample range required")
            if not self.clock_domain or self.frame_ms is None or self.threshold_rms is None:
                raise ValueError("Segmentation metadata required")
            if self.pcm_samples != (
                self.end_sample - self.start_sample + self.lead_in_samples
            ):
                raise ValueError("PCM and source ranges differ")
            if self.time_base == "unix" and self.start_unix is None:
                raise ValueError("Unix anchor required")
            if self.time_base == "source-relative" and self.start_unix is not None:
                raise ValueError("Relative reference cannot have a Unix anchor")
        return self

    @classmethod
    def from_segment(
        cls,
        segment: SpeechSegment,
        source: str,
        time_base: Literal["unix", "source-relative"],
        start_unix: float | None = None,
        clock_domain: str | None = None,
    ) -> AudioReference:
        return cls(
            source=source,
            clock_domain=clock_domain or segment.clock_domain,
            time_base=time_base,
            start_sample=segment.start_sample,
            end_sample=segment.end_sample,
            start_unix=start_unix,
            sample_rate=segment.sample_rate,
            pcm_samples=len(segment.pcm) // 2,
            lead_in_samples=segment.lead_in_samples,
            segmentation_version=SEGMENTATION_VERSION,
            vad_version=VAD_VERSION,
            frame_ms=segment.frame_ms,
            forced_max_duration=segment.forced_max_duration,
            leading_overlap_samples=(
                segment.leading_overlap_ms * segment.sample_rate // 1000
            ),
            trailing_overlap_samples=(
                segment.trailing_overlap_ms * segment.sample_rate // 1000
            ),
            threshold_rms=segment.threshold_rms,
        )


def legacy_reference(
    source: str | None, start: float | None, ms: int | None
) -> AudioReference:
    relative = source == "import"
    return AudioReference(
        source=source or "unknown",
        clock_domain="legacy-source-relative-v1" if relative else "legacy-unix-v1",
        time_base="source-relative" if relative else "unix",
        start_unix=None if relative else start,
        pcm_samples=(ms or 0) * (SAMPLE_RATE // 1000),
        segmentation_version=1,
        vad_version="legacy-unknown",
        legacy=True,
        legacy_start=start,
        legacy_ms=ms,
    )


def reference_key(aid: str) -> str:
    return "timeline:" + aid


def persist_reference(d, aid: str, reference: AudioReference) -> None:
    key = reference_key(aid)
    row = d.execute("select value from runtime where key=?", (key,)).fetchone()
    if row:
        if AudioReference.model_validate_json(row[0]) != reference:
            raise ValueError("SPOOL.CONFLICT")
        return
    d.execute(
        "insert into runtime(key,value) values(?,?)",
        (key, reference.model_dump_json()),
    )


def get_reference(d, aid: str) -> AudioReference:
    row = d.execute(
        "select value from runtime where key=?", (reference_key(aid),)
    ).fetchone()
    if row:
        return AudioReference.model_validate_json(row[0])
    asset = d.execute(
        "select source,start,ms from assets where id=?", (aid,)
    ).fetchone()
    if not asset:
        raise KeyError(aid)
    return legacy_reference(asset["source"], asset["start"], asset["ms"])


def migrate_legacy(d) -> None:
    for asset in d.execute("select id,source,start,ms from assets").fetchall():
        reference = legacy_reference(asset["source"], asset["start"], asset["ms"])
        d.execute(
            "insert or ignore into runtime(key,value) values(?,?)",
            (reference_key(asset["id"]), reference.model_dump_json()),
        )
