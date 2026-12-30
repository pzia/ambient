/** Types de handoff. Source de vérité: ../openapi.yaml */
export type SessionOrigin = "live_capture" | "imported_audio" | "imported_video" | "technical_probe";

export interface Page { limit: number; offset: number; total: number }
export interface CursorPage { limit:number; next_cursor:string|null; has_more:boolean }
export interface OffsetCollection<T> { items:T[]; page:Page }
export interface SessionSummary {
  id: number; origin: SessionOrigin; title: string | null; started_at: string;
  ended_at: string | null; status: string; source_metadata: Record<string, unknown>;
  segment_count: number; visible_segment_count: number; speaker_profile_count?: number;
  structure_operation_id?: string | null; superseded_by_operation_id?: string | null;
}
export interface Segment {
  id: number; started_at_ms: number; ended_at_ms: number; text: string;
  raw_text: string | null; final_text: string | null; refined_text: string | null;
  source_kind: string; source_node: string | null; speaker_raw: string | null;
  speaker_cluster: string | null; speaker_profile_id: number | null; speaker_display: string | null;
  speaker_confidence: number | null; speaker_match_method: string | null; stt_engine: string | null;
  is_duplicate: boolean; duplicate_of_segment_id: number | null; revision: number;
  parent_segment_id?: number | null; split_index?: number | null; split_operation_id?: string | null; timing_approximate?: boolean;
  structure_source_session_id?: number | null; structure_source_session_speaker?: string | null;
}
export interface Utterance {
  id: string; started_at_ms: number; ended_at_ms: number; segment_ids: number[]; text: string;
  speaker_profile_id: number | null; speaker_cluster: string | null; speaker_display: string | null;
  speaker_confidence: number | null; source_kind: string; source_node: string | null;
}
export interface SessionSpeaker {
  speaker_cluster: string; display_name: string; speaker_profile_id: number | null;
  segment_count: number; duration_ms: number; sample_segment_ids: number[];
  raw_labels: string[]; match_methods: string[]; cluster_confidence: number | null; rejected_profile_ids: number[];
}
export interface SpeakerProfile {
  id: number; display_name: string | null; status: "unknown" | "confirmed" | "rejected" | "merged" | "reset";
  consent_status: string; created_at: string; updated_at: string;
  embedding_count?: number; session_count?: number; last_embedding_at?: string | null;
}
export interface ApiError { error: { code: string; message: string; request_id: string; details?: unknown } }

export interface SpeakerUnidentifyResult {
  session_id: number; speaker_cluster: string; previous_profile_ids: number[];
  rejected_profile_ids: number[]; updated_segments: number; deactivated_embeddings: number;
  already_unidentified: boolean;
}

export interface SessionSpeakerAudioSample {
  id: number; session_id: number; segment_id: number | null;
  raw_speaker: string | null; speaker_cluster: string | null;
  duration_ms: number; quality: number | null; source_kind: string | null; created_at: string;
}
export interface AudioPreviewLease {
  preview_id: string; audio_url: string; expires_at: string;
  pre_margin_ms: number; post_margin_ms: number;
}
export interface AudioPreviewRelease { preview_id: string; state: string; idempotent: boolean }

// API 1.3.0
export type SttMode = "active" | "record-only";
export interface SttStatus { stt_mode: SttMode; provider_block: Record<string, unknown> | null; queue: Record<string, number>; }
export interface SpeakerMergeRequest { target_profile_id: number; }
export interface SpeakerMergeResult { operation_id: string; operation: "merge"; source_profile_id: number; target_profile_id: number; moved_segments: number; moved_embeddings: number; moved_rejections: number; undo_available: boolean; }
export interface SpeakerSplitRequest { session_id: number; speaker_cluster: string; display_name?: string | null; }
export interface SpeakerSplitResult { operation_id: string; operation: "split"; source_profile_id: number; new_profile_id: number; session_id: number; speaker_cluster: string; moved_segments: number; moved_embeddings: number; undo_available: boolean; }
export interface SpeakerOperation { id: string; operation_type: "merge" | "split"; status: "active" | "undone"; source_profile_id?: number | null; target_profile_id?: number | null; created_profile_id?: number | null; created_at: string; undone_at?: string | null; undo_available: boolean; }

