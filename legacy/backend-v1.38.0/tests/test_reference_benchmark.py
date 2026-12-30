from __future__ import annotations

from pathlib import Path

from ambient_transcriber.cli import build_parser
from ambient_transcriber.reference_benchmark import (
    approximate_diarization_metrics,
    build_text_reference,
    build_minutes_reference,
    fetch_meeting_minutes_row,
    select_reference_window,
)


def _write_rttm(path: Path) -> None:
    rows = [
        (0.0, 3.0, "A"),
        (5.0, 3.0, "B"),
        (10.0, 3.0, "C"),
        (15.0, 3.0, "D"),
        # deuxième fenêtre plus recouvrante, à éviter en balanced
        (30.0, 8.0, "A"),
        (32.0, 8.0, "B"),
        (34.0, 8.0, "C"),
        (36.0, 8.0, "D"),
    ]
    path.write_text(
        "".join(f"SPEAKER x 1 {s:.3f} {d:.3f} <NA> <NA> {spk} <NA> <NA>\n" for s, d, spk in rows),
        encoding="utf-8",
    )


def test_select_reference_window_balanced_prefers_low_overlap(tmp_path: Path) -> None:
    rttm = tmp_path / "meeting.rttm"
    _write_rttm(rttm)
    result = select_reference_window(
        tmp_path,
        duration=20.0,
        speakers=4,
        step=1.0,
        min_speaker_seconds=1.0,
        selection="balanced",
        max_overlap_ratio=0.20,
    )
    assert result["meeting_id"] == "meeting"
    assert result["stats"]["speaker_count"] == 4
    assert result["stats"]["overlap_ratio"] <= 0.20


def test_build_text_reference_orders_words_across_speakers() -> None:
    rows = [
        {
            "speaker_id": "A",
            "segments": [
                {"start": 10.0, "end": 12.0, "transcript": "bonjour monde", "words": [
                    {"start": 10.1, "end": 10.4, "word": "bonjour"},
                    {"start": 11.0, "end": 11.3, "word": "monde"},
                ]}
            ],
        },
        {
            "speaker_id": "B",
            "segments": [
                {"start": 10.0, "end": 12.0, "transcript": "oui", "words": [
                    {"start": 10.5, "end": 10.7, "word": "oui"},
                ]}
            ],
        },
    ]
    result = build_text_reference(rows, start_s=10.0, duration_s=2.0)
    assert result["text"] == "bonjour oui monde"
    assert result["word_count"] == 3
    assert result["speakers"] == ["A", "B"]


def test_approximate_diarization_metrics_perfect_mapping() -> None:
    reference = [
        {"start": 0.0, "end": 1.0, "speaker": "A"},
        {"start": 1.0, "end": 2.0, "speaker": "B"},
    ]
    hypothesis = [
        {"start": 0.0, "end": 1.0, "speaker": "S02"},
        {"start": 1.0, "end": 2.0, "speaker": "S01"},
    ]
    result = approximate_diarization_metrics(reference, hypothesis, duration_s=2.0, frame_s=0.02)
    assert result["reference_speaker_count"] == 2
    assert result["hypothesis_speaker_count"] == 2
    assert result["der_approx"] == 0.0


def test_cli_reference_benchmark_parser() -> None:
    args = build_parser().parse_args([
        "reference-benchmark",
        "--duration", "30",
        "--speakers", "4",
        "--selection", "balanced",
        "--runs", "2",
        "--warmup",
        "--target", "moss_q4k",
        "--target", "ollitert",
    ])
    assert args.command == "reference-benchmark"
    assert args.duration == 30
    assert args.speakers == 4
    assert args.runs == 2
    assert args.warmup is True
    assert args.targets == ["moss_q4k", "ollitert"]


def test_build_minutes_reference_segment_midpoint_clipping() -> None:
    row = {
        "meeting_id": "014c_EAPD",
        "transcript_json": {
            "segments": [
                {"start": 9.0, "end": 10.2, "spk_id": "005", "transcript": "hors bord"},
                {"start": 10.2, "end": 11.0, "spk_id": "005", "transcript": "bonjour"},
                {"start": 10.4, "end": 11.2, "spk_id": "046", "transcript": "oui"},
                {"start": 11.5, "end": 12.0, "spk_id": "047", "transcript": "ensemble"},
                {"start": 12.1, "end": 12.8, "spk_id": "048", "transcript": "demain"},
                {"start": 12.9, "end": 14.0, "spk_id": "048", "transcript": "hors fin"},
            ]
        },
    }
    result = build_minutes_reference(row, start_s=10.0, duration_s=3.0)
    assert result["text"] == "bonjour oui ensemble demain"
    assert result["speakers"] == ["005", "046", "047", "048"]
    assert result["word_count"] == 4
    assert result["reference_granularity"] == "segment"


def test_fetch_meeting_minutes_row_falls_back_to_rows_on_filter_500(monkeypatch) -> None:
    calls: list[str] = []

    def fake_http_json(url: str, **_kwargs):
        calls.append(url)
        if "/filter?" in url:
            raise RuntimeError("Échec Dataset Viewer Hugging Face: HTTP Error 500")
        if "/rows?" in url and "split=test" in url:
            return {
                "rows": [
                    {"row": {
                        "meeting_id": "007a_ECRH",
                        "transcript_json": {"segments": []},
                    }}
                ],
                "num_rows_total": 37,
            }
        return {"rows": [], "num_rows_total": 0}

    monkeypatch.setattr("ambient_transcriber.reference_benchmark._http_json", fake_http_json)
    row, split = fetch_meeting_minutes_row("007a_ECRH")

    assert row["meeting_id"] == "007a_ECRH"
    assert split == "test"
    assert any("/filter?" in url for url in calls)
    assert any("/rows?" in url for url in calls)


def test_fetch_meeting_minutes_row_rows_fallback_is_paginated(monkeypatch) -> None:
    calls: list[str] = []

    def fake_http_json(url: str, **_kwargs):
        calls.append(url)
        if "/filter?" in url:
            raise RuntimeError("filter unavailable")
        if "/rows?" in url and "split=test" in url and "offset=0" in url:
            return {
                "rows": [{"row": {"meeting_id": f"other-{i}"}} for i in range(100)],
                "num_rows_total": 101,
            }
        if "/rows?" in url and "split=test" in url and "offset=100" in url:
            return {
                "rows": [{"row": {
                    "meeting_id": "007a_ECRH",
                    "transcript_json": {"segments": []},
                }}],
                "num_rows_total": 101,
            }
        return {"rows": [], "num_rows_total": 0}

    monkeypatch.setattr("ambient_transcriber.reference_benchmark._http_json", fake_http_json)
    row, split = fetch_meeting_minutes_row("007a_ECRH")

    assert row["meeting_id"] == "007a_ECRH"
    assert split == "test"
    assert any("offset=100" in url for url in calls)
