"""Conservative checks in the clip's local time base. Never synthesize text."""

import math
from dataclasses import dataclass

from .config import SAMPLE_RATE
from .vad import frame_rms

FRAME = SAMPLE_RATE // 25
MARGIN = 0.30  # approximate transducer word boundaries
MIN_GAP_FRAMES = 30  # 1.2 s of active frames outside the margins


@dataclass(frozen=True)
class Plan:
    beam: int
    noise: bool
    prefix: int = 0


# Whole-clip retries keep a single timeline and avoid splicing or duplicating words.
PLANS = (Plan(4, True), Plan(1, False), Plan(4, False, 8 * FRAME))


def adjust_times(events: list, prefix: int, samples: int) -> None:
    """Undo only retry padding. Stored events remain relative to the stored WAV."""
    for event in events:
        for field in ("words", "open", "tail"):
            for word in event.get(field, []):
                for key in ("start", "end"):
                    t = float(word[key])
                    if not math.isfinite(t):
                        raise ValueError
                    if prefix:
                        word[key] = max(0, min(samples, t * SAMPLE_RATE - prefix)) / SAMPLE_RATE
        if prefix and "at" in event:
            event["at"] = max(0, event["at"] - prefix / SAMPLE_RATE)


def anchors(events: list):
    """Time witnesses only. A partial must recur in consecutive snapshots."""
    last: dict[str, list[float]] = {}
    for e in events:
        if e["type"] == "commit":
            last.clear()
        if e["type"] != "partial":
            continue
        current: dict[str, list[float]] = {}
        for w in (*e["open"], *e.get("tail", [])):
            token = w["text"].casefold().strip(" .,!?…")
            end = w["end"]
            if token and any(abs(end - t) <= 0.16 for t in last.get(token, [])):
                yield end
            current.setdefault(token, []).append(end)
        last = current


def classify(pcm: bytes, lead: int, events: list, prior: list) -> str | None:
    """Only compare positions within this asset. Lead is not source audio."""
    origin = lead / SAMPLE_RATE
    size = FRAME * 2
    raw = pcm[lead * 2:]
    rms = [frame_rms(raw[i:i + size]) for i in range(0, len(raw), size)]
    active = [((i + 0.5) / 25, level) for i, level in enumerate(rms) if level >= 180]
    spans = sorted(
        (w["start"] - origin, w["end"] - origin)
        for e in events if e["type"] == "commit"
        for w in e["words"] if w["text"].strip()
    )
    witnesses = set(anchors(events))
    for previous in prior:
        witnesses.update(anchors(previous))
        witnesses.update(w["end"] for e in previous if e["type"] == "commit"
                         for w in e["words"] if w["text"].strip())
    if not spans:
        if witnesses or any(e["type"] == "partial" and (e["open"] or e.get("tail")) for e in events):
            return "TINY.EMPTY_TRANSCRIPT"
        if len(active) >= 30 and min(rms) >= 0.9 * max(rms):
            return "TINY.STATIONARY_SIGNAL"
        return "TINY.EMPTY_TRANSCRIPT" if len(active) >= 3 else None

    # A shorter retry cannot silently lose a previously supported region.
    for t in witnesses:
        if origin <= t <= len(pcm) / (2 * SAMPLE_RATE) and not any(
            a - MARGIN <= t - origin <= b + MARGIN for a, b in spans
        ):
            return "TINY.INCOMPLETE_TRANSCRIPT"

    # Count voiced frames per gap, not seconds of wall time (including pauses).
    left = 0.0
    for start, end in [*spans, (math.inf, math.inf)]:
        if start - MARGIN > left:
            levels = [level for t, level in active if left <= t < start - MARGIN]
            if len(levels) >= MIN_GAP_FRAMES:
                if min(levels) >= 0.9 * max(levels):
                    return "TINY.STATIONARY_SIGNAL"
                return "TINY.INCOMPLETE_TRANSCRIPT"
        left = max(left, end + MARGIN)
    return None