// API 1.4.0
export type AttachmentKind = "source_document" | "user_note" | "agenda" | "participants";
export interface SessionAttachment { id:number; session_id:number; filename:string; mime_type:string|null; kind:AttachmentKind|string; sha256:string; size_bytes:number; extraction_status:"ready"|"unsupported"|"empty"|"error"|string; extraction_error:string|null; enabled_for_llm:boolean|number; created_at:string; }
export interface AttachmentUploadRequest { filename:string; content_base64:string; mime_type?:string; kind?:AttachmentKind; enabled_for_llm?:boolean; }
export interface SpeakerIdentitySuggestion { id:number; session_id:number; speaker_cluster:string; candidate_profile_id:number; candidate_display_name:string|null; text_score:number; acoustic_score:number|null; combined_score:number; reasons:string[]; evidence:string[]; provider_name:string; model:string; prompt_version:string; created_at:string; }
export type SessionDocumentMode = "conversation" | "summary" | "batch_transcript";
export type SessionDocumentVariant = "generated" | "raw" | "cleaned";
export interface SessionDocument { id:number; session_id:number; mode:SessionDocumentMode; variant:SessionDocumentVariant; markdown?:string; provider_name:string; model:string; prompt_hash:string; source_hash:string; attachment_ids:number[]; filename?:string|null; batch_transcription_id?:string|null; download_url?:string; created_at:string; reused?:boolean; }


// API 1.5.0
export interface SessionCreateRequest { title?: string | null; replace_active?: boolean }
export interface SessionCreateResult { id:number; origin:"live_capture"; status:"open"; title?:string|null; started_at:string; replaced_session_id?:number|null }
export interface SessionDeleteResult { session_id:number; deleted:boolean; deleted_objects:Record<string,number>; deleted_files:number; preserved_embedding_ids:number[]; invalidated_speaker_operations:string[] }
export interface SpeakerDuplicateCandidate { profile_a_id:number; profile_b_id:number; acoustic_score:number; device_count:number; action:"review-merge" }


// API 1.6.0
export interface SegmentSplitPart { text:string; speaker_profile_id?:number|null; speaker_cluster?:string|null }
export interface SegmentSplitRequest { parts:SegmentSplitPart[] }
export interface SegmentSplitResult { operation_id:string; session_id:number; parent_segment_id:number; child_segment_ids:number[]; timing_approximate:boolean }
export interface SpeakerRematchRequest { threshold?:number; min_margin?:number; dry_run?:boolean }
export type SpeakerRematchSuggestionStatus = "proposed" | "accepted" | "rejected" | "stale";
export interface SpeakerRematchSuggestion {
  id:number; run_id:string; session_id:number; speaker_cluster:string; candidate_profile_id:number; candidate_display_name?:string|null;
  acoustic_score:number; text_score?:number|null; combined_score:number; margin?:number|null; observation_count:number; device_count:number;
  evidence:Record<string,unknown>; status:SpeakerRematchSuggestionStatus; created_at?:string|null;
}
export interface SpeakerPruneCandidate { id:number; created_at:string; updated_at:string; segment_count:number; embedding_count:number; active_operation_count:number; human_segment_count:number; safe:boolean }
export interface SpeakerPruneRequest { profile_ids:number[]; dry_run?:boolean }

// API 1.7.0
export type SpeakerRecognitionBackend = "portable" | "hybrid" | "neural";
export interface SpeakerNeuralStatus { backend:string; model:string; model_id:string; package_installed:boolean; model_cached:boolean; allow_download:boolean; ready:boolean; install_hint:string; download_is_explicit:boolean }
export interface SpeakerModelCalibration { model:string; recommended_threshold:number; recommended_margin:number; same_pairs:number; different_pairs:number; cross_device_same_pairs:number; created_at:string }
export interface SpeakerRecognitionStatus {
  backend:SpeakerRecognitionBackend|string; portable_model:string; neural:SpeakerNeuralStatus;
  learning_generation?:number; historical_samples_excluded?:number; last_reset?:Record<string,unknown>|null;
  models:Array<Record<string,unknown>>; unresolved_models:Array<Record<string,unknown>>; calibrations:SpeakerModelCalibration[];
}
export interface SpeakerBenchmarkRequest { model?:string; persist?:boolean }
export interface SpeakerBenchmarkResult { model:string; profiles:number; embedding_count:number; same_pairs:number; different_pairs:number; cross_device_same_pairs:number; recommended_threshold:number; recommended_margin:number; far:number; frr:number; sufficient:boolean; [key:string]:unknown }
export interface SpeakerNeuralReindexRequest { model?:string; dry_run?:boolean; limit?:number }
export interface SpeakerNeuralReindexResult { dry_run:boolean; model:string; ready?:boolean; eligible:number; embedded?:number; profile_embeddings?:number; unresolved_observations?:number; errors?:number; [key:string]:unknown }
export interface SpeakerDuplicateCandidateV17 extends SpeakerDuplicateCandidate { profile_a_name?:string|null; profile_b_name?:string|null; combined_score:number; text_score?:number|null; session_count:number; evidence_count:number; model_scores:Array<Record<string,unknown>>; automatic_merge:false }

