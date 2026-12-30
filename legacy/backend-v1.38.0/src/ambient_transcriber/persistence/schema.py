from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..util import ensure_parent, now_iso
from .db import _connect

SCHEMA_VERSION = 25


def _parse_timestamp_utc(value: Any) -> datetime | None:
    """Parse an ISO timestamp and normalize it to UTC.

    Historical Ambient rows may contain both +HHMM (time.strftime) and
    +HH:MM (datetime.isoformat) offsets. Never compare those strings
    lexicographically: equivalent instants can sort incorrectly.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        # Ambient timestamps are local when no offset is present. Keep a
        # backwards-compatible interpretation for old/corrupt rows.
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt.astimezone(timezone.utc)


def _timestamp_due(value: Any, *, now_utc: datetime | None = None) -> bool:
    dt = _parse_timestamp_utc(value)
    if dt is None:
        return False
    return dt <= (now_utc or datetime.now(timezone.utc))


def _timestamp_future(value: Any, *, now_utc: datetime | None = None) -> bool:
    dt = _parse_timestamp_utc(value)
    if dt is None:
        return False
    return dt > (now_utc or datetime.now(timezone.utc))

BASE_SCHEMA = r'''
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    origin TEXT NOT NULL CHECK(origin IN ('live_capture','imported_audio','imported_video','technical_probe')),
    title TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    source_metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    started_at_ms INTEGER NOT NULL,
    ended_at_ms INTEGER NOT NULL,
    source_kind TEXT NOT NULL,
    source_node TEXT,
    raw_text TEXT,
    final_text TEXT,
    refined_text TEXT,
    stt_engine TEXT,
    stt_confidence REAL,
    session_speaker TEXT,
    speaker_profile_id INTEGER,
    speaker_confidence REAL,
    revision INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT
);

CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY,
    session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
    original_filename TEXT NOT NULL,
    media_type TEXT,
    duration_ms INTEGER,
    channel_count INTEGER,
    recorded_at TEXT,
    imported_at TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    processing_state TEXT NOT NULL DEFAULT 'pending',
    temporary_audio_deleted_at TEXT,
    UNIQUE(source_hash)
);

CREATE TABLE IF NOT EXISTS speaker_profiles (
    id INTEGER PRIMARY KEY,
    display_name TEXT,
    status TEXT NOT NULL DEFAULT 'unknown',
    consent_status TEXT NOT NULL DEFAULT 'unset',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS speaker_embeddings (
    id INTEGER PRIMARY KEY,
    speaker_profile_id INTEGER NOT NULL REFERENCES speaker_profiles(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL,
    model TEXT NOT NULL,
    audio_quality REAL,
    source_kind TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS speaker_match_rejections (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    speaker_cluster TEXT NOT NULL,
    speaker_profile_id INTEGER NOT NULL REFERENCES speaker_profiles(id) ON DELETE CASCADE,
    reason TEXT NOT NULL DEFAULT 'user-unidentified',
    source_method TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(session_id, speaker_cluster, speaker_profile_id)
);

CREATE TABLE IF NOT EXISTS speaker_audio_samples (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    segment_id INTEGER REFERENCES segments(id) ON DELETE CASCADE,
    raw_speaker TEXT,
    speaker_cluster TEXT,
    audio_path TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    quality REAL,
    source_kind TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS capture_exclusion_leases (
    id TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    session_id INTEGER REFERENCES sessions(id) ON DELETE CASCADE,
    sample_id INTEGER REFERENCES speaker_audio_samples(id) ON DELETE CASCADE,
    audio_archive_id INTEGER,
    state TEXT NOT NULL CHECK(state IN ('requested','active','releasing','released','expired','failed')),
    pre_margin_ms INTEGER NOT NULL DEFAULT 0,
    post_margin_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    activated_at TEXT,
    release_after TEXT,
    released_at TEXT,
    expires_at TEXT NOT NULL,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS processing_jobs (
    id INTEGER PRIMARY KEY,
    session_id INTEGER REFERENCES sessions(id) ON DELETE CASCADE,
    segment_id INTEGER REFERENCES segments(id) ON DELETE CASCADE,
    job_type TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT
);


CREATE TABLE IF NOT EXISTS capture_source_preferences (
    source_key TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS session_commands (
    id TEXT PRIMARY KEY,
    action TEXT NOT NULL CHECK(action IN ('create','continue')),
    state TEXT NOT NULL DEFAULT 'requested' CHECK(state IN ('requested','processing','completed','failed')),
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    completed_at TEXT,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS speaker_model_calibrations (
    model TEXT PRIMARY KEY,
    recommended_threshold REAL NOT NULL,
    recommended_margin REAL NOT NULL,
    same_pairs INTEGER NOT NULL DEFAULT 0,
    different_pairs INTEGER NOT NULL DEFAULT 0,
    cross_device_same_pairs INTEGER NOT NULL DEFAULT 0,
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS speaker_observations (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    segment_id INTEGER REFERENCES segments(id) ON DELETE CASCADE,
    speaker_cluster TEXT,
    raw_speaker TEXT,
    embedding BLOB NOT NULL,
    model TEXT NOT NULL,
    audio_quality REAL,
    source_kind TEXT,
    source_node TEXT,
    duration_seconds REAL,
    proposed_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE SET NULL,
    proposed_score REAL,
    matching_eligible INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_blocks (
    provider_name TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    reason TEXT NOT NULL,
    blocked_until TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_quota_snapshots (
    provider_name TEXT NOT NULL,
    service TEXT NOT NULL,
    unit TEXT NOT NULL,
    used REAL,
    quota_limit REAL,
    remaining REAL,
    resets_at TEXT,
    status TEXT NOT NULL DEFAULT 'unknown' CHECK(status IN ('ok','warning','exhausted','unknown')),
    source TEXT NOT NULL DEFAULT 'response_headers',
    observed_at TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(provider_name, service, unit)
);

CREATE TABLE IF NOT EXISTS audio_reprocess_jobs (
    id TEXT PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    processing_job_id INTEGER REFERENCES processing_jobs(id) ON DELETE SET NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','cancelling','cancelled','completed','failed')),
    progress REAL NOT NULL DEFAULT 0.0,
    idempotency_key TEXT,
    request_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    last_error TEXT,
    cancel_requested_at TEXT,
    cancelled_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE(session_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_audio_reprocess_jobs_session ON audio_reprocess_jobs(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS session_retention_leases (
    id TEXT PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'active' CHECK(state IN ('active','released','expired')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    released_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_session_retention_leases_active ON session_retention_leases(session_id, state, expires_at);


CREATE TABLE IF NOT EXISTS stt_comparison_jobs (
    id TEXT PRIMARY KEY,
    session_id INTEGER REFERENCES sessions(id) ON DELETE CASCADE,
    processing_job_id INTEGER REFERENCES processing_jobs(id) ON DELETE SET NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','completed','failed')),
    progress REAL NOT NULL DEFAULT 0.0,
    request_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_stt_comparison_jobs_session ON stt_comparison_jobs(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS speaker_segment_reassignment_operations (
    id TEXT PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','undone')),
    segment_ids_json TEXT NOT NULL,
    source_speaker_cluster TEXT,
    target_speaker_cluster TEXT NOT NULL,
    target_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE SET NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    undone_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_speaker_segment_reassign_session ON speaker_segment_reassignment_operations(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS speaker_operations (
    id TEXT PRIMARY KEY,
    operation_type TEXT NOT NULL CHECK(operation_type IN ('merge','split')),
    source_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE SET NULL,
    target_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE SET NULL,
    created_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','undone')),
    payload_json TEXT NOT NULL DEFAULT '{}',
    undo_payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    undone_at TEXT
);


CREATE TABLE IF NOT EXISTS session_attachments (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    mime_type TEXT,
    kind TEXT NOT NULL DEFAULT 'source_document',
    storage_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    extraction_status TEXT NOT NULL DEFAULT 'pending',
    extracted_text TEXT,
    extraction_error TEXT,
    enabled_for_llm INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE(session_id, sha256)
);

CREATE TABLE IF NOT EXISTS session_documents (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK(mode IN ('conversation','summary','batch_transcript')),
    markdown TEXT NOT NULL,
    provider_name TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    prompt_hash TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    attachment_ids_json TEXT NOT NULL DEFAULT '[]',
    filename TEXT,
    batch_transcription_id TEXT,
    variant TEXT NOT NULL DEFAULT 'generated',
    created_at TEXT NOT NULL
    -- plusieurs générations forcées d'une même source sont conservées dans l'historique
);

CREATE TABLE IF NOT EXISTS document_generation_jobs (
    id TEXT PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK(mode IN ('conversation','summary')),
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','retry_wait','completed','failed','cancelled')),
    source_hash TEXT NOT NULL,
    source_text TEXT,
    attachment_context TEXT,
    attachment_ids_json TEXT NOT NULL DEFAULT '[]',
    prompt_text TEXT NOT NULL,
    force INTEGER NOT NULL DEFAULT 0,
    batch_transcription_id TEXT,
    provider_name TEXT,
    model TEXT,
    document_id INTEGER REFERENCES session_documents(id) ON DELETE SET NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_document_jobs_state ON document_generation_jobs(state, next_attempt_at, created_at);
CREATE INDEX IF NOT EXISTS idx_document_jobs_session ON document_generation_jobs(session_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_document_jobs_active_source
ON document_generation_jobs(session_id, mode, source_hash)
WHERE state IN ('pending','running','retry_wait');

CREATE TABLE IF NOT EXISTS batch_transcriptions (
    id TEXT PRIMARY KEY,
    logical_key TEXT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','cancelling','cancelled','completed','failed')),
    run_now INTEGER NOT NULL DEFAULT 0,
    bypassed_guards_json TEXT NOT NULL DEFAULT '[]',
    cancel_requested_at TEXT,
    cancelled_at TEXT,
    recovered_after_restart INTEGER NOT NULL DEFAULT 0,
    recovery_count INTEGER NOT NULL DEFAULT 0,
    recovered_at TEXT,
    progress REAL,
    audio_total_seconds REAL,
    audio_processed_seconds REAL NOT NULL DEFAULT 0,
    audio_remaining_seconds REAL,
    eta_seconds INTEGER,
    current_chunk INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER,
    effective_rtf REAL,
    processing_elapsed_seconds REAL NOT NULL DEFAULT 0,
    backend TEXT NOT NULL,
    model TEXT NOT NULL,
    language TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    source_hash TEXT NOT NULL,
    source_json TEXT NOT NULL DEFAULT '{}',
    markdown TEXT,
    raw_markdown TEXT,
    document_id INTEGER,
    raw_document_id INTEGER,
    cleanup_document_id INTEGER,
    cleanup_state TEXT NOT NULL DEFAULT 'disabled',
    cleanup_attempts INTEGER NOT NULL DEFAULT 0,
    cleanup_provider TEXT,
    cleanup_model TEXT,
    cleanup_last_error TEXT,
    cleanup_next_attempt_at TEXT,
    cleanup_updated_at TEXT,
    cleanup_progress_json TEXT NOT NULL DEFAULT '{}',
    retention_lease_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    post_documents_requested_at TEXT
);

CREATE TABLE IF NOT EXISTS batch_transcription_segments (
    id INTEGER PRIMARY KEY,
    batch_transcription_id TEXT NOT NULL REFERENCES batch_transcriptions(id) ON DELETE CASCADE,
    archive_id INTEGER REFERENCES session_audio_archives(id) ON DELETE SET NULL,
    started_at_ms INTEGER NOT NULL,
    ended_at_ms INTEGER NOT NULL,
    text TEXT NOT NULL,
    raw_speaker TEXT,
    speaker_cluster TEXT,
    speaker_cluster_confidence REAL,
    speaker_cluster_reason TEXT,
    speaker_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE SET NULL,
    speaker_confidence REAL,
    speaker_match_method TEXT,
    stt_engine TEXT,
    source_kind TEXT,
    source_node TEXT
);

CREATE INDEX IF NOT EXISTS idx_batch_transcriptions_session ON batch_transcriptions(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_batch_transcriptions_state ON batch_transcriptions(state, created_at);
CREATE INDEX IF NOT EXISTS idx_batch_segments_time ON batch_transcription_segments(batch_transcription_id, started_at_ms);

CREATE TABLE IF NOT EXISTS batch_transcription_chunks (
    batch_transcription_id TEXT NOT NULL REFERENCES batch_transcriptions(id) ON DELETE CASCADE,
    archive_id INTEGER NOT NULL REFERENCES session_audio_archives(id) ON DELETE CASCADE,
    clip_start_ms INTEGER NOT NULL,
    clip_end_ms INTEGER NOT NULL,
    segments_json TEXT NOT NULL DEFAULT '[]',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    cluster_state_json TEXT NOT NULL DEFAULT '{}',
    processing_seconds REAL NOT NULL DEFAULT 0,
    stt_engine TEXT,
    completed_at TEXT NOT NULL,
    PRIMARY KEY(batch_transcription_id, archive_id, clip_start_ms, clip_end_ms)
);

CREATE INDEX IF NOT EXISTS idx_batch_chunks_batch ON batch_transcription_chunks(batch_transcription_id, archive_id, clip_start_ms);

CREATE TABLE IF NOT EXISTS session_structure_operations (
    id TEXT PRIMARY KEY,
    operation_type TEXT NOT NULL CHECK(operation_type IN ('split','merge')),
    state TEXT NOT NULL DEFAULT 'completed' CHECK(state IN ('completed','failed')),
    source_session_ids_json TEXT NOT NULL DEFAULT '[]',
    result_session_ids_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    completed_at TEXT,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS speaker_learning_resets (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL CHECK(scope IN ('acoustic','full')),
    generation_before INTEGER NOT NULL,
    generation_after INTEGER NOT NULL,
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS speaker_identity_suggestions (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    speaker_cluster TEXT NOT NULL,
    candidate_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE CASCADE,
    text_score REAL NOT NULL DEFAULT 0,
    acoustic_score REAL,
    combined_score REAL NOT NULL DEFAULT 0,
    reasons_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    provider_name TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(session_id,speaker_cluster,candidate_profile_id,source_hash)
);

CREATE TABLE IF NOT EXISTS technical_checks (
    id INTEGER PRIMARY KEY,
    check_id TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    detail_json TEXT NOT NULL
);


CREATE TABLE IF NOT EXISTS audio_devices (
    id INTEGER PRIMARY KEY,
    device_key TEXT NOT NULL UNIQUE,
    label TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audio_endpoints (
    id INTEGER PRIMARY KEY,
    endpoint_key TEXT NOT NULL UNIQUE,
    device_id INTEGER REFERENCES audio_devices(id) ON DELETE SET NULL,
    direction TEXT NOT NULL CHECK(direction IN ('input','output')),
    kind TEXT NOT NULL,
    node_name TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audio_streams (
    id INTEGER PRIMARY KEY,
    stream_key TEXT NOT NULL UNIQUE,
    endpoint_id INTEGER REFERENCES audio_endpoints(id) ON DELETE SET NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    reasons_json TEXT NOT NULL DEFAULT '[]',
    applications_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS session_streams (
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    stream_id INTEGER NOT NULL REFERENCES audio_streams(id) ON DELETE CASCADE,
    attached_at TEXT NOT NULL,
    detached_at TEXT,
    correlation_score REAL,
    correlation_reasons_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY(session_id, stream_id)
);

CREATE TABLE IF NOT EXISTS session_events (
    id INTEGER PRIMARY KEY,
    session_id INTEGER REFERENCES sessions(id) ON DELETE CASCADE,
    stream_id INTEGER REFERENCES audio_streams(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}'
);


CREATE TABLE IF NOT EXISTS session_audio_archives (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    stream_id INTEGER REFERENCES audio_streams(id) ON DELETE SET NULL,
    source_kind TEXT,
    source_node TEXT,
    audio_path TEXT NOT NULL UNIQUE,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'recording' CHECK(state IN ('recording','retained','deleted','error')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_audio_archives_session ON session_audio_archives(session_id, started_at);

CREATE TABLE IF NOT EXISTS session_speaker_aliases (
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    session_speaker TEXT NOT NULL,
    display_name TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(session_id, session_speaker)
);

CREATE TABLE IF NOT EXISTS session_speaker_clusters (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(session_id, label)
);

CREATE TABLE IF NOT EXISTS session_speaker_members (
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    raw_speaker TEXT NOT NULL,
    cluster_id INTEGER NOT NULL REFERENCES session_speaker_clusters(id) ON DELETE CASCADE,
    confidence REAL NOT NULL DEFAULT 0.0,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    PRIMARY KEY(session_id, raw_speaker)
);


CREATE TABLE IF NOT EXISTS speaker_rematch_suggestions (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    speaker_cluster TEXT NOT NULL,
    candidate_profile_id INTEGER NOT NULL REFERENCES speaker_profiles(id) ON DELETE CASCADE,
    acoustic_score REAL NOT NULL,
    text_score REAL,
    combined_score REAL NOT NULL,
    margin REAL,
    observation_count INTEGER NOT NULL DEFAULT 0,
    device_count INTEGER NOT NULL DEFAULT 0,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'proposed' CHECK(status IN ('proposed','accepted','rejected','stale')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segment_split_operations (
    id TEXT PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    parent_segment_id INTEGER NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','undone')),
    child_ids_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    undone_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_rematch_session ON speaker_rematch_suggestions(session_id, speaker_cluster, combined_score DESC);
CREATE INDEX IF NOT EXISTS idx_segment_split_parent ON segment_split_operations(parent_segment_id, status);

CREATE INDEX IF NOT EXISTS idx_segments_session_time ON segments(session_id, started_at_ms);
CREATE INDEX IF NOT EXISTS idx_segments_source_time ON segments(source_kind, started_at_ms);
CREATE INDEX IF NOT EXISTS idx_jobs_state_created ON processing_jobs(state, created_at);
CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_audio_streams_opened ON audio_streams(opened_at DESC);
CREATE INDEX IF NOT EXISTS idx_session_events_time ON session_events(session_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_speaker_members_cluster ON session_speaker_members(session_id, cluster_id);
CREATE INDEX IF NOT EXISTS idx_speaker_rejections_cluster ON speaker_match_rejections(session_id, speaker_cluster);
CREATE INDEX IF NOT EXISTS idx_speaker_audio_samples_cluster ON speaker_audio_samples(session_id, speaker_cluster, quality DESC);
CREATE INDEX IF NOT EXISTS idx_capture_exclusion_state ON capture_exclusion_leases(state, expires_at);
CREATE INDEX IF NOT EXISTS idx_speaker_operations_created ON speaker_operations(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_attachments_session ON session_attachments(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_documents_session ON session_documents(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_identity_suggestions_session ON speaker_identity_suggestions(session_id, speaker_cluster, combined_score DESC);
CREATE INDEX IF NOT EXISTS idx_session_commands_state ON session_commands(state, created_at);
CREATE INDEX IF NOT EXISTS idx_speaker_observations_cluster ON speaker_observations(session_id, speaker_cluster, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_session_structure_operations_created ON session_structure_operations(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_speaker_learning_resets_created ON speaker_learning_resets(created_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(
    raw_text,
    final_text,
    refined_text,
    content='segments',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS segments_ai AFTER INSERT ON segments BEGIN
    INSERT INTO segments_fts(rowid, raw_text, final_text, refined_text)
    VALUES (new.id, new.raw_text, new.final_text, new.refined_text);
END;

CREATE TRIGGER IF NOT EXISTS segments_ad AFTER DELETE ON segments BEGIN
    INSERT INTO segments_fts(segments_fts, rowid, raw_text, final_text, refined_text)
    VALUES ('delete', old.id, old.raw_text, old.final_text, old.refined_text);
END;

CREATE TRIGGER IF NOT EXISTS segments_au AFTER UPDATE ON segments BEGIN
    INSERT INTO segments_fts(segments_fts, rowid, raw_text, final_text, refined_text)
    VALUES ('delete', old.id, old.raw_text, old.final_text, old.refined_text);
    INSERT INTO segments_fts(rowid, raw_text, final_text, refined_text)
    VALUES (new.id, new.raw_text, new.final_text, new.refined_text);
END;
'''

NEW_COLUMNS = {
    "sessions": {
        "keep_audio": "INTEGER NOT NULL DEFAULT 0",
        "structure_operation_id": "TEXT",
        "superseded_by_operation_id": "TEXT",
    },
    "speaker_profiles": {
        "merged_into_profile_id": "INTEGER",
        "reset_at": "TEXT",
    },
    "speaker_operations": {
        "invalidated_reason": "TEXT",
    },
    "processing_jobs": {
        "payload_json": "TEXT NOT NULL DEFAULT '{}'",
        "lease_until": "TEXT",
        "next_attempt_at": "TEXT",
    },
    "segments": {
        "is_duplicate": "INTEGER NOT NULL DEFAULT 0",
        "duplicate_of_segment_id": "INTEGER",
        "created_at": "TEXT",
        "speaker_cluster": "TEXT",
        "speaker_cluster_confidence": "REAL",
        "speaker_cluster_reason": "TEXT",
        "refinement_hash": "TEXT",
        "refinement_model": "TEXT",
        "refinement_prompt_version": "TEXT",
        "speaker_match_method": "TEXT",
        "is_superseded": "INTEGER NOT NULL DEFAULT 0",
        "parent_segment_id": "INTEGER",
        "split_index": "INTEGER",
        "split_operation_id": "TEXT",
        "timing_approximate": "INTEGER NOT NULL DEFAULT 0",
        "reprocess_job_id": "TEXT",
        "source_audio_archive_id": "INTEGER",
        "structure_source_session_id": "INTEGER",
        "structure_source_session_speaker": "TEXT",
    },
    "speaker_embeddings": {
        "segment_id": "INTEGER",
        "session_id": "INTEGER",
        "raw_speaker": "TEXT",
        "duration_seconds": "REAL",
        "matching_eligible": "INTEGER NOT NULL DEFAULT 1",
        "source_node": "TEXT",
        "learning_generation": "INTEGER NOT NULL DEFAULT 0",
    },
    "speaker_observations": {
        "matching_eligible": "INTEGER NOT NULL DEFAULT 1",
        "learning_generation": "INTEGER NOT NULL DEFAULT 0",
    },
    "speaker_audio_samples": {
        "learning_generation": "INTEGER NOT NULL DEFAULT 0",
    },
    "capture_exclusion_leases": {
        "audio_archive_id": "INTEGER",
    },
    "session_documents": {
        "filename": "TEXT",
        "batch_transcription_id": "TEXT",
        "variant": "TEXT NOT NULL DEFAULT 'generated'",
    },
    "batch_transcriptions": {
        "logical_key": "TEXT",
        "run_now": "INTEGER NOT NULL DEFAULT 0",
        "bypassed_guards_json": "TEXT NOT NULL DEFAULT '[]'",
        "cancel_requested_at": "TEXT",
        "cancelled_at": "TEXT",
        "recovered_after_restart": "INTEGER NOT NULL DEFAULT 0",
        "recovery_count": "INTEGER NOT NULL DEFAULT 0",
        "recovered_at": "TEXT",
        "progress": "REAL",
        "audio_total_seconds": "REAL",
        "audio_processed_seconds": "REAL NOT NULL DEFAULT 0",
        "audio_remaining_seconds": "REAL",
        "eta_seconds": "INTEGER",
        "current_chunk": "INTEGER NOT NULL DEFAULT 0",
        "chunk_count": "INTEGER",
        "effective_rtf": "REAL",
        "processing_elapsed_seconds": "REAL NOT NULL DEFAULT 0",
        "raw_markdown": "TEXT",
        "raw_document_id": "INTEGER",
        "cleanup_document_id": "INTEGER",
        "cleanup_state": "TEXT NOT NULL DEFAULT 'disabled'",
        "cleanup_attempts": "INTEGER NOT NULL DEFAULT 0",
        "cleanup_provider": "TEXT",
        "cleanup_model": "TEXT",
        "cleanup_last_error": "TEXT",
        "cleanup_next_attempt_at": "TEXT",
        "cleanup_updated_at": "TEXT",
        "cleanup_progress_json": "TEXT NOT NULL DEFAULT '{}'",
        "post_documents_requested_at": "TEXT",
    },
}



def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in con.execute(f"PRAGMA table_info({table})")}


def _migrate_constrained_tables_v17(con: sqlite3.Connection) -> None:
    """Recrée les tables dont les CHECK SQLite doivent évoluer en v17.

    SQLite ne permet pas d'étendre un CHECK via ALTER TABLE. La migration est
    transactionnelle et conserve les identifiants/références existants.
    """
    session_sql_row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='session_commands'"
    ).fetchone()
    session_sql = str(session_sql_row[0] or "") if session_sql_row else ""
    if session_sql and ("\'continue\'" not in session_sql or "\'processing\'" not in session_sql):
        con.execute("DROP INDEX IF EXISTS idx_session_commands_state")
        con.execute("ALTER TABLE session_commands RENAME TO session_commands_v16")
        con.execute("""
            CREATE TABLE session_commands (
                id TEXT PRIMARY KEY,
                action TEXT NOT NULL CHECK(action IN ('create','continue')),
                state TEXT NOT NULL DEFAULT 'requested' CHECK(state IN ('requested','processing','completed','failed')),
                payload_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                completed_at TEXT,
                last_error TEXT
            )
        """)
        con.execute("""
            INSERT INTO session_commands(id,action,state,payload_json,result_json,created_at,completed_at,last_error)
            SELECT id,action,state,payload_json,result_json,created_at,completed_at,last_error
            FROM session_commands_v16
        """)
        con.execute("DROP TABLE session_commands_v16")
        con.execute("CREATE INDEX IF NOT EXISTS idx_session_commands_state ON session_commands(state, created_at)")

    reprocess_cols = _columns(con, "audio_reprocess_jobs")
    reprocess_sql_row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='audio_reprocess_jobs'"
    ).fetchone()
    reprocess_sql = str(reprocess_sql_row[0] or "") if reprocess_sql_row else ""
    if reprocess_sql and ("cancel_requested_at" not in reprocess_cols or "'cancelling'" not in reprocess_sql):
        con.execute("DROP INDEX IF EXISTS idx_audio_reprocess_jobs_session")
        con.execute("ALTER TABLE audio_reprocess_jobs RENAME TO audio_reprocess_jobs_v16")
        con.execute("""
            CREATE TABLE audio_reprocess_jobs (
                id TEXT PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                processing_job_id INTEGER REFERENCES processing_jobs(id) ON DELETE SET NULL,
                state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','cancelling','cancelled','completed','failed')),
                progress REAL NOT NULL DEFAULT 0.0,
                idempotency_key TEXT,
                request_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT NOT NULL DEFAULT '{}',
                last_error TEXT,
                cancel_requested_at TEXT,
                cancelled_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                UNIQUE(session_id, idempotency_key)
            )
        """)
        con.execute("""
            INSERT INTO audio_reprocess_jobs(
                id,session_id,processing_job_id,state,progress,idempotency_key,
                request_json,result_json,last_error,cancel_requested_at,cancelled_at,
                created_at,updated_at,completed_at
            )
            SELECT id,session_id,processing_job_id,state,progress,idempotency_key,
                   request_json,result_json,last_error,NULL,NULL,
                   created_at,updated_at,completed_at
            FROM audio_reprocess_jobs_v16
        """)
        con.execute("DROP TABLE audio_reprocess_jobs_v16")
        con.execute("CREATE INDEX IF NOT EXISTS idx_audio_reprocess_jobs_session ON audio_reprocess_jobs(session_id, created_at DESC)")



def _migrate_constrained_tables_v19(con: sqlite3.Connection) -> None:
    """Étend session_documents aux transcriptions batch sans perdre l'historique."""
    row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='session_documents'"
    ).fetchone()
    sql = str(row[0] or "") if row else ""
    if sql and "'batch_transcript'" not in sql:
        con.execute("DROP INDEX IF EXISTS idx_documents_session")
        con.execute("ALTER TABLE session_documents RENAME TO session_documents_v18")
        con.execute("""
            CREATE TABLE session_documents (
                id INTEGER PRIMARY KEY,
                session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                mode TEXT NOT NULL CHECK(mode IN ('conversation','summary','batch_transcript')),
                markdown TEXT NOT NULL,
                provider_name TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt_text TEXT NOT NULL,
                prompt_hash TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                attachment_ids_json TEXT NOT NULL DEFAULT '[]',
                filename TEXT,
                batch_transcription_id TEXT,
                created_at TEXT NOT NULL
            )
        """)
        con.execute("""
            INSERT INTO session_documents(
                id,session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,
                source_hash,attachment_ids_json,filename,batch_transcription_id,created_at
            )
            SELECT id,session_id,mode,markdown,provider_name,model,prompt_text,prompt_hash,
                   source_hash,attachment_ids_json,NULL,NULL,created_at
            FROM session_documents_v18
        """)
        con.execute("DROP TABLE session_documents_v18")
        con.execute("CREATE INDEX IF NOT EXISTS idx_documents_session ON session_documents(session_id, created_at DESC)")

