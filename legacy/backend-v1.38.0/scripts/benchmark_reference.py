#!/usr/bin/env python3
"""Lance le benchmark de référence SUMM-RE avec le Python Ambient courant."""
from __future__ import annotations

import argparse
from pathlib import Path

from ambient_transcriber.config import load_config
from ambient_transcriber.reference_benchmark import format_reference_benchmark_summary, run_reference_benchmark


def main() -> int:
    p = argparse.ArgumentParser(description="Benchmark STT+DIA automatique sur 30 s de SUMM-RE")
    p.add_argument("--config", type=Path)
    p.add_argument("--work-dir", type=Path, default=Path.cwd() / "ambient-reference-benchmark")
    p.add_argument("--output", type=Path)
    p.add_argument("--duration", type=float, default=30.0)
    p.add_argument("--speakers", type=int, default=4)
    p.add_argument("--meeting")
    p.add_argument("--start", type=float)
    p.add_argument("--selection", choices=["balanced", "diarization"], default="balanced")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--warmup", action="store_true")
    args = p.parse_args()
    payload = run_reference_benchmark(
        load_config(args.config),
        work_dir=args.work_dir,
        output_json=args.output,
        duration=args.duration,
        speakers=args.speakers,
        meeting=args.meeting,
        start=args.start,
        selection=args.selection,
        repetitions=args.runs,
        warmup=args.warmup,
    )
    print(format_reference_benchmark_summary(payload))
    return 0 if (payload.get("stt") or {}).get("completed_count") else 5


if __name__ == "__main__":
    raise SystemExit(main())