// API 1.8.0
export type AudioRetentionMode = "none" | "rolling" | "flagged-only" | "all";
export interface SessionAudioArchive {
  id:number; session_id:number; stream_id:number|null; source_kind:string|null; source_node:string|null; source_key?:string|null;
  started_at:string; ended_at:string|null; duration_ms:number; size_bytes:number;
  state:"recording"|"retained"|"deleted"|"error"; available:boolean; preview_endpoint:string|null;
}
export interface SessionAudioStatus {
  session_id:number; mode:AudioRetentionMode; keep_audio:boolean; audio_retained:boolean;
  retention_protected?:boolean; retention_protection_reasons?:string[];
  total_bytes:number; total_duration_ms:number; archives:SessionAudioArchive[];
}
export interface AudioRetentionStatus {
  mode:AudioRetentionMode|string; root:string; keep_sessions:number; max_age_days:number; max_disk_mb:number;
  archives:number; bytes:number; duration_ms:number; sessions:number;
}
export interface StorageStatus {
  data_root:string; database_path:string; event_log_path:string; retained_audio_path:string;
  exists:boolean; files:number; bytes:number;
}
export interface SessionAudioPreviewLease extends AudioPreviewLease { archive_id:number }

// API 1.9.0
export type SttBackendId = "provider" | "local_whisper" | "local_moss" | "local_vosk";
export interface SttCapabilities {
  timestamps:boolean; word_timestamps:boolean; diarization:boolean;
  language_detection:boolean; streaming:boolean; hotwords:boolean;
}
export interface SttBackendDescriptor {
  id:SttBackendId; kind:string; selected:boolean; configured:boolean;
  available?:boolean|null; ready?:boolean|null; runtime?:string|null;
  model?:string|null; provider?:string|null; base_url?:string|null;
  device?:string|null; compute_type?:string|null; allow_download?:boolean|null;
  model_loaded?:boolean|null; response_format?:string|null; max_new_tokens?:number|null;
  binary?:string|null; model_path?:string|null; threads?:number|null;
  last_error?:string|null; last_success_at?:string|null; last_duration_ms?:number|null;
  capabilities:SttCapabilities;
  [key:string]:unknown;
}
export interface SttBackendCatalog { selected:SttBackendId; items:SttBackendDescriptor[] }
export interface SttStatusV19 extends SttStatus { backend:SttBackendId; backend_status:SttBackendDescriptor|null }

// API 1.10.0
export type DiarizationBackendId = "off" | "sherpa_onnx";
export interface DiarizationCapabilities {
  offline:boolean; speaker_intervals:boolean; confidence:boolean;
}
export interface DiarizationBackendDescriptor {
  id:DiarizationBackendId; kind:string; selected:boolean; configured:boolean;
  available?:boolean|null; ready?:boolean|null; runtime?:string|null;
  binary?:string|null; segmentation_model?:string|null; embedding_model?:string|null;
  num_clusters?:number|null; cluster_threshold?:number|null; required?:boolean|null;
  last_error?:string|null; last_success_at?:string|null; last_duration_ms?:number|null;
  capabilities:DiarizationCapabilities;
  [key:string]:unknown;
}
export interface DiarizationBackendCatalog { selected:DiarizationBackendId; items:DiarizationBackendDescriptor[] }
export interface DiarizationStatus { backend:DiarizationBackendId; required:boolean; backend_status:DiarizationBackendDescriptor|null }
export interface SttBackendDescriptorV110 extends SttBackendDescriptor {
  binary?:string|null; model_path?:string|null; threads?:number|null; last_duration_ms?:number|null;
}
export interface HealthV110 {
  ok:boolean; api_version:string; backend_version:string; daemon_running:boolean; paused:boolean;
  stt_mode:SttMode; stt_backend:SttBackendId; stt_backend_status:SttBackendDescriptorV110|null;
  diarization_backend:DiarizationBackendId; diarization_backend_status:DiarizationBackendDescriptor|null;
  provider_block:Record<string,unknown>|null; provider_network_route:Record<string,unknown>|null;
  queue:Record<string,number>; [key:string]:unknown;
}