def _migrate_constrained_tables_v21(con: sqlite3.Connection) -> None:
    """Étend les jobs batch avec run-now et annulation coopérative.

    `batch_transcription_segments` référence le parent. On reconstruit donc aussi
    cette table pendant la migration afin que sa FK continue à viser le nom
    canonique après le renommage du parent.
    """
    row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='batch_transcriptions'"
    ).fetchone()
    sql = str(row[0] or "") if row else ""
    cols = _columns(con, "batch_transcriptions") if row else set()
    needs = bool(sql) and (
        "'cancelled'" not in sql
        or "run_now" not in cols
        or "cancel_requested_at" not in cols
    )
    if not needs:
        return

    con.execute("DROP INDEX IF EXISTS idx_batch_transcriptions_session")
    con.execute("DROP INDEX IF EXISTS idx_batch_transcriptions_state")
    con.execute("DROP INDEX IF EXISTS idx_batch_segments_time")
    con.execute("ALTER TABLE batch_transcriptions RENAME TO batch_transcriptions_v20")
    con.execute("ALTER TABLE batch_transcription_segments RENAME TO batch_transcription_segments_v20")

    con.execute("""
        CREATE TABLE batch_transcriptions (
            id TEXT PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','cancelling','cancelled','completed','failed')),
            run_now INTEGER NOT NULL DEFAULT 0,
            bypassed_guards_json TEXT NOT NULL DEFAULT '[]',
            cancel_requested_at TEXT,
            cancelled_at TEXT,
            backend TEXT NOT NULL,
            model TEXT NOT NULL,
            language TEXT NOT NULL,
            config_hash TEXT NOT NULL,
            config_json TEXT NOT NULL DEFAULT '{}',
            source_hash TEXT NOT NULL,
            source_json TEXT NOT NULL DEFAULT '{}',
            markdown TEXT,
            document_id INTEGER,
            retention_lease_id TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            warnings_json TEXT NOT NULL DEFAULT '[]',
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT
        )
    """)
    con.execute("""
        INSERT INTO batch_transcriptions(
            id,session_id,state,run_now,bypassed_guards_json,cancel_requested_at,cancelled_at,
            backend,model,language,config_hash,config_json,source_hash,source_json,markdown,
            document_id,retention_lease_id,attempts,warnings_json,last_error,created_at,updated_at,
            started_at,completed_at
        )
        SELECT id,session_id,state,0,'[]',NULL,NULL,
               backend,model,language,config_hash,config_json,source_hash,source_json,markdown,
               document_id,retention_lease_id,attempts,warnings_json,last_error,created_at,updated_at,
               started_at,completed_at
        FROM batch_transcriptions_v20
    """)

    con.execute("""
        CREATE TABLE batch_transcription_segments (
            id INTEGER PRIMARY KEY,
            batch_transcription_id TEXT NOT NULL REFERENCES batch_transcriptions(id) ON DELETE CASCADE,
            archive_id INTEGER REFERENCES session_audio_archives(id) ON DELETE SET NULL,
            started_at_ms INTEGER NOT NULL,
            ended_at_ms INTEGER NOT NULL,
            text TEXT NOT NULL,
            raw_speaker TEXT,
            speaker_cluster TEXT,
            speaker_cluster_confidence REAL,
            speaker_cluster_reason TEXT,
            speaker_profile_id INTEGER REFERENCES speaker_profiles(id) ON DELETE SET NULL,
            speaker_confidence REAL,
            speaker_match_method TEXT,
            stt_engine TEXT,
            source_kind TEXT,
            source_node TEXT
        )
    """)
    con.execute("""
        INSERT INTO batch_transcription_segments(
            id,batch_transcription_id,archive_id,started_at_ms,ended_at_ms,text,raw_speaker,
            speaker_cluster,speaker_cluster_confidence,speaker_cluster_reason,speaker_profile_id,
            speaker_confidence,speaker_match_method,stt_engine,source_kind,source_node
        )
        SELECT id,batch_transcription_id,archive_id,started_at_ms,ended_at_ms,text,raw_speaker,
               speaker_cluster,speaker_cluster_confidence,speaker_cluster_reason,speaker_profile_id,
               speaker_confidence,speaker_match_method,stt_engine,source_kind,source_node
        FROM batch_transcription_segments_v20
    """)
    con.execute("DROP TABLE batch_transcription_segments_v20")
    con.execute("DROP TABLE batch_transcriptions_v20")
    con.execute("CREATE INDEX IF NOT EXISTS idx_batch_transcriptions_session ON batch_transcriptions(session_id, created_at DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_batch_transcriptions_state ON batch_transcriptions(state, created_at)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_batch_segments_time ON batch_transcription_segments(batch_transcription_id, started_at_ms)")


