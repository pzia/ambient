export class AmbientApiError extends Error {
  constructor(message, { code = "http_error", requestId, details, status } = {}) {
    super(message);
    this.name = "AmbientApiError";
    this.code = code;
    this.requestId = requestId;
    this.details = details;
    this.status = status;
  }
}

async function ambientFetch(path, init = {}) {
  if (!path.startsWith("/api/v1/")) {
    throw new Error(`Chemin API refusé: ${path}`);
  }
  const headers = new Headers(init.headers || {});
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  headers.set("Accept", "application/json");
  const response = await fetch(path, { ...init, headers });
  const requestHeaderId = response.headers.get("X-Request-ID") || undefined;
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const requestId = payload?.error?.request_id || requestHeaderId;
    const err = new AmbientApiError(payload?.error?.message || `Erreur HTTP ${response.status}`, {
      code: payload?.error?.code || "http_error",
      requestId,
      details: payload?.error?.details,
      status: response.status,
    });
    console.error("[ambient-api]", { code: err.code, requestId: err.requestId, status: err.status, details: err.details });
    throw err;
  }
  if (response.status === 204) return undefined;
  return response.json();
}

async function ambientDownload(path, init = {}) {
  if (!path.startsWith("/api/v1/")) {
    throw new Error(`Chemin API refusé: ${path}`);
  }
  const headers = new Headers(init.headers || {});
  headers.set("Accept", "text/markdown");
  const response = await fetch(path, { ...init, headers });
  const requestHeaderId = response.headers.get("X-Request-ID") || undefined;
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const requestId = payload?.error?.request_id || requestHeaderId;
    const err = new AmbientApiError(payload?.error?.message || `Erreur HTTP ${response.status}`, {
      code: payload?.error?.code || "http_error",
      requestId,
      details: payload?.error?.details,
      status: response.status,
    });
    console.error("[ambient-api]", { code: err.code, requestId: err.requestId, status: err.status, details: err.details });
    throw err;
  }
  const disposition = response.headers.get("Content-Disposition") || "";
  const encodedName = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  const simpleName = disposition.match(/filename="?([^";]+)"?/i)?.[1];
  let filename = simpleName || "download.md";
  if (encodedName) {
    try { filename = decodeURIComponent(encodedName); } catch { filename = encodedName; }
  }
  return { blob: await response.blob(), filename, requestId: requestHeaderId };
}