// API 1.11.0
export type ProviderQuotaStatus = "ok" | "warning" | "exhausted" | "unknown";
export interface ProviderQuota {
  provider_name:string; service:"stt"|"llm"; period:string|null; unit:string|null; used:number|null; limit:number|null; remaining:number|null;
  resets_at:string|null; status:ProviderQuotaStatus; provenance:"response_headers"|"provider_block"|"unavailable";
  freshness_at:string|null; provider_block_kind?:string|null;
}
export interface ProviderQuotaList { items:ProviderQuota[] }
export interface SpeakerAssignmentConstraint { speaker_profile_id:number; reason:string; source_method:string|null; updated_at:string }
export interface SpeakerProfileAssignment {
  session_id:number; session_title:string|null; session_started_at:string; session_ended_at:string|null; speaker_cluster:string;
  segment_count:number; duration_ms:number; min_confidence:number|null; max_confidence:number|null; methods:string[];
  provenance:"human"|"automatic"; preview_available:boolean; sample_ids:number[]; constraints:SpeakerAssignmentConstraint[];
}
export interface SpeakerProfileAssignments { speaker_profile_id:number; items:SpeakerProfileAssignment[]; page:Page }
export type AudioReprocessProcessing = "stt"|"diarization"|"full";
export type AudioReprocessStrategy = "append"|"replace"|"revision";
export interface AudioReprocessRequest { archive_ids?:number[]|null; source_keys?:string[]|null; range_start_ms?:number|null; range_end_ms?:number|null; processing?:AudioReprocessProcessing; strategy?:AudioReprocessStrategy; idempotency_key?:string|null; dry_run?:boolean }
export interface AudioReprocessPlan { session_id:number; archive_ids:number[]; source_keys?:string[]|null; processing:AudioReprocessProcessing; strategy:AudioReprocessStrategy; range_start_ms:number|null; range_end_ms:number|null; effective_range:{start_ms:number;end_ms:number}; affected_segment_ids:number[]; affected_segment_count:number; destructive:boolean; will_add_segments:boolean; will_update_speakers:boolean }
export interface AudioReprocessProvenance { source:"retained-session-audio"; job_id:string }
export interface AudioReprocessResult { job_id:string; session_id:number; processing:AudioReprocessProcessing; strategy:AudioReprocessStrategy; archive_ids:number[]; created_segment_ids:number[]; duplicate_segment_ids:number[]; superseded_segment_ids:number[]; updated_segment_ids:number[]; warnings:string[]; provenance:AudioReprocessProvenance }
export interface AudioReprocessJob { id:string; session_id:number; processing_job_id:number|null; state:"pending"|"running"|"cancelling"|"cancelled"|"completed"|"failed"; progress:number; idempotency_key:string|null; request:Record<string,unknown>; result:Partial<AudioReprocessResult>; last_error:string|null; cancel_requested_at?:string|null; cancelled_at?:string|null; created_at:string; updated_at:string; completed_at:string|null }
export interface AudioReprocessDryRun { dry_run:true; plan:AudioReprocessPlan }
export interface SpeakerSegmentReassignmentRequest { segment_ids:number[]; target_speaker_cluster?:string|null; target_profile_id?:number|null }
export interface SpeakerSegmentReassignmentResult { operation_id:string; operation_type:"segment-speaker-reassignment"; session_id:number; segment_ids:number[]; source_speaker_cluster:string|null; target_speaker_cluster:string; target_profile_id:number|null; undo_available:boolean }
export interface SpeakerSegmentReassignmentOperation { operation_id:string; operation_type:"segment-speaker-reassignment"; session_id:number; status:"active"|"undone"; segment_ids:number[]; source_speaker_cluster:string|null; target_speaker_cluster:string; target_profile_id:number|null; created_at:string; undone_at:string|null; undo_available:boolean }
export interface SpeakerSegmentReassignmentUndo { operation_id:string; undone:boolean; idempotent:boolean; undo_available:boolean; segment_ids?:number[] }
export interface SegmentV111 extends Segment { reprocess_job_id?:string|null; source_audio_archive_id?:number|null }

