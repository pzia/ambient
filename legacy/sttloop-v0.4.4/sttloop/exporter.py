from __future__ import annotations

import json
import shlex
from collections import defaultdict
from pathlib import Path

from .config import Settings
from .audio import sha256_file
from .corpus import archive_segment
from .db import db
from .scoring import normalize_text


def export_kaldi(settings: Settings, name: str, include_silver: bool = True) -> tuple[Path, int]:
    out = settings.export_dir / name
    out.mkdir(parents=True, exist_ok=True)
    with db(settings.db_path) as con:
        if include_silver:
            rows = con.execute(
                """SELECT s.*,f.path,f.relpath,f.sha256 AS source_sha256,f.active AS source_active
                   FROM segments s JOIN audio_files f ON f.id=s.file_id
                   WHERE ((s.human_text IS NOT NULL AND s.review_status IN ('validated','corrected'))
                      OR (s.teacher_text IS NOT NULL AND s.review_status IS NULL AND s.review_batch IS NULL))
                   ORDER BY s.id"""
            ).fetchall()
        else:
            rows = con.execute(
                """SELECT s.*,f.path,f.relpath,f.sha256 AS source_sha256,f.active AS source_active
                   FROM segments s JOIN audio_files f ON f.id=s.file_id
                   WHERE s.human_text IS NOT NULL AND s.review_status IN ('validated','corrected') ORDER BY s.id"""
            ).fetchall()

    wav_scp, text_lines, utt2spk, metadata, lm_lines = [], [], [], [], []
    speakers = defaultdict(list)
    for r in rows:
        target = (r["human_text"] if r["human_text"] else r["teacher_text"]).strip()
        norm = normalize_text(target)
        if not norm:
            continue
        # Hard guarantee: exports depend on the durable corpus, never on the source tree.
        clip = archive_segment(settings, r["id"])
        utt = f"utt-{r['id']:09d}"
        spk = f"rec-{r['file_id']:07d}"
        wav_scp.append(f"{utt} cat {shlex.quote(str(clip))} |")
        text_lines.append(f"{utt} {norm}")
        utt2spk.append(f"{utt} {spk}")
        speakers[spk].append(utt)
        lm_lines.append(norm)
        metadata.append(json.dumps({
            "utt": utt,
            "segment_id": r["id"],
            "clip": str(clip),
            "clip_sha256": r["clip_sha256"] or sha256_file(clip),
            "source_path_recorded": r["path"],
            "source_relpath": r["relpath"],
            "source_sha256": r["source_sha256"],
            "source_active": bool(r["source_active"]),
            "start": r["start"], "end": r["end"], "duration": r["duration"],
            "local_text": r["local_text"], "teacher_text": r["teacher_text"], "human_text": r["human_text"],
            "review_status": r["review_status"], "teacher_model": r["teacher_model"],
            "student_text": r["student_text"], "student_model": r["student_model"],
            "student_disagreement": r["student_disagreement"],
        }, ensure_ascii=False))

    (out / "wav.scp").write_text("\n".join(wav_scp) + ("\n" if wav_scp else ""), encoding="utf-8")
    (out / "text").write_text("\n".join(text_lines) + ("\n" if text_lines else ""), encoding="utf-8")
    (out / "utt2spk").write_text("\n".join(utt2spk) + ("\n" if utt2spk else ""), encoding="utf-8")
    (out / "spk2utt").write_text("\n".join(f"{s} {' '.join(us)}" for s, us in speakers.items()) + ("\n" if speakers else ""), encoding="utf-8")
    (out / "metadata.jsonl").write_text("\n".join(metadata) + ("\n" if metadata else ""), encoding="utf-8")
    (out / "lm_text.txt").write_text("\n".join(lm_lines) + ("\n" if lm_lines else ""), encoding="utf-8")
    with db(settings.db_path) as con:
        con.execute("INSERT INTO exports(path,include_silver,rows) VALUES(?,?,?)", (str(out), int(include_silver), len(text_lines)))
    return out, len(text_lines)
