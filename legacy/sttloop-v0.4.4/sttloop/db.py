from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = r"""
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS audio_files (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL UNIQUE,
  relpath TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  duration REAL,
  discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  local_done INTEGER NOT NULL DEFAULT 0,
  local_error TEXT,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS segments (
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES audio_files(id) ON DELETE CASCADE,
  start REAL NOT NULL,
  end REAL NOT NULL,
  duration REAL NOT NULL,
  local_text TEXT NOT NULL DEFAULT '',
  local_avg_logprob REAL,
  local_no_speech REAL,
  local_score REAL NOT NULL DEFAULT 0,
  text_key TEXT,
  teacher_text TEXT,
  teacher_raw_json TEXT,
  teacher_model TEXT,
  teacher_provider TEXT,
  teacher_at TEXT,
  teacher_error TEXT,
  disagreement REAL,
  student_text TEXT,
  student_model TEXT,
  student_disagreement REAL,
  student_at TEXT,
  priority REAL NOT NULL DEFAULT 0,
  review_batch INTEGER,
  review_status TEXT,
  human_text TEXT,
  reviewed_at TEXT,
  adjudicator_text TEXT,
  adjudicator_confidence REAL,
  adjudicator_confidence_label TEXT,
  adjudicator_reason TEXT,
  adjudicator_uncertain TEXT,
  adjudicator_raw_json TEXT,
  adjudicator_model TEXT,
  adjudicator_provider TEXT,
  adjudicator_at TEXT,
  adjudicator_error TEXT,
  adjudicator_input_hash TEXT,
  clip_path TEXT,
  clip_sha256 TEXT,
  archived_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(file_id, start, end)
);

CREATE INDEX IF NOT EXISTS idx_segments_teacher ON segments(teacher_text);
CREATE INDEX IF NOT EXISTS idx_segments_review ON segments(review_status, review_batch);
CREATE INDEX IF NOT EXISTS idx_segments_priority ON segments(priority DESC);
CREATE INDEX IF NOT EXISTS idx_segments_text_key ON segments(text_key);

CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  requested_count INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  note TEXT
);

CREATE TABLE IF NOT EXISTS teacher_requests (
  id INTEGER PRIMARY KEY,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  segment_id INTEGER,
  started_epoch REAL NOT NULL,
  duration_s REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'reserved',
  http_status INTEGER,
  error TEXT,
  finished_epoch REAL
);

CREATE INDEX IF NOT EXISTS idx_teacher_requests_time ON teacher_requests(provider, model, started_epoch);

CREATE TABLE IF NOT EXISTS adjudicator_requests (
  id INTEGER PRIMARY KEY,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  segment_id INTEGER,
  started_epoch REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'reserved',
  http_status INTEGER,
  error TEXT,
  finished_epoch REAL
);
CREATE INDEX IF NOT EXISTS idx_adjudicator_requests_time ON adjudicator_requests(provider, model, started_epoch);


CREATE TABLE IF NOT EXISTS training_runs (
  id INTEGER PRIMARY KEY,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at TEXT,
  status TEXT NOT NULL,
  gold_count INTEGER NOT NULL,
  new_gold_count INTEGER NOT NULL,
  threshold INTEGER NOT NULL,
  include_silver INTEGER NOT NULL,
  export_path TEXT,
  source_model TEXT,
  output_model TEXT,
  latest_path TEXT,
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_training_runs_status ON training_runs(status, id);

CREATE TABLE IF NOT EXISTS exports (
  id INTEGER PRIMARY KEY,
  path TEXT NOT NULL,
  include_silver INTEGER NOT NULL,
  rows INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(audio_files)")}
    if "active" not in cols:
        con.execute("ALTER TABLE audio_files ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
    segcols = {r[1] for r in con.execute("PRAGMA table_info(segments)")}
    for name, decl in [
        ("student_text", "TEXT"), ("student_model", "TEXT"),
        ("student_disagreement", "REAL"), ("student_at", "TEXT"),
        ("clip_path", "TEXT"), ("clip_sha256", "TEXT"), ("archived_at", "TEXT"),
        ("teacher_provider", "TEXT"),
        ("adjudicator_text", "TEXT"), ("adjudicator_confidence", "REAL"),
        ("adjudicator_confidence_label", "TEXT"), ("adjudicator_reason", "TEXT"),
        ("adjudicator_uncertain", "TEXT"), ("adjudicator_raw_json", "TEXT"),
        ("adjudicator_model", "TEXT"), ("adjudicator_provider", "TEXT"),
        ("adjudicator_at", "TEXT"), ("adjudicator_error", "TEXT"),
        ("adjudicator_input_hash", "TEXT")
    ]:
        if name not in segcols:
            con.execute(f"ALTER TABLE segments ADD COLUMN {name} {decl}")
    return con


@contextmanager
def db(path: Path) -> Iterator[sqlite3.Connection]:
    con = connect(path)
    try:
        yield con
        con.commit()
    finally:
        con.close()