// API 1.12.0
export interface SessionProfileUnidentifyResult {
  session_id:number; speaker_profile_id:number; speaker_clusters:string[];
  updated_segments:number; deactivated_embeddings:number; already_absent:boolean;
}
export interface SttComparisonTarget {
  id:string; backend:SttBackendId; provider:string|null; model:string|null; language:string;
  response_format:string; source:"configured_backend"|"speech.models"; active:boolean;
}
export interface SttComparisonTargets { items:SttComparisonTarget[] }
export interface SttComparisonRequest {
  audio_archive_id:number; range_start_ms?:number|null; range_end_ms?:number|null;
  target_ids?:string[]|null; reference_text?:string|null; repetitions?:number; warmup?:boolean;
}
export interface SttComparisonResultItem extends SttComparisonTarget {
  state:"completed"|"failed"; text:string; segments:Array<Record<string,unknown>>;
  load_ms?:number|null; warmup?:boolean; repetitions?:number; latency_runs_ms?:number[];
  latency_ms:number|null; latency_median_ms?:number|null; total_elapsed_ms?:number|null; rtf:number|null; word_count?:number; char_count?:number;
  speaker_labels?:string[]; engine?:string; wer?:number|null; cer?:number|null; error:string|null;
}
export interface SttPairwiseComparison {
  left_id:string; right_id:string; word_agreement:number|null; word_edit_distance:number;
}
export interface SttComparisonResult {
  audio:Record<string,unknown>; benchmark?:Record<string,unknown>; reference_provided:boolean; targets:string[];
  ranking?:{speed:string[];quality_then_speed:string[]}; results:SttComparisonResultItem[]; pairwise:SttPairwiseComparison[];
  completed_count:number; failed_count:number;
}
export interface SttComparisonJob {
  id:string; session_id:number|null; processing_job_id:number|null;
  state:"pending"|"running"|"completed"|"failed"; progress:number;
  request:Record<string,unknown>; result:Partial<SttComparisonResult>;
  last_error:string|null; created_at:string; updated_at:string; completed_at:string|null;
}


// API 1.13.0
export interface SessionContinueRequest { replace_active?:boolean }
export interface SessionContinueResult {
  id:number; origin:"live_capture"; status:"open"; title?:string|null;
  started_at:string; ended_at:null; continued_at:string;
  previous_ended_at:string|null; replaced_session_id:number|null;
}
export type AudioReprocessJobState = "pending"|"running"|"cancelling"|"cancelled"|"completed"|"failed";

// API 1.14.0
export interface CaptureSource {
  key:string; kind:"microphone"|"system-monitor"; direction:"input"|"output"; endpoint_name:string;
  device_key?:string; device_label?:string; default?:boolean; preference:boolean|null; effective_enabled:boolean;
}
export interface CaptureSourceInventory { items:CaptureSource[]; active_targets:Array<Record<string,unknown>> }
export interface CaptureSourcePreference { key:string; enabled:boolean }
export interface CaptureSourcePreferencePatch { preferences:CaptureSourcePreference[] }
export interface CaptureSourcePreferencesResponse { preferences:Record<string,boolean>; items:CaptureSource[] }
export interface SttRoutingStatus {
  mode:"fixed"|"hybrid"; active_route:string; reason?:string|null;
  thresholds:{offload_after_audio_seconds:number;offload_after_oldest_seconds:number;recover_below_audio_seconds:number;[key:string]:number};
  backlog:{pending_chunks:number;pending_audio_seconds:number;running_chunks?:number;running_audio_seconds?:number;work_audio_seconds?:number;oldest_pending_age_seconds:number;oldest_pending_at:string|null};
  local?:SttBackendDescriptor|null; overflow?:SttBackendDescriptor|null; overflow_config_error?:string|null;
}
export interface StorageStatusV114 extends StorageStatus {
  hot_root:string; archive_root:string; retained_audio_staging_path:string; archive_on_close:boolean;
}

// API 1.15.0 — CCR-028
export interface SttHallucinationGuardThresholds {
  max_avg_word_probability:number;
  min_no_speech_probability:number;
  max_avg_logprob:number;
  max_speech_ratio:number;
}
export type SttHallucinationDiscardedReason = "known_whisper_hallucination"|"non_lexical_output";
export interface SttHallucinationSuppressionEvent {
  id:number; session_id?:number|null; stream_id?:number|null; occurred_at:string; job_id?:number|string|null;
  stt_engine?:string|null; source_kind?:string|null; source_node?:string|null;
  discarded_reason:SttHallucinationDiscardedReason; pattern_id?:string|null; text:string;
  start?:number|null; end?:number|null; signals?:Record<string,unknown>;
}
export interface SttHallucinationGuardStatus {
  enabled:boolean; mode:"known-pattern-plus-weak-signal"|"known-pattern"; drop_non_lexical:boolean;
  session_id?:number|null; thresholds:SttHallucinationGuardThresholds;
  suppressed_segments:number; suppressed_chunks:number;
  by_reason:Record<string,number>; by_pattern:Record<string,number>;
  recent:SttHallucinationSuppressionEvent[];
}