export const api = {
  // Runtime et sessions
  health: () => ambientFetch("/api/v1/health"),
  status: () => ambientFetch("/api/v1/status"),
  sessions: (params = {}) => ambientFetch(`/api/v1/sessions${query(params)}`),
  createSession: (payload = {}) => ambientFetch("/api/v1/sessions", { method: "POST", body: JSON.stringify(payload) }),
  continueSession: (id, payload = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/continue`, { method: "POST", body: JSON.stringify(payload) }),
  session: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}`),
  renameSession: (id, title) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  deleteSession: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  splitSession: (id, payload) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/split`, { method: "POST", body: JSON.stringify(payload) }),
  mergeSessions: (payload) => ambientFetch("/api/v1/sessions/merge", { method: "POST", body: JSON.stringify(payload) }),
  sessionStructureOperations: (params = {}) => ambientFetch(`/api/v1/session-structure-operations${query(params)}`),
  sessionStructureOperation: (operationId) => ambientFetch(`/api/v1/session-structure-operations/${encodeURIComponent(operationId)}`),
  transcript: (id, view = "utterances", params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/transcript${query({ view, ...params })}`),
  downloadRawTranscriptMarkdown: (id, timestamps = true) => ambientDownload(`/api/v1/sessions/${encodeURIComponent(id)}/transcript.md${query({ timestamps: timestamps ? undefined : false })}`),
  sessionSpeakers: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speakers`),
  reconcileSpeakers: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speakers/reconcile`, { method: "POST" }),
  matchSpeaker: (id, payload) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-matches`, { method: "POST", body: JSON.stringify(payload) }),
  unidentifySpeaker: (id, speakerCluster) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-matches/${encodeURIComponent(speakerCluster)}`, { method: "DELETE" }),
  unidentifySessionProfile: (id, profileId) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-profile-assignments/${encodeURIComponent(profileId)}`, { method: "DELETE" }),
  refineSession: (id, force = false) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/refine`, { method: "POST", body: JSON.stringify({ force }) }),
  // Profils et corrections speaker
  speakers: (params = {}) => ambientFetch(`/api/v1/speakers${query(params)}`),
  duplicateSpeakerCandidates: (limit = 100) => ambientFetch(`/api/v1/speaker-duplicate-candidates${query({ limit })}`),
  speaker: (id) => ambientFetch(`/api/v1/speakers/${encodeURIComponent(id)}`),
  renameSpeaker: (id, displayName) => ambientFetch(`/api/v1/speakers/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ display_name: displayName }) }),
  speakerSamples: (id, limit = 20) => ambientFetch(`/api/v1/speakers/${encodeURIComponent(id)}/samples${query({ limit })}`),
  sessionSpeakerAudioSamples: (id, speakerCluster) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speakers/${encodeURIComponent(speakerCluster)}/samples`),
  startAudioPreview: (id, sampleId) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-samples/${encodeURIComponent(sampleId)}/preview`, { method: "POST" }),
  endAudioPreview: (previewId) => ambientFetch(`/api/v1/audio-previews/${encodeURIComponent(previewId)}`, { method: "DELETE" }),
  mergeSpeaker: (sourceProfileId, targetProfileId) => ambientFetch(`/api/v1/speakers/${encodeURIComponent(sourceProfileId)}/merge`, { method: "POST", body: JSON.stringify({ target_profile_id: targetProfileId }) }),
  splitSpeaker: (profileId, payload) => ambientFetch(`/api/v1/speakers/${encodeURIComponent(profileId)}/split`, { method: "POST", body: JSON.stringify(payload) }),
  speakerOperations: (params = {}) => ambientFetch(`/api/v1/speaker-operations${query(params)}`),
  undoSpeakerOperation: (operationId) => ambientFetch(`/api/v1/speaker-operations/${encodeURIComponent(operationId)}/undo`, { method: "POST" }),
  splitTranscriptSegment: (segmentId, payload) => ambientFetch(`/api/v1/segments/${encodeURIComponent(segmentId)}/split`, { method: "POST", body: JSON.stringify(payload) }),
  sessionSegmentSplits: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/segment-splits${query(params)}`),
  undoTranscriptSegmentSplit: (operationId) => ambientFetch(`/api/v1/segment-split-operations/${encodeURIComponent(operationId)}/undo`, { method: "POST" }),
  rematchSessionSpeakers: (id, payload = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-rematch`, { method: "POST", body: JSON.stringify(payload) }),
  speakerRematchSuggestions: (id, currentOnly = true) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-rematch-suggestions${query({ current_only: currentOnly })}`),
  acceptSpeakerRematchSuggestion: (id, suggestionId) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-rematch-suggestions/${encodeURIComponent(suggestionId)}/accept`, { method: "POST" }),
  rejectSpeakerRematchSuggestion: (id, suggestionId) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-rematch-suggestions/${encodeURIComponent(suggestionId)}/reject`, { method: "POST" }),
  legacySpeakerPruneCandidates: (profileIds = "") => ambientFetch(`/api/v1/speaker-prune-candidates${query({ profile_ids: profileIds })}`),
  pruneLegacySpeakerProfiles: (profileIds, dryRun = true) => ambientFetch("/api/v1/speaker-prune", { method: "POST", body: JSON.stringify({ profile_ids: profileIds, dry_run: dryRun }) }),
  // Recherche et contrôle global
  search: (q, limit = 50) => ambientFetch(`/api/v1/search${query({ q, limit })}`),
  pause: () => ambientFetch("/api/v1/control/pause", { method: "POST" }),
  resume: () => ambientFetch("/api/v1/control/resume", { method: "POST" }),
  // Traitement STT / diarisation
  sttSelection: () => ambientFetch("/api/v1/stt"),
  sttModels: () => ambientFetch("/api/v1/stt/models"),
  setSttSelection: (scope, modelId) => ambientFetch("/api/v1/stt", { method: "PATCH", body: JSON.stringify({ scope, model_id: modelId }) }),
  sttStatus: () => ambientFetch("/api/v1/stt/status"),
  sttBackends: () => ambientFetch("/api/v1/stt/backends"),
  sttRouting: () => ambientFetch("/api/v1/stt/routing"),
  sttRoutingStats: (params = {}) => ambientFetch(`/api/v1/stt/routing/stats${query(params)}`),
  sttHallucinationGuard: (params = {}) => ambientFetch(`/api/v1/stt/hallucination-guard${query(params)}`),
  sttComparisonTargets: () => ambientFetch("/api/v1/stt/comparison-targets"),
  createSessionSttComparison: (id, payload) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/stt-comparisons`, { method: "POST", body: JSON.stringify(payload) }),
  sessionSttComparisons: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/stt-comparisons${query(typeof params === "number" ? { limit: params } : params)}`),
  sttComparisonJob: (jobId) => ambientFetch(`/api/v1/stt-comparison-jobs/${encodeURIComponent(jobId)}`),
  diarizationStatus: () => ambientFetch("/api/v1/diarization/status"),
  diarizationBackends: () => ambientFetch("/api/v1/diarization/backends"),
  sttPause: () => ambientFetch("/api/v1/stt/pause", { method: "POST" }),
  sttResume: (forceProvider = false) => ambientFetch("/api/v1/stt/resume", { method: "POST", body: JSON.stringify({ force_provider: forceProvider }) }),
  metrics: () => ambientFetch("/api/v1/metrics"),
  // Reconnaissance speaker
  speakerRecognitionStatus: () => ambientFetch("/api/v1/speaker-recognition/status"),
  benchmarkSpeakerRecognition: (payload = {}) => ambientFetch("/api/v1/speaker-recognition/benchmark", { method: "POST", body: JSON.stringify(payload) }),
  reindexSpeakerSamples: (payload = {}) => ambientFetch("/api/v1/speaker-recognition/reindex", { method: "POST", body: JSON.stringify(payload) }),
  resetSpeakerRecognition: (scope = "acoustic", dryRun = true) => ambientFetch("/api/v1/speaker-recognition/reset", { method: "POST", body: JSON.stringify({ scope, dry_run: dryRun }) }),
  openApi: () => ambientFetch("/api/v1/openapi.json"),
  // Contexte de session et documents
  attachments: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/attachments${query(params)}`),
  addAttachment: (id, payload) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/attachments`, { method: "POST", body: JSON.stringify(payload) }),
  setAttachmentEnabled: (attachmentId, enabledForLlm) => ambientFetch(`/api/v1/session-attachments/${encodeURIComponent(attachmentId)}`, { method: "PATCH", body: JSON.stringify({ enabled_for_llm: enabledForLlm }) }),
  deleteAttachment: (attachmentId) => ambientFetch(`/api/v1/session-attachments/${encodeURIComponent(attachmentId)}`, { method: "DELETE" }),
  identitySuggestions: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-identity-suggestions`),
  generateIdentitySuggestions: (id, prompt) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-identity-suggestions`, { method: "POST", body: prompt ? JSON.stringify({ prompt }) : JSON.stringify({}) }),
  sessionDocuments: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/documents${query(params)}`),
  generateSessionDocument: (id, payload) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/documents`, { method: "POST", body: JSON.stringify(payload) }),
  sessionDocumentJobs: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/document-jobs${query(params)}`),
  documentJob: (jobId) => ambientFetch(`/api/v1/document-jobs/${encodeURIComponent(jobId)}`),
  sessionDocument: (documentId) => ambientFetch(`/api/v1/session-documents/${encodeURIComponent(documentId)}`),
  // Batch offline API 1.21 / CCR-030, CCR-031, CCR-035, CCR-037, CCR-041..044
  batchStatus: () => ambientFetch("/api/v1/batch/status"),
  runBatchNow: (sessionId, forceNewVersion = false) => ambientFetch("/api/v1/batch/run-now", { method: "POST", body: JSON.stringify({ session_id: Number(sessionId), force_new_version: Boolean(forceNewVersion) }) }),
  enqueueBatch: (payload = {}) => ambientFetch("/api/v1/batch/enqueue", { method: "POST", body: JSON.stringify(payload) }),
  sessionBatchTranscriptions: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/batch-transcriptions${query(params)}`),
  enqueueSessionBatchTranscription: (id, payload = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/batch-transcriptions`, { method: "POST", body: JSON.stringify(payload) }),
  batchTranscription: (batchId, includeSegments = false) => ambientFetch(`/api/v1/batch-transcriptions/${encodeURIComponent(batchId)}${query({ include_segments: includeSegments || undefined })}`),
  deletePendingBatchTranscription: (batchId) => ambientFetch(`/api/v1/batch-transcriptions/${encodeURIComponent(batchId)}`, { method: "DELETE" }),
  compareBatchTranscription: (batchId) => ambientFetch(`/api/v1/batch-transcriptions/${encodeURIComponent(batchId)}/comparison`),
  promoteBatchTranscription: (batchId, payload = {}) => ambientFetch(`/api/v1/batch-transcriptions/${encodeURIComponent(batchId)}/promote`, { method: "POST", body: JSON.stringify(payload) }),
  cancelBatchTranscription: (batchId) => ambientFetch(`/api/v1/batch-transcriptions/${encodeURIComponent(batchId)}/cancel`, { method: "POST" }),
  // Stockage, capture et audio conservé
  storage: () => ambientFetch("/api/v1/storage"),
  captureState: () => ambientFetch("/api/v1/capture/state"),
  patchCaptureState: (payload) => ambientFetch("/api/v1/capture/state", { method: "PATCH", body: JSON.stringify(payload) }),
  captureSources: () => ambientFetch("/api/v1/capture-sources"),
  updateCaptureSourcePreferences: (preferences) => ambientFetch("/api/v1/capture-sources/preferences", { method: "PATCH", body: JSON.stringify({ preferences }) }),
  sessionAudio: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/audio`),
  retainSessionAudio: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/audio/retain`, { method: "POST" }),
  releaseSessionAudio: (id) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/audio/retain`, { method: "DELETE" }),
  audioRetention: () => ambientFetch("/api/v1/audio-retention"),
  startSessionAudioPreview: (id, archiveId) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/audio/${encodeURIComponent(archiveId)}/preview`, { method: "POST" }),
  // Diagnostic et opérations audio avancées
  providerQuotas: () => ambientFetch("/api/v1/provider-quotas"),
  speakerAssignments: (profileId, params = {}) => ambientFetch(`/api/v1/speakers/${encodeURIComponent(profileId)}/assignments${query(params)}`),
  reprocessSessionAudio: (id, payload = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/audio/reprocess`, { method: "POST", body: JSON.stringify(payload) }),
  sessionAudioReprocessJobs: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/audio/reprocess-jobs${query(typeof params === "number" ? { limit: params } : params)}`),
  audioReprocessJob: (jobId) => ambientFetch(`/api/v1/audio-reprocess-jobs/${encodeURIComponent(jobId)}`),
  cancelAudioReprocessJob: (jobId) => ambientFetch(`/api/v1/audio-reprocess-jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }),
  reassignSpeakerSegments: (id, payload) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-segment-reassignments`, { method: "POST", body: JSON.stringify(payload) }),
  speakerSegmentReassignments: (id, params = {}) => ambientFetch(`/api/v1/sessions/${encodeURIComponent(id)}/speaker-segment-reassignments${query(typeof params === "number" ? { limit: params } : params)}`),
  undoSpeakerSegmentReassignment: (operationId) => ambientFetch(`/api/v1/speaker-segment-reassignment-operations/${encodeURIComponent(operationId)}/undo`, { method: "POST" }),
};

function query(params) {
  const p = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") p.set(key, String(value));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}