def _migrate_batch_recovery_v22(con: sqlite3.Connection) -> None:
    """Install stable logical keys for active batch work.

    Normal enqueue uses a stable session/config/source key. Explicit forced versions
    intentionally receive a distinct key and may coexist. Historical active
    duplicates are retained for audit but get a unique legacy suffix so migration
    itself never discards user-requested work.
    """
    rows = con.execute(
        """SELECT id,session_id,config_hash,source_hash,state,logical_key
           FROM batch_transcriptions ORDER BY created_at,id"""
    ).fetchall()
    seen_active: set[str] = set()
    for row in rows:
        base = f"{int(row['session_id'])}:{row['config_hash']}:{row['source_hash']}"
        key = str(row['logical_key'] or '').strip() or base
        if str(row['state']) in {'pending','running','cancelling'}:
            if key in seen_active:
                key = f"{base}:legacy:{row['id']}"
            seen_active.add(key)
        if str(row['logical_key'] or '') != key:
            con.execute("UPDATE batch_transcriptions SET logical_key=? WHERE id=?", (key, str(row['id'])))
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_batch_transcriptions_active_work
           ON batch_transcriptions(logical_key)
           WHERE state IN ('pending','running','cancelling')"""
    )


def _migrate_database(path: Path) -> None:
    ensure_parent(path)
    con = _connect(path)
    try:
        con.executescript(BASE_SCHEMA)
        _migrate_constrained_tables_v17(con)
        _migrate_constrained_tables_v19(con)
        _migrate_constrained_tables_v21(con)
        for table, columns in NEW_COLUMNS.items():
            existing = _columns(con, table)
            for name, ddl in columns.items():
                if name not in existing:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        _migrate_batch_recovery_v22(con)
        con.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        if not con.execute("SELECT 1 FROM schema_meta WHERE key='initialized_at'").fetchone():
            con.execute("INSERT INTO schema_meta(key, value) VALUES ('initialized_at', ?)", (now_iso(),))
        con.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('last_migrated_at', ?)", (now_iso(),))
        con.commit()
    finally:
        con.close()