// API 1.16.0 — CCR-029
export interface SttRoutingStatsBucket {
  chunks:number; audio_seconds:number; input_audio_seconds:number;
  words:number; chars:number; text_metric_chunks:number;
  latency_ms:number; avg_latency_ms:number|null; realtime_factor:number|null;
}
export interface SttRoutingStatsPercentages {
  overflow_chunks:number|null; overflow_audio:number|null;
  overflow_words:number|null; overflow_chars:number|null;
}
export interface SttRoutingTextMetricsCoverage {
  complete:boolean; coverage_chunks:number; missing_chunks:number; coverage_percent:number|null;
}
export interface SttRoutingStatsEvent {
  id:number; session_id:number|null; stream_id:number|null; occurred_at:string; job_id?:number|string|null;
  route:string; reason:string; engine?:string|null; audio_seconds:number; input_audio_seconds:number;
  words:number|null; chars:number|null; latency_ms:number; realtime_factor:number|null;
}
export interface SttRoutingStats {
  mode:"fixed"|"hybrid"; overflow_provider:string; session_id:number|null;
  total:{chunks:number;audio_seconds:number;input_audio_seconds:number;words:number;chars:number;text_metric_chunks:number};
  local:SttRoutingStatsBucket; overflow:SttRoutingStatsBucket; other:SttRoutingStatsBucket;
  percentages:SttRoutingStatsPercentages; text_metrics:SttRoutingTextMetricsCoverage;
  route_reasons:Record<string,number>; overflow_reasons:Record<string,number>;
  transitions:{to_overflow:number;to_local:number}; recent:SttRoutingStatsEvent[];
}


// API 1.18.0 — CCR-030..035
export type BatchTranscriptionState = "pending" | "running" | "cancelling" | "cancelled" | "completed" | "failed";
export type BatchCleanupState = "disabled" | "pending" | "running" | "completed" | "failed";
export interface BatchPressure { open_sessions:number; processing_jobs:number; batch_pending:number; batch_running:number; batch_cancelling?:number; batch_cancelled?:number; batch_completed:number; batch_failed:number; }
export interface BatchTranscriptionSegment {
  id:number; batch_transcription_id:string; archive_id:number|null; started_at_ms:number; ended_at_ms:number; text:string; raw_speaker:string|null;
  speaker_cluster:string|null; speaker_cluster_confidence:number|null; speaker_cluster_reason:string|null; speaker_profile_id:number|null; speaker_confidence:number|null;
  speaker_match_method:string|null; stt_engine:string|null; source_kind:string|null; source_node:string|null;
}
export interface BatchTranscription {
  id:string; session_id:number; state:BatchTranscriptionState; backend:string; model:string; display_name:string; language:string; config_hash:string; config:Record<string,unknown>;
  source_hash:string; source:Record<string,unknown>; markdown?:string|null; raw_markdown?:string|null; document_id?:number|null; raw_document_id?:number|null; cleanup_document_id?:number|null;
  cleanup_state?:BatchCleanupState; cleanup_attempts?:number; cleanup_provider?:string|null; cleanup_model?:string|null; cleanup_last_error?:string|null; cleanup_next_attempt_at?:string|null; cleanup_updated_at?:string|null;
  retention_lease_id?:string|null; attempts:number; warnings:string[];
  last_error?:string|null; created_at:string; updated_at:string; started_at?:string|null; completed_at?:string|null; segment_count?:number; reused?:boolean; segments?:BatchTranscriptionSegment[];
  run_now?:boolean|number; bypassed_guards?:string[]; cancel_requested_at?:string|null; cancelled_at?:string|null; cancel_requested?:boolean; previous_state?:string;
  logical_key?:string|null; recovered_after_restart?:boolean|number; recovery_count?:number; recovered_at?:string|null;
  progress?:number|null; audio_total_seconds?:number|null; audio_processed_seconds?:number|null; audio_remaining_seconds?:number|null; eta_seconds?:number|null;
  current_chunk?:number|null; chunk_count?:number|null; effective_rtf?:number|null; processing_elapsed_seconds?:number|null;
}
export interface BatchConfigSource { path:string|null; loaded_at:string|null; loaded_mtime_ns:number|null; current_mtime_ns:number|null; stale:boolean; }
export type BatchScheduleMode = "closed" | "guarded" | "unrestricted";
export type BatchBlockReason = "none" | "outside_window" | "live_session_open" | "processing_queue_busy";
export interface BatchSchedule { guarded_windows:string[]; unrestricted_windows:string[]; active_mode:BatchScheduleMode; block_reason:BatchBlockReason; legacy_windows_in_use:boolean; }
export interface BatchStatus { enabled:boolean; auto_enqueue_closed_sessions:boolean; auto_reprocess_completed_sessions:boolean; window_open:boolean; windows:string[]; schedule:BatchSchedule; timezone:string; pause_when_live_session_open:boolean; require_idle_processing_queue:boolean; pressure:BatchPressure; stt:Record<string,unknown>; config_source:BatchConfigSource; recent:BatchTranscription[]; }
export interface BatchComparisonChange { type:"replace"|"delete"|"insert"; live:string; batch:string; live_range:[number,number]; batch_range:[number,number]; }
export interface BatchComparison { batch_id:string; session_id:number; batch_state:string; live_word_count:number; batch_word_count:number; word_edit_distance:number; word_agreement:number; change_count:number; changes:BatchComparisonChange[]; changes_truncated:boolean; can_promote:boolean; }
export interface BatchPromotionRequest { dry_run?:boolean; }
export interface BatchPromotionResult { batch_id:string; session_id:number; strategy:"revision"; superseded_segment_count:number; new_segment_count:number; revision:number; dry_run:boolean; created_segment_ids?:number[]; promoted?:boolean; }
export interface BatchEnqueueRequest { session_ids?:number[]; force?:boolean; limit?:number; }
export interface BatchEnqueueAllResult { created:BatchTranscription[]; skipped:Array<{session_id:number;reason:string;batch_id?:string|null}>; created_count:number; skipped_count:number; }
export interface BatchEnqueueSelectedResult { created:BatchTranscription[]; errors:Array<{session_id:number|string;error:string}>; }

