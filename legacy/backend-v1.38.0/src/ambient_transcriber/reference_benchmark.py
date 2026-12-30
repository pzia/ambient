from __future__ import annotations

import itertools
import json
import math
import os
import sys
import time
import statistics
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .media import clip_wav_seconds
from .config import AppConfig
from .diarization import create_diarization_backend, normalized_diarization_backend_id
from .stt_comparison import compare_stt_models, configured_stt_targets
from .util import now_iso

DIA_REPO = "ggfox00000/dia-summre-test"
STT_REPO = "ggfox00000/stt-summre-fr-test"  # legacy fallback source
MINUTES_REPO = "linagora/SUMM-RE_minutes"
DATASET_CONFIG = "default"
DATASET_SPLIT = "test"
MINUTES_SPLITS = ("test", "dev", "train")

ProgressFn = Callable[[str], None]


def _progress_default(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _require_hf() -> tuple[Any, Any]:
    try:
        from huggingface_hub import hf_hub_download, snapshot_download
    except Exception as exc:  # pragma: no cover - depends on runtime extras
        raise RuntimeError(
            "huggingface_hub est requis. Lancez cette commande avec le Python/venv Ambient "
            "ayant faster-whisper installé, ou exécutez `ambient-transcriber stt-whisper-install`."
        ) from exc
    return hf_hub_download, snapshot_download


def _parse_rttm(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = raw.split()
        if len(parts) < 8 or parts[0] != "SPEAKER":
            continue
        try:
            start = float(parts[3])
            duration = float(parts[4])
        except ValueError:
            continue
        if duration <= 0:
            continue
        rows.append({
            "file_id": parts[1],
            "start": start,
            "end": start + duration,
            "speaker": parts[7],
        })
    return rows


def _interval_overlap(a: float, b: float, c: float, d: float) -> float:
    return max(0.0, min(b, d) - max(a, c))


def _window_stats(segments: list[dict[str, Any]], start: float, duration: float) -> dict[str, Any]:
    end = start + duration
    speakers = sorted({str(x["speaker"]) for x in segments})
    speech = {speaker: 0.0 for speaker in speakers}
    clipped: list[tuple[float, float, str]] = []
    for seg in segments:
        a = max(float(seg["start"]), start)
        b = min(float(seg["end"]), end)
        if b <= a:
            continue
        speaker = str(seg["speaker"])
        speech[speaker] += b - a
        clipped.append((a, b, speaker))

    boundaries = {start, end}
    for a, b, _ in clipped:
        boundaries.add(a)
        boundaries.add(b)
    ordered = sorted(boundaries)
    union = 0.0
    overlap = 0.0
    for a, b in zip(ordered, ordered[1:]):
        if b <= a:
            continue
        mid = (a + b) / 2.0
        active = sum(1 for sa, sb, _ in clipped if sa <= mid < sb)
        if active >= 1:
            union += b - a
        if active >= 2:
            overlap += b - a

    present = {k: v for k, v in speech.items() if v > 0}
    min_speech = min(present.values()) if present else 0.0
    max_speech = max(present.values()) if present else 0.0
    return {
        "speech_seconds_by_speaker": {k: round(v, 3) for k, v in speech.items()},
        "speaker_count": len(present),
        "speech_union_seconds": round(union, 3),
        "overlap_seconds": round(overlap, 3),
        "overlap_ratio": round(overlap / duration, 6) if duration else 0.0,
        "silence_seconds": round(max(0.0, duration - union), 3),
        "min_speaker_seconds": round(min_speech, 3),
        "balance": round(min_speech / max_speech, 6) if max_speech > 0 else 0.0,
    }


def _candidate_score(stats: dict[str, Any], *, selection: str, max_overlap_ratio: float) -> tuple[Any, ...]:
    minimum = float(stats["min_speaker_seconds"])
    union = float(stats["speech_union_seconds"])
    overlap = float(stats["overlap_seconds"])
    overlap_ratio = float(stats["overlap_ratio"])
    balance = float(stats["balance"])
    if selection == "diarization":
        # Stress test: favorise une forte présence des locuteurs, même avec recouvrement.
        return (minimum, balance, union, overlap)
    # Benchmark ASR + DIA équilibré: tous parlent, mais le chevauchement excessif est pénalisé.
    acceptable_overlap = 1 if overlap_ratio <= max_overlap_ratio else 0
    return (acceptable_overlap, min(minimum, 4.0), -overlap, union, balance)


def select_reference_window(
    rttm_dir: Path,
    *,
    duration: float = 30.0,
    speakers: int = 4,
    step: float = 0.5,
    min_speaker_seconds: float = 1.0,
    selection: str = "balanced",
    max_overlap_ratio: float = 0.20,
    meeting: str | None = None,
    start: float | None = None,
) -> dict[str, Any]:
    if duration <= 0:
        raise ValueError("duration_must_be_positive")
    if speakers <= 0:
        raise ValueError("speakers_must_be_positive")
    if step <= 0:
        raise ValueError("step_must_be_positive")
    if selection not in {"balanced", "diarization"}:
        raise ValueError("selection_must_be_balanced_or_diarization")

    files = sorted(rttm_dir.glob("*.rttm"))
    if meeting:
        files = [p for p in files if p.stem == meeting]
        if not files:
            raise ValueError(f"meeting_not_found:{meeting}")
    if not files:
        raise ValueError("no_rttm_files")

    best: dict[str, Any] | None = None
    for path in files:
        segments = _parse_rttm(path)
        meeting_speakers = sorted({str(x["speaker"]) for x in segments})
        if len(meeting_speakers) != speakers:
            continue
        if not segments:
            continue
        max_end = max(float(x["end"]) for x in segments)
        starts: list[float]
        if start is not None:
            starts = [float(start)]
        else:
            starts = []
            cursor = 0.0
            while cursor + duration <= max_end + 1e-9:
                starts.append(cursor)
                cursor += step
        for window_start in starts:
            if window_start < 0 or window_start + duration > max_end + 1e-6:
                continue
            stats = _window_stats(segments, window_start, duration)
            if int(stats["speaker_count"]) != speakers:
                continue
            if float(stats["min_speaker_seconds"]) < min_speaker_seconds:
                continue
            score = _candidate_score(stats, selection=selection, max_overlap_ratio=max_overlap_ratio)
            item = {
                "meeting_id": path.stem,
                "start": round(window_start, 3),
                "end": round(window_start + duration, 3),
                "duration": duration,
                "speakers": meeting_speakers,
                "stats": stats,
                "score": score,
                "source_rttm": str(path),
            }
            if best is None or item["score"] > best["score"]:
                best = item
    if best is None:
        raise ValueError("no_matching_reference_window")
    best = dict(best)
    best.pop("score", None)
    return best



def _write_clipped_rttm(src: Path, dst: Path, start_s: float, duration_s: float) -> list[dict[str, Any]]:
    end_s = start_s + duration_s
    output: list[dict[str, Any]] = []
    for seg in _parse_rttm(src):
        a = max(float(seg["start"]), start_s)
        b = min(float(seg["end"]), end_s)
        if b <= a:
            continue
        output.append({"start": a - start_s, "end": b - start_s, "speaker": str(seg["speaker"])})
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("w", encoding="utf-8") as handle:
        for row in output:
            handle.write(
                f"SPEAKER reference 1 {row['start']:.3f} {row['end'] - row['start']:.3f} "
                f"<NA> <NA> {row['speaker']} <NA> <NA>\n"
            )
    return output


def _http_json(url: str, *, timeout: int = 90, retries: int = 3) -> dict[str, Any]:
    headers = {"User-Agent": "ambient-transcriber-reference-benchmark/1.0"}
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    last: Exception | None = None
    for attempt in range(max(1, retries)):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return json.load(response)
        except Exception as exc:  # pragma: no cover - network dependent
            last = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Échec Dataset Viewer Hugging Face: {last}")


def _meeting_row_from_viewer_rows(meeting_id: str, split: str) -> dict[str, Any] | None:
    """Fallback scan for one meeting through Dataset Viewer /rows.

    The SUMM-RE_minutes companion dataset is tiny (one row per meeting), so a paginated
    scan is cheap and materially more robust than depending exclusively on /filter, whose
    indexing backend can return transient HTTP 500 errors while ordinary row access still
    works.
    """
    offset = 0
    page_size = 100
    while True:
        params = urllib.parse.urlencode({
            "dataset": MINUTES_REPO,
            "config": DATASET_CONFIG,
            "split": split,
            "offset": offset,
            "length": page_size,
        })
        payload = _http_json(
            f"https://datasets-server.huggingface.co/rows?{params}",
            timeout=45,
            retries=2,
        )
        items = payload.get("rows") or []
        for item in items:
            row = item.get("row") if isinstance(item, dict) else None
            if isinstance(row, dict) and str(row.get("meeting_id") or "") == meeting_id:
                return row

        # /rows advertises num_rows_total. Keep a length-based fallback for compatibility
        # with older Dataset Viewer responses and stop safely on an empty/short page.
        total = payload.get("num_rows_total")
        offset += len(items)
        if not items or len(items) < page_size:
            return None
        try:
            if total is not None and offset >= int(total):
                return None
        except (TypeError, ValueError):
            pass


def fetch_meeting_minutes_row(meeting_id: str) -> tuple[dict[str, Any], str]:
    """Fetch one text-only SUMM-RE meeting row without touching the 12.7 GB audio parquet mirror.

    Prefer the Dataset Viewer /filter endpoint, then transparently fall back to a paginated
    /rows scan when the filter index is temporarily unavailable (notably HTTP 500).
    SUMM-RE_minutes is small enough that this fallback remains cheap.
    """
    escaped = meeting_id.replace("'", "''")
    where = f'"meeting_id"=\'{escaped}\''
    last_error: Exception | None = None

    for split in MINUTES_SPLITS:
        params = urllib.parse.urlencode({
            "dataset": MINUTES_REPO,
            "config": DATASET_CONFIG,
            "split": split,
            "where": where,
            "offset": 0,
            "length": 2,
        })
        try:
            payload = _http_json(
                f"https://datasets-server.huggingface.co/filter?{params}",
                timeout=30,
                retries=2,
            )
            for item in payload.get("rows") or []:
                row = item.get("row") if isinstance(item, dict) else None
                if isinstance(row, dict) and str(row.get("meeting_id") or "") == meeting_id:
                    return row, split
        except Exception as exc:  # pragma: no cover - network dependent
            last_error = exc

        # /filter and /rows are served by different Dataset Viewer paths. In practice the
        # filter index can fail independently, so do not abort the benchmark on that outage.
        try:
            row = _meeting_row_from_viewer_rows(meeting_id, split)
        except Exception as exc:  # pragma: no cover - network dependent
            last_error = exc
            continue
        if row is not None:
            return row, split

    suffix = f": {last_error}" if last_error is not None else ""
    raise RuntimeError(f"Référence textuelle SUMM-RE_minutes introuvable pour {meeting_id}{suffix}")


def build_minutes_reference(row: dict[str, Any], *, start_s: float, duration_s: float) -> dict[str, Any]:
    """Build the 30 s WER reference from SUMM-RE_minutes segment-aligned transcripts."""
    end_s = start_s + duration_s
    payload = row.get("transcript_json")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise RuntimeError("transcript_json SUMM-RE_minutes invalide") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("transcript_json SUMM-RE_minutes absent")

    selected: list[dict[str, Any]] = []
    for segment in payload.get("segments") or []:
        if not isinstance(segment, dict):
            continue
        try:
            seg_start = float(segment.get("start"))
            seg_end = float(segment.get("end"))
        except (TypeError, ValueError):
            continue
        if seg_end <= seg_start:
            continue
        midpoint = (seg_start + seg_end) / 2.0
        # Segment-level source: midpoint keeps boundary inclusion deterministic and
        # avoids importing most of a segment lying outside the selected 30 s clip.
        if not (start_s <= midpoint < end_s):
            continue
        transcript = str(segment.get("transcript") or "").strip()
        if not transcript:
            continue
        selected.append({
            "start": max(0.0, seg_start - start_s),
            "end": min(duration_s, seg_end - start_s),
            "speaker": str(segment.get("spk_id") or segment.get("speaker_id") or "unknown"),
            "transcript": transcript,
        })

    selected.sort(key=lambda x: (float(x["start"]), float(x["end"]), str(x["speaker"])))
    text = " ".join(str(x["transcript"]) for x in selected).strip()
    speakers = sorted({str(x["speaker"]) for x in selected if x.get("speaker")})
    return {
        "text": text,
        "words": [],
        "segments": selected,
        "speakers": speakers,
        "word_count": len(text.split()),
        "reference_granularity": "segment",
        "note": (
            "Référence textuelle issue de SUMM-RE_minutes, alignée au segment. "
            "Les segments de bord sont sélectionnés par leur midpoint. En présence de chevauchement, "
            "l'ordre de segments simultanés reste intrinsèquement ambigu pour un WER linéaire."
        ),
    }


def fetch_meeting_reference_rows(meeting_id: str) -> list[dict[str, Any]]:
    """Legacy full STT-viewer accessor kept for compatibility/tests.

    The integrated benchmark no longer calls it because that dataset's viewer is too large.
    """
    params = urllib.parse.urlencode({
        "dataset": STT_REPO,
        "config": DATASET_CONFIG,
        "split": DATASET_SPLIT,
        "query": meeting_id,
        "offset": 0,
        "length": 20,
    })
    payload = _http_json(f"https://datasets-server.huggingface.co/search?{params}", timeout=15, retries=1)
    rows: list[dict[str, Any]] = []
    for item in payload.get("rows") or []:
        row = item.get("row") if isinstance(item, dict) else None
        if isinstance(row, dict) and str(row.get("meeting_id") or "") == meeting_id:
            rows.append(row)
    if not rows:
        raise RuntimeError(f"Référence textuelle introuvable pour {meeting_id}")
    return rows

def build_text_reference(rows: list[dict[str, Any]], *, start_s: float, duration_s: float) -> dict[str, Any]:
    end_s = start_s + duration_s
    words: list[dict[str, Any]] = []
    selected_segments: list[dict[str, Any]] = []
    for row in rows:
        speaker = str(row.get("speaker_id") or "unknown")
        for segment in row.get("segments") or []:
            if not isinstance(segment, dict):
                continue
            try:
                seg_start = float(segment.get("start"))
                seg_end = float(segment.get("end"))
            except (TypeError, ValueError):
                continue
            if seg_end <= start_s or seg_start >= end_s:
                continue
            chosen: list[dict[str, Any]] = []
            for word in segment.get("words") or []:
                if not isinstance(word, dict):
                    continue
                try:
                    ws = float(word.get("start"))
                    we = float(word.get("end"))
                except (TypeError, ValueError):
                    continue
                midpoint = (ws + we) / 2.0
                if not (start_s <= midpoint < end_s):
                    continue
                text = str(word.get("word") or "").strip()
                if not text:
                    continue
                item = {
                    "start": max(0.0, ws - start_s),
                    "end": min(duration_s, we - start_s),
                    "speaker": speaker,
                    "word": text,
                }
                words.append(item)
                chosen.append(item)
            if chosen:
                selected_segments.append({
                    "start": max(0.0, seg_start - start_s),
                    "end": min(duration_s, seg_end - start_s),
                    "speaker": speaker,
                    "transcript": str(segment.get("transcript") or "").strip(),
                    "words": chosen,
                })

    words.sort(key=lambda x: (float(x["start"]), float(x["end"]), str(x["speaker"])))
    selected_segments.sort(key=lambda x: (float(x["start"]), float(x["end"]), str(x["speaker"])))
    text = " ".join(str(x["word"]) for x in words).strip()
    if not text:
        # Rare fallback si le viewer ne livre pas les words.
        fallback = [x["transcript"] for x in selected_segments if x.get("transcript")]
        text = " ".join(fallback).strip()
    speakers = sorted({str(x["speaker"]) for x in words})
    return {
        "text": text,
        "words": words,
        "segments": selected_segments,
        "speakers": speakers,
        "word_count": len(words),
        "note": (
            "La référence WER linéaire fusionne les mots de tous les locuteurs par timestamp. "
            "En présence de chevauchement, l'ordre de mots simultanés est intrinsèquement ambigu."
        ),
    }


def _speaker_mapping(reference: list[dict[str, Any]], hypothesis: list[dict[str, Any]], *, frame_s: float = 0.01) -> dict[str, str]:
    ref_labels = sorted({str(x.get("speaker") or "") for x in reference if str(x.get("speaker") or "")})
    hyp_labels = sorted({str(x.get("speaker") or "") for x in hypothesis if str(x.get("speaker") or "")})
    if not ref_labels or not hyp_labels:
        return {}
    duration = max(
        [float(x.get("end") or 0.0) for x in reference + hypothesis] or [0.0]
    )
    frames = max(1, math.ceil(duration / frame_s))
    overlap: dict[tuple[str, str], int] = {(r, h): 0 for r in ref_labels for h in hyp_labels}
    for idx in range(frames):
        t = (idx + 0.5) * frame_s
        rs = {str(x["speaker"]) for x in reference if float(x["start"]) <= t < float(x["end"])}
        hs = {str(x["speaker"]) for x in hypothesis if float(x["start"]) <= t < float(x["end"])}
        for r in rs:
            for h in hs:
                if (r, h) in overlap:
                    overlap[(r, h)] += 1

    best_score = -1
    best: dict[str, str] = {}
    # Bench SUMM-RE is 4 speakers. Exhaustif remains cheap for normal diarizers.
    if len(hyp_labels) <= len(ref_labels) and len(ref_labels) <= 8:
        for refs in itertools.permutations(ref_labels, len(hyp_labels)):
            mapping = dict(zip(hyp_labels, refs))
            score = sum(overlap[(r, h)] for h, r in mapping.items())
            if score > best_score:
                best_score, best = score, mapping
    elif len(ref_labels) < len(hyp_labels) and len(hyp_labels) <= 8:
        for hyps in itertools.permutations(hyp_labels, len(ref_labels)):
            mapping = {h: r for h, r in zip(hyps, ref_labels)}
            score = sum(overlap[(r, h)] for h, r in mapping.items())
            if score > best_score:
                best_score, best = score, mapping
    else:
        remaining_refs = set(ref_labels)
        for h in hyp_labels:
            if not remaining_refs:
                break
            r = max(remaining_refs, key=lambda ref: overlap.get((ref, h), 0))
            best[h] = r
            remaining_refs.remove(r)
    return best


def approximate_diarization_metrics(
    reference: list[dict[str, Any]],
    hypothesis: list[dict[str, Any]],
    *,
    duration_s: float,
    frame_s: float = 0.01,
) -> dict[str, Any]:
    mapping = _speaker_mapping(reference, hypothesis, frame_s=frame_s)
    frames = max(1, math.ceil(duration_s / frame_s))
    miss = false_alarm = confusion = ref_total = 0
    for idx in range(frames):
        t = (idx + 0.5) * frame_s
        ref = {str(x["speaker"]) for x in reference if float(x["start"]) <= t < float(x["end"])}
        hyp_raw = {str(x["speaker"]) for x in hypothesis if float(x["start"]) <= t < float(x["end"])}
        hyp = {mapping.get(h, f"__extra__:{h}") for h in hyp_raw}
        ref_total += len(ref)
        miss += max(0, len(ref) - len(hyp))
        false_alarm += max(0, len(hyp) - len(ref))
        confusion += max(0, min(len(ref), len(hyp)) - len(ref & hyp))
    denominator = ref_total or 1
    return {
        "metric": "frame_der_approx_no_collar",
        "frame_seconds": frame_s,
        "speaker_mapping": mapping,
        "reference_speaker_count": len({str(x.get("speaker")) for x in reference if x.get("speaker")}),
        "hypothesis_speaker_count": len({str(x.get("speaker")) for x in hypothesis if x.get("speaker")}),
        "miss_rate": miss / denominator,
        "false_alarm_rate": false_alarm / denominator,
        "confusion_rate": confusion / denominator,
        "der_approx": (miss + false_alarm + confusion) / denominator,
        "note": "Approximation frame-based interne, sans collar; ne remplace pas un DER md-eval/pyannote officiel.",
    }




def select_reference_windows(
    rttm_dir: Path,
    *,
    count: int,
    duration: float = 30.0,
    speakers: int = 4,
    step: float = 0.5,
    min_speaker_seconds: float = 1.0,
    selection: str = "balanced",
    max_overlap_ratio: float = 0.20,
    meeting: str | None = None,
) -> list[dict[str, Any]]:
    """Sélectionne plusieurs fenêtres de référence, diversifiées par réunion si possible."""
    count = max(1, int(count))
    files = sorted(rttm_dir.glob("*.rttm"))
    if meeting:
        files = [p for p in files if p.stem == meeting]
        if not files:
            raise ValueError(f"meeting_not_found:{meeting}")
    candidates: list[dict[str, Any]] = []
    for path in files:
        segments = _parse_rttm(path)
        if len({str(x["speaker"]) for x in segments}) != speakers or not segments:
            continue
        max_end = max(float(x["end"]) for x in segments)
        local: list[dict[str, Any]] = []
        cursor = 0.0
        while cursor + duration <= max_end + 1e-9:
            stats = _window_stats(segments, cursor, duration)
            if int(stats["speaker_count"]) == speakers and float(stats["min_speaker_seconds"]) >= min_speaker_seconds:
                local.append({
                    "meeting_id": path.stem, "start": round(cursor,3), "end": round(cursor+duration,3),
                    "duration": duration, "speakers": sorted({str(x["speaker"]) for x in segments}),
                    "stats": stats, "score": _candidate_score(stats, selection=selection, max_overlap_ratio=max_overlap_ratio),
                    "source_rttm": str(path),
                })
            cursor += step
        local.sort(key=lambda x: x["score"], reverse=True)
        if meeting:
            # Pour une réunion imposée, retenir plusieurs fenêtres non chevauchantes.
            picked: list[dict[str, Any]] = []
            for item in local:
                if all(float(item["end"]) <= float(p["start"]) or float(item["start"]) >= float(p["end"]) for p in picked):
                    picked.append(item)
                    if len(picked) >= count:
                        break
            candidates.extend(picked)
        elif local:
            # Diversité par défaut : au plus une fenêtre par réunion.
            candidates.append(local[0])
    candidates.sort(key=lambda x: x["score"], reverse=True)
    out=[]
    for item in candidates[:count]:
        row=dict(item); row.pop("score",None); out.append(row)
    if len(out) < count:
        raise ValueError(f"not_enough_reference_windows:{len(out)}/{count}")
    return out


def _aggregate_reference_benchmarks(samples: list[dict[str, Any]]) -> dict[str, Any]:
    by_target: dict[str, list[dict[str, Any]]] = {}
    dia_rows: list[dict[str, Any]] = []
    for sample in samples:
        for row in ((sample.get("stt") or {}).get("results") or []):
            if isinstance(row, dict) and row.get("state") == "completed":
                by_target.setdefault(str(row.get("id")), []).append(row)
        dia = sample.get("diarization") or {}
        if dia.get("state") == "completed" and isinstance(dia.get("metrics"), dict):
            dia_rows.append(dia)
    stt=[]
    for target, rows in sorted(by_target.items()):
        def med(key: str):
            vals=[float(r[key]) for r in rows if isinstance(r.get(key),(int,float))]
            return statistics.median(vals) if vals else None
        stt.append({
            "id": target, "samples_completed": len(rows),
            "wer_median": med("wer"), "cer_median": med("cer"), "rtf_median": med("rtf"),
            "latency_ms_median": med("latency_ms"),
            "wer_min": min([float(r["wer"]) for r in rows if isinstance(r.get("wer"),(int,float))], default=None),
            "wer_max": max([float(r["wer"]) for r in rows if isinstance(r.get("wer"),(int,float))], default=None),
        })
    dia_der=[float((d.get("metrics") or {}).get("der_approx")) for d in dia_rows if isinstance((d.get("metrics") or {}).get("der_approx"),(int,float))]
    return {
        "sample_count": len(samples),
        "stt": stt,
        "diarization": {
            "samples_completed": len(dia_rows),
            "der_approx_median": statistics.median(dia_der) if dia_der else None,
            "der_approx_min": min(dia_der) if dia_der else None,
            "der_approx_max": max(dia_der) if dia_der else None,
        },
    }


def run_reference_benchmark_suite(
    cfg: AppConfig,
    *,
    work_dir: Path,
    samples: int,
    output_json: Path | None = None,
    duration: float = 30.0,
    speakers: int = 4,
    step: float = 0.5,
    min_speaker_seconds: float = 1.0,
    selection: str = "balanced",
    max_overlap_ratio: float = 0.20,
    meeting: str | None = None,
    repetitions: int = 1,
    warmup: bool = False,
    target_ids: list[str] | None = None,
    progress: ProgressFn | None = None,
) -> dict[str, Any]:
    progress = progress or _progress_default
    samples=max(1,int(samples))
    if samples == 1:
        return run_reference_benchmark(cfg, work_dir=work_dir, output_json=output_json, duration=duration,
            speakers=speakers, step=step, min_speaker_seconds=min_speaker_seconds, selection=selection,
            max_overlap_ratio=max_overlap_ratio, meeting=meeting, repetitions=repetitions, warmup=warmup, target_ids=target_ids, progress=progress)
    if output_json is None:
        output_json = work_dir / "benchmark-suite.json"
    _, snapshot_download = _require_hf()
    progress(f"[suite] Sélection de {samples} fenêtres SUMM-RE…")
    root=Path(snapshot_download(repo_id=DIA_REPO, repo_type="dataset", allow_patterns=["summre-B/rttm/*.rttm"]))
    picks=select_reference_windows(root / "summre-B" / "rttm", count=samples, duration=duration, speakers=speakers,
        step=step, min_speaker_seconds=min_speaker_seconds, selection=selection, max_overlap_ratio=max_overlap_ratio, meeting=meeting)
    reports=[]
    for idx,pick in enumerate(picks, start=1):
        sample_dir=work_dir / f"sample-{idx:02d}-{pick['meeting_id']}"
        progress(f"[suite {idx}/{samples}] {pick['meeting_id']} @ {float(pick['start']):.1f}s")
        reports.append(run_reference_benchmark(cfg, work_dir=sample_dir, duration=duration, speakers=speakers,
            meeting=str(pick["meeting_id"]), start=float(pick["start"]), selection=selection,
            repetitions=repetitions, warmup=warmup, target_ids=target_ids, progress=progress))
    payload={
        "schema":"ambient.reference-benchmark-suite.v1", "created_at":now_iso(),
        "sample_count":len(reports), "selection_mode":selection,
        "samples":[{"meeting_id":r["sample"]["meeting_id"],"start_seconds":r["sample"]["start_seconds"],"report":r} for r in reports],
        "aggregate":_aggregate_reference_benchmarks(reports), "output_json":str(output_json.expanduser().resolve()),
    }
    output_json=output_json.expanduser().resolve(); output_json.parent.mkdir(parents=True,exist_ok=True)
    output_json.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return payload


def format_reference_benchmark_suite_summary(payload: dict[str, Any]) -> str:
    agg=payload.get("aggregate") or {}
    lines=["=== Ambient Reference Benchmark Suite ===", f"Échantillons: {payload.get('sample_count',0)}", "", "STT (médianes):"]
    for row in agg.get("stt") or []:
        wer=row.get("wer_median"); cer=row.get("cer_median"); rtf=row.get("rtf_median")
        lines.append(f"  {row.get('id')}: WER={wer*100:.1f}% CER={cer*100:.1f}% RTF={rtf:.3f}" if all(isinstance(x,(int,float)) for x in (wer,cer,rtf)) else f"  {row.get('id')}")
    d=(agg.get("diarization") or {}).get("der_approx_median")
    if isinstance(d,(int,float)): lines.extend(["",f"Diarisation DER~ médian: {d*100:.1f}%"])
    lines.append(f"JSON: {payload.get('output_json')}")
    return "\n".join(lines)

def format_reference_benchmark_summary(payload: dict[str, Any]) -> str:
    lines: list[str] = []
    sample = payload.get("sample") or {}
    ref = payload.get("reference") or {}
    lines.append("=== Ambient Reference Benchmark ===")
    lines.append(
        f"Extrait: {sample.get('meeting_id')}  {sample.get('start_seconds', 0):.1f}s -> "
        f"{sample.get('end_seconds', 0):.1f}s  ({sample.get('duration_seconds', 0):.1f}s)"
    )
    lines.append(
        f"Référence: {ref.get('word_count', 0)} mots, {len(ref.get('speakers') or [])} locuteurs"
    )
    lines.append("")
    lines.append("STT:")
    results = [x for x in ((payload.get("stt") or {}).get("results") or []) if isinstance(x, dict)]
    completed = [x for x in results if x.get("state") == "completed"]
    completed.sort(key=lambda x: (float(x.get("wer") if x.get("wer") is not None else 999), float(x.get("rtf") if x.get("rtf") is not None else 999)))
    if completed:
        for row in completed:
            wer = row.get("wer")
            cer = row.get("cer")
            rtf = row.get("rtf")
            latency = row.get("latency_ms")
            lines.append(
                f"  {row.get('id')}: WER={wer*100:.1f}%  CER={cer*100:.1f}%  "
                f"RTF={rtf:.3f}  temps={latency/1000:.2f}s"
                if isinstance(wer, (int, float)) and isinstance(cer, (int, float)) and isinstance(rtf, (int, float)) and isinstance(latency, (int, float))
                else f"  {row.get('id')}: terminé"
            )
    else:
        lines.append("  Aucun modèle terminé")
    failed = [x for x in results if x.get("state") != "completed"]
    for row in failed:
        lines.append(f"  ECHEC {row.get('id')}: {row.get('error')}")

    lines.append("")
    dia = payload.get("diarization") or {}
    if dia.get("state") == "completed":
        metrics = dia.get("metrics") or {}
        lines.append(
            f"Diarisation: {dia.get('backend')}  ref={metrics.get('reference_speaker_count')} "
            f"détectés={metrics.get('hypothesis_speaker_count')}  DER~={float(metrics.get('der_approx') or 0)*100:.1f}%"
        )
    elif dia.get("state") == "disabled":
        lines.append("Diarisation: désactivée dans la configuration")
    else:
        lines.append(f"Diarisation: ECHEC - {dia.get('error')}")
    lines.append("")
    lines.append(f"JSON: {payload.get('output_json')}")
    return "\n".join(lines)


def run_reference_benchmark(
    cfg: AppConfig,
    *,
    work_dir: Path,
    output_json: Path | None = None,
    duration: float = 30.0,
    speakers: int = 4,
    step: float = 0.5,
    min_speaker_seconds: float = 1.0,
    selection: str = "balanced",
    max_overlap_ratio: float = 0.20,
    meeting: str | None = None,
    start: float | None = None,
    repetitions: int = 1,
    warmup: bool = False,
    target_ids: list[str] | None = None,
    progress: ProgressFn | None = None,
) -> dict[str, Any]:
    progress = progress or _progress_default
    work_dir = work_dir.expanduser().resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    output_json = (output_json or (work_dir / "benchmark.json")).expanduser().resolve()

    hf_hub_download, snapshot_download = _require_hf()

    progress("[1/6] Recherche des RTTM SUMM-RE (cache Hugging Face)…")
    root = Path(snapshot_download(
        repo_id=DIA_REPO,
        repo_type="dataset",
        allow_patterns=["summre-B/rttm/*.rttm"],
    ))
    rttm_dir = root / "summre-B" / "rttm"
    selection_payload = select_reference_window(
        rttm_dir,
        duration=duration,
        speakers=speakers,
        step=step,
        min_speaker_seconds=min_speaker_seconds,
        selection=selection,
        max_overlap_ratio=max_overlap_ratio,
        meeting=meeting,
        start=start,
    )
    meeting_id = str(selection_payload["meeting_id"])
    start_s = float(selection_payload["start"])
    progress(
        f"      sélection: {meeting_id} @ {start_s:.1f}s, {speakers} locuteurs, "
        f"overlap={float(selection_payload['stats']['overlap_ratio'])*100:.1f}%"
    )

    progress("[2/6] Téléchargement du mix audio sélectionné et découpe 30 s…")
    source_audio = Path(hf_hub_download(
        repo_id=DIA_REPO,
        repo_type="dataset",
        filename=f"summre-B/audio/{meeting_id}.wav",
    ))
    audio_path = work_dir / "sample.wav"
    audio_meta = clip_wav_seconds(source_audio, audio_path, start_s, duration)
    source_rttm = Path(str(selection_payload["source_rttm"]))
    reference_rttm_path = work_dir / "reference.rttm"
    reference_dia = _write_clipped_rttm(source_rttm, reference_rttm_path, start_s, duration)

    progress("[3/6] Récupération de la transcription humaine alignée (SUMM-RE_minutes)…")
    minutes_row, minutes_split = fetch_meeting_minutes_row(meeting_id)
    reference = build_minutes_reference(minutes_row, start_s=start_s, duration_s=duration)
    reference["source_dataset"] = MINUTES_REPO
    reference["source_split"] = minutes_split
    if not reference["text"]:
        raise RuntimeError("Référence textuelle vide pour la fenêtre sélectionnée")
    reference_txt_path = work_dir / "reference.txt"
    reference_txt_path.write_text(str(reference["text"]).strip() + "\n", encoding="utf-8")
    reference_json_path = work_dir / "reference.json"
    reference_json_path.write_text(json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    progress(f"      référence: {reference['word_count']} mots / {len(reference['speakers'])} locuteurs")

    targets = configured_stt_targets(cfg)
    if target_ids:
        wanted = list(dict.fromkeys(str(x) for x in target_ids if str(x).strip()))
        by_id = {str(x.get("id")): x for x in targets}
        missing = [x for x in wanted if x not in by_id]
        if missing:
            raise ValueError("unknown_stt_target:" + ",".join(missing))
        targets = [by_id[x] for x in wanted]
    selected_target_ids = [str(x.get("id")) for x in targets]
    progress(f"[4/6] Comparaison STT: {len(targets)} modèle(s) sélectionné(s)…")
    target_counter = {str(x["id"]): i + 1 for i, x in enumerate(targets)}

    def stt_progress(frac: float, target: Any) -> None:
        if isinstance(target, dict):
            tid = str(target.get("id") or "?")
            progress(f"      [STT {target_counter.get(tid, '?')}/{len(targets)}] {tid}…")
        elif frac >= 1.0:
            progress("      comparaison STT terminée")

    stt_payload = compare_stt_models(
        cfg,
        audio_path,
        reference_text=str(reference["text"]),
        progress_cb=stt_progress,
        target_ids=selected_target_ids,
        repetitions=repetitions,
        warmup=warmup,
    )

    progress("[5/6] Diarisation du même extrait…")
    diarizer = create_diarization_backend(cfg)
    dia_backend_id = normalized_diarization_backend_id(cfg.speaker.diarization.backend)
    if dia_backend_id == "off":
        dia_payload: dict[str, Any] = {
            "state": "disabled",
            "backend": diarizer.engine_name(),
            "segments": [],
            "metrics": None,
        }
        progress("      diarisation désactivée dans la configuration")
    else:
        dia_started = time.monotonic()
        try:
            if not diarizer.ready():
                raise RuntimeError(f"backend indisponible: {diarizer.snapshot()}")
            hypothesis = diarizer.diarize(audio_path)
            dia_payload = {
                "state": "completed",
                "backend": diarizer.engine_name(),
                "latency_ms": max(0, round((time.monotonic() - dia_started) * 1000)),
                "segments": hypothesis,
                "metrics": approximate_diarization_metrics(reference_dia, hypothesis, duration_s=duration),
                "backend_status": diarizer.snapshot(),
            }
            metrics = dia_payload["metrics"]
            progress(
                f"      {dia_payload['backend']}: {metrics['hypothesis_speaker_count']} locuteurs détectés, "
                f"DER~={metrics['der_approx']*100:.1f}%"
            )
        except Exception as exc:
            dia_payload = {
                "state": "failed",
                "backend": diarizer.engine_name(),
                "latency_ms": max(0, round((time.monotonic() - dia_started) * 1000)),
                "segments": [],
                "metrics": None,
                "error": str(exc),
            }
            progress(f"      diarisation en échec: {exc}")

    progress("[6/6] Écriture du rapport JSON…")
    payload: dict[str, Any] = {
        "schema": "ambient.reference-benchmark.v1",
        "created_at": now_iso(),
        "dataset": {
            "diarization_repo": DIA_REPO,
            "stt_repo": STT_REPO,
            "variant": "summre-B",
            "license": "CC-BY-SA-4.0",
        },
        "sample": {
            "meeting_id": meeting_id,
            "start_seconds": start_s,
            "end_seconds": start_s + duration,
            "duration_seconds": duration,
            "selection_mode": selection,
            "selection_stats": selection_payload["stats"],
            "audio": audio_meta,
            "audio_path": str(audio_path),
            "reference_rttm_path": str(reference_rttm_path),
        },
        "reference": {
            "text": reference["text"],
            "word_count": reference["word_count"],
            "speakers": reference["speakers"],
            "reference_txt_path": str(reference_txt_path),
            "reference_json_path": str(reference_json_path),
            "note": reference["note"],
        },
        "stt": stt_payload,
        "diarization": dia_payload,
        "output_json": str(output_json),
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    progress(f"      rapport: {output_json}")
    return payload
