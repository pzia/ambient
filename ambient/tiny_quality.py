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


# Every pass covers the complete WAV. Only the final retry can reset at pauses.
PLANS = (Plan(4, True), Plan(1, False), Plan(4, False, 8 * FRAME))


def sections(pcm: bytes, lead: int) -> list[tuple[int, int]]:
    """Partition the last pass at real pauses. No overlap, no discarded samples."""
    end = len(pcm) // 2
    cuts = [0]
    last = None
    for pos in range(lead, end, FRAME):
        if frame_rms(pcm[2 * pos:2 * (pos + FRAME)]) < 180:
            continue
        if last is not None and pos - last >= 8 * FRAME:
            middle = (last + pos) // 2
            if middle - max(cuts[-1], lead) >= 4 * SAMPLE_RATE:
                cuts.append(middle)
        last = pos + FRAME
    return list(zip(cuts, [*cuts[1:], end], strict=True))


def adjust_times(events: list, prefix: int, samples: int, offset: int = 0) -> None:
    """Map each independent decode back onto the stored WAV timeline."""
    def corrected(value):
        t = float(value)
        if not math.isfinite(t):
            raise ValueError
        if not prefix and not offset:
            return t
        return (offset + max(0, min(samples, t * SAMPLE_RATE - prefix))) / SAMPLE_RATE

    for event in events:
        for field in ("words", "open", "tail"):
            for word in event.get(field, []):
                for key in ("start", "end"):
                    word[key] = corrected(word[key])
        if "at" in event:
            event["at"] = corrected(event["at"])


def anchors(events: list):
    """Time witnesses only. A partial must recur in consecutive snapshots."""
    last: dict[str, list[float]] = {}
    for e in events:
        if e["type"] in ("commit", "tiny_section"):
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
        local = t - origin
        if local < 0 or any(a - 0.5 <= local <= b + 0.5 for a, b in spans):
            continue
        # A stale timestamp in silence is not evidence of missing speech.
        if sum(abs(at - local) <= 0.24 for at, _ in active) >= 3:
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