// API 1.19.0 — CCR-036/037
export type SttSelectionScope = "live" | "batch";
export interface SttSelectionScopeState { model_id:string|null; backend:SttBackendId; provider:string|null; model:string; }
export interface SttSelectionStatus { live:SttSelectionScopeState; batch:SttSelectionScopeState; restart_required:boolean; }
export interface SttModelDescriptor {
  id:string; display_name:string; backend:SttBackendId; provider:string|null; model:string|null; language:string; response_format:string; source:string;
  scopes:SttSelectionScope[]; active:{live:boolean;batch:boolean}; configured:boolean; available:boolean|null; ready:boolean|null; selectable:boolean;
}
export interface SttModelCatalog { active:{live:string|null;batch:string|null}; items:SttModelDescriptor[]; }
export interface SttSelectionRequest { scope:SttSelectionScope; model_id:string; }
export interface SttSelectionResult {
  scope:SttSelectionScope; model_id:string; display_name:string; backend:SttBackendId; provider:string|null; model:string;
  persisted:boolean; config_path:string; restart_required:boolean; restart_components:string[];
}

// API 1.20.0 — CCR-038/039
export interface SessionStructureSidePreview { segment_count:number; duration_ms:number; audio_available:boolean; }
export interface SessionSplitRequest { before_segment_id:number; dry_run?:boolean; left_title?:string|null; right_title?:string|null; }
export interface SessionSplitResult {
  operation_id?:string|null; operation?:"split"; dry_run:boolean; source_session_id:number; before_segment_id:number; cut_at_ms:number;
  left?:SessionStructureSidePreview; right?:SessionStructureSidePreview; result_session_ids?:number[]; left_session_id?:number|null; right_session_id?:number|null;
  documents_preserved_on_source?:number; attachments_preserved_on_source?:number; batch_transcriptions_preserved_on_source?:number;
  audio_archives_created?:number; new_batch_required?:boolean; warnings?:string[]; audio?:Record<string,unknown>;
}
export interface SessionMergeRequest { session_ids:[number,number]; order?:[number,number]; dry_run?:boolean; title?:string|null; }
export interface SessionMergeResult {
  operation_id?:string|null; operation?:"merge"; dry_run:boolean; session_ids?:number[]; source_session_ids?:number[]; order?:number[];
  compatible?:boolean; incompatibilities?:string[]; result?:Record<string,unknown>; result_session_id?:number|null; result_session_ids?:number[];
  segment_count?:number; audio_archives_created?:number; documents_preserved_on_sources?:number; attachments_preserved_on_sources?:number;
  batch_transcriptions_preserved_on_sources?:number; new_batch_required?:boolean; warnings?:string[]; audio?:Record<string,unknown>;
  pending_batch_jobs_to_cancel?:Array<{session_id:number;job_id:string;state:"pending"}>; pending_batch_jobs_cancelled?:string[];
  new_batch_will_be_enqueued?:boolean; new_batch?:{id?:string;state?:BatchTranscriptionState;reused?:boolean}|null;
}
export interface SessionStructureOperation {
  id:string; operation_type:"split"|"merge"; state:"completed"|"failed"; source_session_ids:number[]; result_session_ids:number[];
  payload?:Record<string,unknown>; result?:Record<string,unknown>; created_at:string; completed_at?:string|null; last_error?:string|null;
}
export type SpeakerRecognitionResetScope = "acoustic" | "full";
export interface SpeakerRecognitionResetRequest { scope?:SpeakerRecognitionResetScope; dry_run?:boolean; }
export interface SpeakerRecognitionResetResult {
  reset_id?:string|null; scope:SpeakerRecognitionResetScope; dry_run:boolean; generation_before:number; generation_after:number;
  profiles_preserved?:number; profiles_removed?:number; assignments_removed?:number; embeddings_invalidated:number; observations_invalidated:number;
  samples_retained:number; samples_excluded_from_learning:number; calibrations_reset?:number; aliases_removed?:number; restart_required:boolean; restart_components:string[];
}


// API 1.21.0 — CCR-040..045
export interface CaptureState {
  recording_enabled:boolean; live_transcription_preference:boolean; live_transcription_active:boolean; updated_at?:string|null;
}
export interface CaptureStatePatch { recording_enabled?:boolean; live_transcription_preference?:boolean; }
export interface BatchRunNowRequest { session_id:number; force_new_version?:boolean; }
export interface BatchCancelResult extends BatchTranscription { cancel_requested?:boolean; previous_state?:string; }
export interface ApiBenchmarkLatency { min:number; p50:number; p95:number; p99:number; max:number; }
export interface ApiBenchmarkEndpoint { method:"GET"; target:string; status:number; iterations:number; response_bytes:number; latency_ms:ApiBenchmarkLatency; }
export interface ApiBenchmarkReport { schema:"ambient.api-benchmark.v1"; mode:"in_process_dispatch"; iterations:number; warmup:number; endpoints:ApiBenchmarkEndpoint[]; ranking_by_p95:string[]; }


// API 1.22.0 — CCR-046 scalable collection pagination
export interface TranscriptPageResponse {
  session_id:number; view:"utterances"|"segments"; items:Array<Utterance|Segment>; page:CursorPage;
}
export interface TranscriptLegacyResponse { session_id:number; view:"utterances"|"segments"; items:Array<Utterance|Segment>; }
export interface SearchPageResponse extends OffsetCollection<Record<string,unknown>> { query:string }
export interface SessionCollectionPage<T> extends OffsetCollection<T> { session_id:number }
export interface SpeakerSamplesPage extends OffsetCollection<Record<string,unknown>> { speaker_profile_id:number }

// API 1.23.0 — CCR-047 HTTP caching / conditional requests
// Aucun nouveau payload métier : Cache-Control/ETag/304 sont contractés via OpenAPI.

// API 1.24.0 — CCR-054 safe batch recovery
export interface BatchRecoveryMetadata { logical_key:string|null; recovered_after_restart:boolean|number; recovery_count:number; recovered_at:string|null; }

// API 1.29.0 — CCR-063..065 document jobs / batch post-processing
export type DocumentGenerationJobState = "pending" | "running" | "retry_wait" | "completed" | "failed" | "cancelled";
export interface DocumentGenerationJob {
  id:string; session_id:number; mode:"conversation"|"summary"; state:DocumentGenerationJobState;
  source_hash:string; force:boolean; batch_transcription_id?:string|null;
  provider_name?:string|null; model?:string|null; document_id?:number|null; attempts:number;
  next_attempt_at?:string|null; last_error?:string|null; attachment_ids:number[];
  created_at:string; updated_at:string; started_at?:string|null; completed_at?:string|null;
  deduplicated?:boolean; reused?:boolean;
}
export interface DocumentGenerationRequest { mode:"conversation"|"summary"; prompt?:string; force?:boolean; }
export interface DocumentGenerationJobCollection { session_id:number; items:DocumentGenerationJob[]; total:number; limit:number; offset:number; }
