import { API_CATALOG } from "./generated/api-catalog.js";
import { createCapabilities } from "./capabilities.js";
import { confirmAction, promptText } from "./dialogs.js";
import { AmbientApiError, api } from "./api.js";
import { state } from "./state.js";
import { documentActions, icon, iconAction, speechItem } from "./ui-components.js";
import {
  absoluteUtteranceClock,
  absoluteUtteranceTime,
  fmtDate,
  fmtDuration,
  fmtTime,
  formatBytes,
  formatConfidence,
  originLabel,
  relativeTimestamp,
  statusLabel,
  toLocalInput,
} from "./formatters.js";
import { UI_META } from "./generated/ui-meta.js";
import { createSpeakersFeature } from "./features/speakers.js";
import { createSearchFeature } from "./features/search.js";
import { createStatusFeature } from "./features/status.js";
import { createAdminFeature } from "./features/admin.js";
import { createSessionDocumentsFeature } from "./features/session-documents.js";
import { createSessionProcessingFeature } from "./features/session-processing.js";
import { createSessionBatchFeature } from "./features/session-batch.js";
import { createSessionTranscriptFeature } from "./features/session-transcript.js";
import { createSessionStructureFeature } from "./features/session-structure.js";

const UI = UI_META;
const CONTRACT_PATHS = Object.freeze({
  cancelAudioReprocessJob: "/api/v1/audio-reprocess-jobs/{job_id}/cancel",
  continueSession: "/api/v1/sessions/{session_id}/continue",
  rawTranscriptMarkdown: "/api/v1/sessions/{session_id}/transcript.md",
  unidentifySessionProfile: "/api/v1/sessions/{session_id}/speaker-profile-assignments/{profile_id}",
  sttSelection: "/api/v1/stt",
  sttModels: "/api/v1/stt/models",
  sttComparisonTargets: "/api/v1/stt/comparison-targets",
  sessionSttComparisons: "/api/v1/sessions/{session_id}/stt-comparisons",
  sttComparisonJob: "/api/v1/stt-comparison-jobs/{job_id}",
  captureState: "/api/v1/capture/state",
  captureSources: "/api/v1/capture-sources",
  captureSourcePreferences: "/api/v1/capture-sources/preferences",
  sttRouting: "/api/v1/stt/routing",
  sttRoutingStats: "/api/v1/stt/routing/stats",
  hallucinationGuard: "/api/v1/stt/hallucination-guard",
  batchStatus: "/api/v1/batch/status",
  batchRunNow: "/api/v1/batch/run-now",
  batchEnqueue: "/api/v1/batch/enqueue",
  sessionBatchTranscriptions: "/api/v1/sessions/{session_id}/batch-transcriptions",
  batchTranscription: "/api/v1/batch-transcriptions/{batch_id}",
  batchComparison: "/api/v1/batch-transcriptions/{batch_id}/comparison",
  batchPromote: "/api/v1/batch-transcriptions/{batch_id}/promote",
  batchCancel: "/api/v1/batch-transcriptions/{batch_id}/cancel",
  sessionDocumentDownload: "/api/v1/session-documents/{document_id}/download",
  sessionDocumentJobs: "/api/v1/sessions/{session_id}/document-jobs",
  sessionSplit: "/api/v1/sessions/{session_id}/split",
  sessionsMerge: "/api/v1/sessions/merge",
  sessionStructureOperations: "/api/v1/session-structure-operations",
  sessionStructureOperation: "/api/v1/session-structure-operations/{operation_id}",
  speakerRecognitionReset: "/api/v1/speaker-recognition/reset",
});

const capabilities = createCapabilities(API_CATALOG);
function hasOperation(method, path) {
  return capabilities.has(method, path);
}
const app = document.querySelector("#app");
let currentSessionBatchJobs = [];
let currentSessionDetail = null;
let currentSessionResources = null;
let currentSessionTranscriptContext = null;

// --- Fondations runtime -----------------------------------------------------

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function parseVersion(v) {
  const m = String(v || "").match(/^(\d+)\.(\d+)\.(\d+)/);
  return m ? m.slice(1).map(Number) : null;
}

function isCompatible(version) {
  const got = parseVersion(version);
  const min = parseVersion(UI.apiMinimum);
  if (!got || !min || got[0] !== UI.apiMajor) return false;
  for (let i = 0; i < 3; i += 1) {
    if (got[i] > min[i]) return true;
    if (got[i] < min[i]) return false;
  }
  return true;
}


// --- Routage et shell ------------------------------------------------------

function route() {
  const path = window.location.pathname.replace(/\/+$/, "") || "/";
  let m;
  if (path === "/" || path === "/sessions") return { name: "sessions" };
  if ((m = path.match(/^\/sessions\/(\d+)$/))) return { name: "session", id: Number(m[1]) };
  if (path === "/speakers") return { name: "speakers" };
  if ((m = path.match(/^\/speakers\/(\d+)$/))) return { name: "speaker", id: Number(m[1]) };
  if (path === "/speaker-operations") return { name: "speaker-operations" };
  if (path === "/search") return { name: "search" };
  if (path === "/status") return { name: "status" };
  if (path === "/admin") return { name: "admin" };
  if (path === "/api-explorer") return { name: "api-explorer" };
  return { name: "notfound" };
}

function navigate(to) {
  if (state.activePreviewId) endActivePreview({ silent: true });
  if (!String(to).startsWith("/admin")) stopAdminEvents();
  history.pushState({}, "", to);
  render();
}

function activeNav(name) {
  if (name === "session") return "sessions";
  if (name === "speaker" || name === "speaker-operations") return "speakers";
  return name;
}

function shell(content, current) {
  const active = activeNav(current);
  const healthy = state.health?.ok;
  const capture = state.captureState;
  const recordOn = capture?.recording_enabled === true;
  const livePreferred = capture?.live_transcription_preference === true;
  const liveActive = capture?.live_transcription_active === true;
  const supportsCaptureState = hasOperation("GET", CONTRACT_PATHS.captureState) && hasOperation("PATCH", CONTRACT_PATHS.captureState);
  const sseClass = state.eventStatus === "online" ? "ok" : state.eventStatus === "connecting" ? "warn" : "bad";
  const providerRoute = state.health?.provider_network_route || state.health?.provider_route || null;
  return `
    <div class="app-shell">
      <header class="topbar">
        <div class="topbar__inner">
          <a class="brand" href="/" data-link>
            <span class="brand__mark" aria-hidden="true"></span>
            <span>Ambient Transcriber<small>Interface locale · v${esc(UI.version)}</small></span>
          </a>
          <nav class="nav" aria-label="Navigation principale">
            <a href="/" data-link ${active === "sessions" ? 'aria-current="page"' : ""}>Sessions</a>
            <a href="/speakers" data-link ${active === "speakers" ? 'aria-current="page"' : ""}>Interlocuteurs</a>
            <a href="/search" data-link ${active === "search" ? 'aria-current="page"' : ""}>Recherche</a>
            <a href="/status" data-link ${active === "status" ? 'aria-current="page"' : ""}>Status</a>
            <a href="/admin" data-link ${active === "admin" || active === "api-explorer" ? 'aria-current="page"' : ""}>Administration</a>
          </nav>
          <div class="runtime" title="État API et événements temps réel">
            <span class="status-dot ${healthy ? "ok" : "bad"}" aria-hidden="true"></span>
            <span>${healthy ? "API disponible" : "API indisponible"}</span>
            <span class="status-dot ${sseClass}" aria-hidden="true"></span>
            <span>SSE ${state.eventStatus === "online" ? "connecté" : state.eventStatus === "connecting" ? "connexion" : "hors ligne"}</span>
            ${healthy && providerRoute ? `<span class="provider-route" title="Routage réseau provider : mode ${esc(providerRoute.mode || "—")}, route active ${esc(providerRoute.active_route || "—")}">Provider ${esc(providerRoute.active_route || providerRoute.mode || "—")}</span>` : ""}
            ${healthy && supportsCaptureState ? `<div class="runtime-capture-controls" aria-label="Capture et transcription live">
              <button class="runtime-toggle${recordOn ? " is-on" : ""}" id="record-toggle" type="button" aria-pressed="${recordOn}" ${state.capturePending ? 'disabled aria-busy="true"' : ""} title="Record contrôle uniquement la capture audio">${state.capturePending ? "Record…" : `Record ${recordOn ? "ON" : "OFF"}`}</button>
              <button class="runtime-toggle${livePreferred ? " is-on" : ""}${livePreferred && !liveActive ? " is-preference-only" : ""}" id="live-transcription-toggle" type="button" aria-pressed="${livePreferred}" ${state.liveTranscriptionPending ? 'disabled aria-busy="true"' : ""} title="Préférence persistante de transcription live${!recordOn && livePreferred ? " · inactive tant que Record est OFF" : ""}">${state.liveTranscriptionPending ? "Live…" : `Live ${livePreferred ? "ON" : "OFF"}`}</button>
            </div>` : ""}
          </div>
        </div>
      </header>
      <main class="main" id="main">${content}</main>
    </div>`;
}

function loading(label = "Chargement…") {
  return `<div class="loading" role="status">${esc(label)}</div>`;
}

function errorBox(error, title = "Une erreur est survenue") {
  const request = error?.requestId ? `<div class="error-id">request_id: ${esc(error.requestId)}</div>` : "";
  return `<div class="alert error" role="alert"><h3>${esc(title)}</h3><p>${esc(error?.message || "Erreur inconnue")}</p><p>Code : <span class="code">${esc(error?.code || "unknown")}</span></p>${request}</div>`;
}

function empty(label) {
  return `<div class="empty">${esc(label)}</div>`;
}

function paginationControls(page, basePath, currentParams = {}) {
  if (!page) return "";
  const limit = Number(page.limit || 50);
  const offset = Number(page.offset || 0);
  const total = Number(page.total || 0);
  if (!Number.isFinite(total) || total <= limit) return "";
  const makeUrl = (nextOffset) => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(currentParams || {})) {
      if (["offset", "limit"].includes(key) || value == null || value === "") continue;
      params.set(key, String(value));
    }
    params.set("limit", String(limit));
    params.set("offset", String(Math.max(0, nextOffset)));
    return `${basePath}${params.size ? `?${params}` : ""}`;
  };
  const first = total === 0 ? 0 : offset + 1;
  const last = Math.min(total, offset + limit);
  return `<nav class="pagination" aria-label="Pagination"><span class="muted">${esc(first)}–${esc(last)} sur ${esc(total)}</span><div class="actions"><a class="btn small secondary ${offset <= 0 ? "disabled" : ""}" ${offset > 0 ? `href="${esc(makeUrl(offset - limit))}" data-link` : 'aria-disabled="true"'}>Précédent</a><a class="btn small secondary ${offset + limit >= total ? "disabled" : ""}" ${offset + limit < total ? `href="${esc(makeUrl(offset + limit))}" data-link` : 'aria-disabled="true"'}>Suivant</a></div></nav>`;
}


function adminJson(value) {
  return esc(JSON.stringify(value ?? null, null, 2));
}

function adminSettled(result) {
  if (result.status === "fulfilled") return result.value;
  return { error: { code: result.reason?.code || "request_failed", message: result.reason?.message || String(result.reason), request_id: result.reason?.requestId } };
}

const {
  attachmentsPanel,
  documentsPanel,
  sessionDocumentDialog,
  bindSessionDocuments,
} = createSessionDocumentsFeature({
  api,
  state,
  esc,
  showToast,
  fmtDate,
  formatBytes,
  documentActions,
  iconAction,
  icon,
  beginUiInteraction,
  endUiInteraction,
  confirmAction,
  refreshRouteInPlace,
});

const { sessionBatchPanel, bindSessionBatch } = createSessionBatchFeature({
  api,
  state,
  esc,
  fmtDate,
  hasOperation,
  CONTRACT_PATHS,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  confirmAction,
  refreshRouteInPlace,
});


const {
  sortSessionSpeakers,
  sessionUsedProfileGroups,
  audioArchiveForTranscriptItem,
  transcriptRow,
  sessionUsedProfileCard,
  matchDialog,
  bindSessionTranscript,
} = createSessionTranscriptFeature({
  api,
  state,
  hasOperation,
  esc,
  fmtDate,
  fmtDuration,
  fmtTime,
  formatConfidence,
  absoluteUtteranceClock,
  absoluteUtteranceTime,
  relativeTimestamp,
  iconAction,
  icon,
  speechItem,
  CONTRACT_PATHS,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  confirmAction,
  promptText,
  refreshRouteInPlace,
  navigate,
  apiItems,
  endActivePreview,
  setSessionActionPending,
  loadAssignableSpeakerProfiles,
});

// Les domaines secondaires sont isolés derrière de petites factories. app.js garde
// le boot, le routeur, le workspace Session et la coordination SSE.
const {
  renderSpeakers,
  bindSpeakers,
  renderSpeaker,
  bindSpeaker,
  renderSpeakerOperations,
  bindSpeakerOperations,
} = createSpeakersFeature({
  api,
  state,
  hasOperation,
  esc,
  errorBox,
  empty,
  paginationControls,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  refreshRouteInPlace,
  render,
  apiItems,
  loadAllSpeakerProfiles,
  loadAllSpeakerAssignments,
  loadAssignableSpeakerProfiles,
  endActivePreview,
  adminJson,
  confirmAction,
  promptText,
  fmtDate,
  fmtDuration,
  formatConfidence,
  statusLabel,
  iconAction,
  speechItem,
  relativeTimestamp,
});

const {
  sessionStructureDialogs, bindSessionStructure,
  sessionStructureOperationsPanel, bindSessionStructureOperationsPagination,
} = createSessionStructureFeature({
  api,
  hasOperation,
  CONTRACT_PATHS,
  esc,
  fmtDate,
  fmtDuration,
  apiItems,
  beginUiInteraction,
  endUiInteraction,
  showToast,
  confirmAction,
  navigate,
});

const { renderSearch, bindSearch } = createSearchFeature({
  api,
  esc,
  empty,
  render,
  fmtDate,
  relativeTimestamp,
  iconAction,
  speechItem,
});

const statusFeature = createStatusFeature({
  api,
  state,
  hasOperation,
  esc,
  route,
  showToast,
  confirmAction,
  refreshRouteInPlace,
  apiItems,
  adminSettled,
  CONTRACT_PATHS,
  fmtDate,
  fmtDuration,
  formatBytes,
  UI,
});
const {
  renderStatus,
  bindStatus,
  sttBackendCatalogView,
  diarizationBackendName,
  diarizationBackendCatalogView,
  captureSourcesPanel,
  sttRoutingSummary,
  sessionRoutingStatsSummary,
} = statusFeature;

const {
  sessionAudioPanel,
  continueClosedSession,
  bindSessionProcessing,
  bindTranscriptAudioJumps,
} = createSessionProcessingFeature({
  api,
  state,
  hasOperation,
  esc,
  apiItems,
  CONTRACT_PATHS,
  sessionRoutingStatsSummary,
  fmtDate,
  fmtDuration,
  formatBytes,
  formatConfidence,
  beginUiInteraction,
  endUiInteraction,
  confirmAction,
  showToast,
  setSessionActionPending,
  navigate,
  refreshRouteInPlace,
  endActivePreview,
});

const {
  renderAdmin,
  renderApiExplorer,
  bindAdmin,
  bindApiExplorer,
  stopAdminEvents,
} = createAdminFeature({
  api,
  state,
  API_CATALOG,
  CONTRACT_PATHS,
  hasOperation,
  esc,
  route,
  loading,
  errorBox,
  empty,
  refreshCaptureState,
  showToast,
  refreshRouteInPlace,
  apiItems,
  sttBackendCatalogView,
  diarizationBackendName,
  diarizationBackendCatalogView,
  captureSourcesPanel,
  sttRoutingSummary,
  adminJson,
  confirmAction,
  AmbientApiError,
  formatBytes,
});

function bindGlobal() {
  document.querySelectorAll("a[data-link]").forEach((el) => {
    el.addEventListener("click", (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      navigate(el.getAttribute("href"));
    });
  });
  document.querySelector("#record-toggle")?.addEventListener("click", () => void mutateCaptureState("recording_enabled"));
  document.querySelector("#live-transcription-toggle")?.addEventListener("click", () => void mutateCaptureState("live_transcription_preference"));
}

async function refreshCaptureState({ silent = true } = {}) {
  if (!hasOperation("GET", CONTRACT_PATHS.captureState)) return null;
  try {
    const capture = await api.captureState();
    state.captureState = capture;
    return capture;
  } catch (err) {
    if (!silent) showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    return null;
  }
}

async function mutateCaptureState(field) {
  if (!hasOperation("PATCH", CONTRACT_PATHS.captureState)) return;
  const current = state.captureState || await refreshCaptureState({ silent: false });
  if (!current) return;
  const isRecord = field === "recording_enabled";
  const pendingKey = isRecord ? "capturePending" : "liveTranscriptionPending";
  if (state[pendingKey]) return;
  const next = !Boolean(current[field]);
  state[pendingKey] = true;
  beginUiInteraction(isRecord ? "record-toggle" : "live-transcription-toggle");
  refreshCaptureControls();
  try {
    state.captureState = await api.patchCaptureState({ [field]: next });
    if (isRecord) {
      showToast(next ? "Record activé : capture audio en cours." : "Record désactivé. La préférence de transcription live est conservée.");
    } else {
      const effective = state.captureState?.live_transcription_active === true;
      showToast(next
        ? (effective ? "Transcription live activée." : "Préférence Live activée ; elle deviendra effective quand Record sera ON.")
        : "Transcription live désactivée. Record reste inchangé.");
    }
  } catch (err) {
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  } finally {
    state[pendingKey] = false;
    endUiInteraction(isRecord ? "record-toggle" : "live-transcription-toggle", { flush: false });
    refreshCaptureControls();
  }
}

function refreshCaptureControls() {
  const capture = state.captureState || {};
  const recordOn = capture.recording_enabled === true;
  const livePreferred = capture.live_transcription_preference === true;
  const liveActive = capture.live_transcription_active === true;
  const record = document.querySelector("#record-toggle");
  if (record) {
    record.disabled = state.capturePending;
    record.setAttribute("aria-busy", state.capturePending ? "true" : "false");
    record.setAttribute("aria-pressed", recordOn ? "true" : "false");
    record.textContent = state.capturePending ? "Record…" : `Record ${recordOn ? "ON" : "OFF"}`;
    record.className = `runtime-toggle${recordOn ? " is-on" : ""}`;
  }
  const live = document.querySelector("#live-transcription-toggle");
  if (live) {
    live.disabled = state.liveTranscriptionPending;
    live.setAttribute("aria-busy", state.liveTranscriptionPending ? "true" : "false");
    live.setAttribute("aria-pressed", livePreferred ? "true" : "false");
    live.textContent = state.liveTranscriptionPending ? "Live…" : `Live ${livePreferred ? "ON" : "OFF"}`;
    live.className = `runtime-toggle${livePreferred ? " is-on" : ""}${livePreferred && !liveActive ? " is-preference-only" : ""}`;
    live.title = `Préférence persistante de transcription live${!recordOn && livePreferred ? " · inactive tant que Record est OFF" : ""}`;
  }
}

function beginUiInteraction(key) {
  state.uiLocks.add(key);
}

function endUiInteraction(key, { flush = true } = {}) {
  state.uiLocks.delete(key);
  if (flush && state.uiLocks.size === 0) flushPendingInvalidations();
}

function interactionLocked() {
  return state.uiLocks.size > 0 || Boolean(document.querySelector("dialog[open]"));
}

function noteDeferredRefresh() {
  const node = document.querySelector("#deferred-refresh-indicator");
  if (node) node.hidden = false;
}

function flushPendingInvalidations() {
  if (!state.pendingInvalidations.size) return;
  const types = new Set(state.pendingInvalidations);
  state.pendingInvalidations.clear();
  if (types.has("sessions.changed")) sessionListResourceCache.clear();
  const r = route();
  if (r.name === "session" && (types.has("transcript.changed") || types.has("speakers.changed") || types.has("sessions.changed"))) {
    void refreshRouteInPlace({ preserveScroll: true });
    return;
  }
  if (r.name === "sessions" && types.has("sessions.changed")) void refreshRouteInPlace();
}

function showToast(message, error = false, action = null) {
  const old = document.querySelector("#toast");
  old?.remove();
  const el = document.createElement("div");
  el.id = "toast";
  el.className = `alert toast ${error ? "error" : ""}`;
  el.setAttribute("role", error ? "alert" : "status");
  const text = document.createElement("span");
  text.textContent = message;
  el.append(text);
  if (action?.label && typeof action.onClick === "function") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn small secondary toast__action";
    button.textContent = action.label;
    button.addEventListener("click", async () => {
      button.disabled = true;
      try { await action.onClick(); el.remove(); }
      catch (err) { button.disabled = false; showToast(err?.message || "L’action a échoué.", true); }
    });
    el.append(button);
  }
  document.body.append(el);
  const timeout = window.setTimeout(() => el.remove(), action ? 7000 : 4200);
  el.addEventListener("remove", () => window.clearTimeout(timeout), { once: true });
}

function transcriptViewportSnapshot() {
  if (route().name !== "session") return null;
  const topbarBottom = document.querySelector(".topbar")?.getBoundingClientRect().bottom || 0;
  const rows = [...document.querySelectorAll(".utterance[data-transcript-key]")];
  const anchor = rows.find((row) => row.getBoundingClientRect().bottom > topbarBottom + 8);
  const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
  return {
    key: anchor?.dataset.transcriptKey || null,
    offset: anchor ? anchor.getBoundingClientRect().top - topbarBottom : 0,
    scrollY: window.scrollY,
    atBottom: maxScroll - window.scrollY <= 96,
  };
}

function restoreTranscriptViewport(snapshot) {
  if (!snapshot || route().name !== "session") return;
  requestAnimationFrame(() => {
    if (snapshot.atBottom) {
      window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
      return;
    }
    const topbarBottom = document.querySelector(".topbar")?.getBoundingClientRect().bottom || 0;
    const anchor = [...document.querySelectorAll(".utterance[data-transcript-key]")]
      .find((row) => row.dataset.transcriptKey === snapshot.key);
    if (anchor) {
      const delta = anchor.getBoundingClientRect().top - topbarBottom - snapshot.offset;
      window.scrollBy({ top: delta, behavior: "instant" });
      return;
    }
    window.scrollTo({ top: snapshot.scrollY, behavior: "instant" });
  });
}

async function refreshRouteInPlace({ preserveScroll = false } = {}) {
  const main = document.querySelector("#main");
  if (!main) {
    await render({ preserveScroll });
    return;
  }
  if (state.routeRefreshInFlight) {
    state.routeRefreshQueued = true;
    state.routeRefreshPreserveScroll = state.routeRefreshPreserveScroll || preserveScroll;
    return;
  }
  state.routeRefreshInFlight = true;
  state.routeRefreshPreserveScroll = preserveScroll;
  const expectedUrl = `${location.pathname}${location.search}`;
  const r = route();
  const viewport = preserveScroll ? transcriptViewportSnapshot() : null;
  const token = ++state.renderToken;
  main.setAttribute("aria-busy", "true");
  main.classList.add("route-refreshing");
  try {
    const content = await renderRoute(r);
    if (token !== state.renderToken || `${location.pathname}${location.search}` !== expectedUrl) return;
    if (r.name === "session" && sessionEditorActive()) {
      state.pendingInvalidations.add("transcript.changed");
      noteDeferredRefresh();
      return;
    }
    if (r.name === "sessions" && interactionLocked()) {
      state.pendingInvalidations.add("sessions.changed");
      return;
    }
    main.innerHTML = content;
    bindRoute(r);
    restoreTranscriptViewport(viewport);
  } catch (err) {
    showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
  } finally {
    main.removeAttribute("aria-busy");
    main.classList.remove("route-refreshing");
    state.routeRefreshInFlight = false;
    const queued = state.routeRefreshQueued;
    const queuedPreserveScroll = state.routeRefreshPreserveScroll;
    state.routeRefreshQueued = false;
    state.routeRefreshPreserveScroll = false;
    if (queued && `${location.pathname}${location.search}` === expectedUrl) {
      void refreshRouteInPlace({ preserveScroll: queuedPreserveScroll || route().name === "session" });
    }
  }
}

async function render({ preserveScroll = false } = {}) {
  const viewport = preserveScroll ? transcriptViewportSnapshot() : null;
  const token = ++state.renderToken;
  const r = route();
  app.innerHTML = shell(loading(), r.name);
  bindGlobal();
  try {
    const content = await renderRoute(r);
    if (token !== state.renderToken) return;
    app.innerHTML = shell(content, r.name);
    bindGlobal();
    bindRoute(r);
    document.querySelector("#main")?.focus({ preventScroll: true });
    restoreTranscriptViewport(viewport);
  } catch (err) {
    if (token !== state.renderToken) return;
    app.innerHTML = shell(errorBox(err), r.name);
    bindGlobal();
  }
}

async function renderRoute(r) {
  if (r.name !== "session") {
    clearTimeout(state.sessionBatchPollTimer); state.sessionBatchPollTimer = null; clearTimeout(state.sessionDocumentPollTimer); state.sessionDocumentPollTimer = null;
    currentSessionBatchJobs = [];
  }
  switch (r.name) {
    case "sessions": return renderSessions();
    case "session": return renderSession(r.id);
    case "speakers": return renderSpeakers();
    case "speaker": return renderSpeaker(r.id);
    case "speaker-operations": return renderSpeakerOperations();
    case "search": return renderSearch();
    case "status": return renderStatus();
    case "admin": return renderAdmin();
    case "api-explorer": return renderApiExplorer();
    default: return `<div class="page-head"><div><h1>Page introuvable</h1><p>Cette route n'existe pas dans l'interface.</p></div><a class="btn" href="/" data-link>Retour aux sessions</a></div>`;
  }
}

function bindRoute(r) {
  if (r.name === "sessions") bindSessions();
  if (r.name === "session") bindSession(r.id);
  if (r.name === "speakers") bindSpeakers();
  if (r.name === "speaker") bindSpeaker(r.id);
  if (r.name === "speaker-operations") bindSpeakerOperations();
  if (r.name === "search") bindSearch();
  if (r.name === "status") bindStatus();
  if (r.name === "admin") bindAdmin();
  if (r.name === "api-explorer") bindApiExplorer();
}

const sessionListResourceCache = new Map();

function latestDocumentForMode(documents, mode) {
  return [...documents]
    .filter(item => item?.mode === mode)
    .sort((a, b) => new Date(b?.created_at || 0) - new Date(a?.created_at || 0))[0] || null;
}

function sessionListResourceMarkup(sessionId, attachments, documents, audio = null, batchJobs = []) {
  const activeAttachments = attachments.filter(item => item?.enabled_for_llm === true || item?.enabled_for_llm === 1).length;
  const attachmentErrors = attachments.filter(item => item?.extraction_status === "error" || item?.extraction_error).length;
  const summary = latestDocumentForMode(documents, "summary");
  const conversation = latestDocumentForMode(documents, "conversation");
  const batchDocuments = documents.filter(item => item?.mode === "batch_transcript");
  const batchTranscript = latestDocumentForMode(batchDocuments, "batch_transcript");
  const activeBatchJobs = batchJobs.filter(item => ["pending", "running", "cancelling"].includes(String(item?.state || item?.status || "").toLowerCase())).sort((a, b) => new Date(b?.updated_at || b?.created_at || 0) - new Date(a?.updated_at || a?.created_at || 0));
  const activeBatch = activeBatchJobs[0] || null;
  const canContinue = apiItems(audio, "archives").some(item => item?.available) && hasOperation("POST", CONTRACT_PATHS.continueSession);
  const links = [];
  if (attachments.length) {
    const stateClass = attachmentErrors ? "error" : activeAttachments ? "active" : "neutral";
    links.push(`<a class="session-resource-link session-resource-link--${stateClass}" href="/sessions/${encodeURIComponent(sessionId)}?tab=context" data-link title="${esc(`${attachments.length} pièce(s) jointe(s) · ${activeAttachments} utilisée(s) comme contexte IA${attachmentErrors ? ` · ${attachmentErrors} erreur(s)` : ""}`)}" aria-label="Ouvrir les pièces jointes de la session">${icon("attachment")}<span>Contexte</span><strong>${esc(attachments.length)}</strong>${activeAttachments ? `<small>IA ${esc(activeAttachments)}</small>` : ""}</a>`);
  }
  if (summary?.id) links.push(`<a class="session-resource-link session-resource-link--llm" href="/sessions/${encodeURIComponent(sessionId)}?tab=documents&document_id=${encodeURIComponent(summary.id)}" data-link title="Ouvrir le dernier résumé LLM" aria-label="Ouvrir le dernier résumé LLM">${icon("summary")}<span>Résumé</span></a>`);
  if (conversation?.id) links.push(`<a class="session-resource-link session-resource-link--llm" href="/sessions/${encodeURIComponent(sessionId)}?tab=documents&document_id=${encodeURIComponent(conversation.id)}" data-link title="Ouvrir la dernière conversation mise au propre" aria-label="Ouvrir la dernière conversation mise au propre">${icon("conversation")}<span>Conversation</span></a>`);
  if (activeBatch) {
    const stateName = String(activeBatch?.state || activeBatch?.status || "").toLowerCase();
    const stateLabel = stateName === "running" ? "En cours" : stateName === "cancelling" ? "Arrêt en cours" : "En attente";
    const recovered = activeBatch?.recovered_after_restart === true || activeBatch?.recovered_after_restart === 1;
    const recoveryLabel = recovered ? " · reprise après redémarrage" : "";
    const activeCount = activeBatchJobs.length;
    links.push(`<a class="session-resource-link session-resource-link--batch-active session-resource-link--batch-${esc(stateName)}" href="/sessions/${encodeURIComponent(sessionId)}?tab=documents" data-link title="${esc(`Batch ${stateLabel.toLowerCase()}${recoveryLabel}${activeCount > 1 ? ` · ${activeCount} jobs actifs` : ""}`)}" aria-label="${esc(`Ouvrir le batch de la session. ${stateLabel}${recoveryLabel}.`)}">${icon("batch")}<span>Batch</span><strong>${esc(stateLabel)}</strong>${recovered ? `<small>Reprise</small>` : ""}</a>`);
  }
  if (batchTranscript?.id) {
    const batchLabel = `${batchDocuments.length} transcription(s) batch publiée(s)`;
    links.push(`<a class="session-resource-link session-resource-link--batch" href="/sessions/${encodeURIComponent(sessionId)}?tab=documents&document_id=${encodeURIComponent(batchTranscript.id)}" data-link title="${esc(`Ouvrir la dernière transcription batch · ${batchLabel}`)}" aria-label="${esc(`Ouvrir la dernière transcription batch. ${batchLabel}`)}">${icon("batch")}<span>Batch</span><strong>${esc(batchDocuments.length)}</strong></a>`);
  }
  if (canContinue) links.push(`<button class="session-resource-link session-resource-link--continue continue-session-list" type="button" data-session-id="${esc(sessionId)}" title="Continuer cette session avec le même session_id" aria-label="Continuer cette session">${icon("play")}<span>Continuer</span></button>`);
  return links.join("");
}
function bindDynamicDataLinks(root) {
  root.querySelectorAll("a[data-link]").forEach(el => el.addEventListener("click", event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(el.getAttribute("href"));
  }));
}
async function hydrateSessionListResources(node) {
  const sessionId = Number(node.dataset.sessionResourceId || 0);
  if (!sessionId) return;
  const shouldLoadAudio = node.dataset.sessionStatus === "closed" && node.dataset.sessionOrigin === "live_capture" && hasOperation("GET", "/api/v1/sessions/{session_id}/audio");
  const shouldLoadBatch = hasOperation("GET", CONTRACT_PATHS.sessionBatchTranscriptions);
  let resources = sessionListResourceCache.get(sessionId);
  if (!resources) {
    const calls = [api.attachments(sessionId, { limit: 50, offset: 0 }), api.sessionDocuments(sessionId, { limit: 50, offset: 0, include_content: false }), shouldLoadAudio ? api.sessionAudio(sessionId) : Promise.resolve(null), shouldLoadBatch ? api.sessionBatchTranscriptions(sessionId, { limit: 20, offset: 0, include_content: false }) : Promise.resolve({ items: [] })];
    const [attachmentsResult, documentsResult, audioResult, batchResult] = await Promise.allSettled(calls);
    resources = {
      attachments: attachmentsResult.status === "fulfilled" ? apiItems(attachmentsResult.value, "attachments") : [],
      documents: documentsResult.status === "fulfilled" ? apiItems(documentsResult.value, "documents") : [],
      audio: audioResult.status === "fulfilled" ? audioResult.value : null,
      batchJobs: batchResult.status === "fulfilled" ? apiItems(batchResult.value, "jobs") : [],
      failed: attachmentsResult.status === "rejected" || documentsResult.status === "rejected" || (shouldLoadAudio && audioResult.status === "rejected") || (shouldLoadBatch && batchResult.status === "rejected"),
    };
    sessionListResourceCache.set(sessionId, resources);
  }
  node.innerHTML = sessionListResourceMarkup(sessionId, resources.attachments, resources.documents, resources.audio, resources.batchJobs || []);
  node.hidden = !node.innerHTML;
  bindDynamicDataLinks(node);
  node.querySelectorAll(".continue-session-list").forEach(button => button.addEventListener("click", event => {
    event.preventDefault();
    event.stopPropagation();
    void continueClosedSession(Number(button.dataset.sessionId || 0), button);
  }));
  if (resources.failed) node.title = "Certaines ressources n’ont pas pu être chargées.";
}

function bindSessionListResourceHydration() {
  const nodes = [...document.querySelectorAll("[data-session-resource-id]")];
  if (!nodes.length) return;
  if (!("IntersectionObserver" in window)) {
    nodes.forEach(node => void hydrateSessionListResources(node));
    return;
  }
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      observer.unobserve(entry.target);
      void hydrateSessionListResources(entry.target);
    }
  }, { rootMargin: "240px 0px" });
  nodes.forEach(node => observer.observe(node));
}
// --- Sessions --------------------------------------------------------------

async function renderSessions() {
  const params = Object.fromEntries(new URLSearchParams(location.search));
  const limit = Math.min(100, Math.max(20, Number(params.limit || 50)));
  const offset = Math.max(0, Number(params.offset || 0));
  const [data, structureOperations] = await Promise.all([
    api.sessions({ limit, offset, status: params.status, origin: params.origin, started_from: params.started_from, started_to: params.started_to }),
    hasOperation("GET", CONTRACT_PATHS.sessionStructureOperations)
      ? api.sessionStructureOperations({ limit: 12, offset: 0 }).catch((err) => { console.warn("[session-structure-operations]", err); return { items: [] }; })
      : Promise.resolve({ items: [] }),
  ]);
  const items = data.items || [];
  const supportSessionResources = (hasOperation("GET", "/api/v1/sessions/{session_id}/attachments") && hasOperation("GET", "/api/v1/sessions/{session_id}/documents")) || hasOperation("GET", CONTRACT_PATHS.sessionBatchTranscriptions);
  return `
    <div class="page-head">
      <div><h1>Sessions</h1><p>Conversations et captures disponibles via l’API métier. Les détails audio techniques restent hors de cette vue.</p></div>
      <div class="actions"><button class="btn" id="new-session" type="button">Nouvelle session</button><a class="btn secondary" href="/docs" target="_blank" rel="noreferrer">Documentation API</a></div>
    </div>
    <form class="filters" id="session-filters">
      <div class="field"><label for="status">Statut</label><input class="input" id="status" name="status" value="${esc(params.status || "")}" placeholder="ex. completed" /></div>
      <div class="field"><label for="origin">Origine</label><select class="select" id="origin" name="origin"><option value="">Toutes</option>${["live_capture","imported_audio","imported_video","technical_probe"].map(v => `<option value="${v}" ${params.origin === v ? "selected" : ""}>${esc(originLabel(v))}</option>`).join("")}</select></div>
      <div class="field"><label for="started_from">Depuis</label><input class="input" id="started_from" name="started_from" type="datetime-local" value="${esc(toLocalInput(params.started_from))}" /></div>
      <div class="actions"><button class="btn" type="submit">Filtrer</button><button class="btn ghost" type="button" id="clear-session-filters">Effacer</button></div>
    </form>
    <div class="panel">
      <div class="panel__head"><h2>${data.page?.total ?? items.length} session(s)</h2><span class="badge neutral">SSE : actualisation automatique</span></div>
      <div class="panel__body">${items.length ? `<div class="session-list">${items.map(item => sessionCard(item, supportSessionResources)).join("")}</div>` : empty("Aucune session ne correspond aux filtres.")}${paginationControls(data.page, "/", params)}</div>
    </div>
    ${hasOperation("GET", CONTRACT_PATHS.sessionStructureOperations) ? sessionStructureOperationsPanel(structureOperations) : ""}
    ${createSessionDialog()}`;
}

function createSessionDialog() {
  return `<dialog id="create-session-dialog"><form id="create-session-form">
    <div class="dialog__head"><h2>Nouvelle session</h2></div>
    <div class="dialog__body">
      <p>La création est coordonnée avec le daemon de capture et n’est confirmée qu’après son ACK.</p>
      <div class="field"><label for="new-session-title">Titre <span class="muted">(optionnel)</span></label><input class="input" id="new-session-title" name="title" autocomplete="off" placeholder="Ex. Réunion projet" /></div>
      <label class="inline-check session-replace-check"><input type="checkbox" name="replace_active" /> Remplacer la session live actuellement active si nécessaire</label>
      <p class="muted">Si cette option est cochée, le backend flush les buffers ASR de la session live courante, la ferme, puis crée la nouvelle session.</p>
    </div>
    <div class="dialog__foot"><button class="btn ghost" id="cancel-create-session" type="button">Annuler</button><button class="btn" id="confirm-create-session" type="submit">Créer la session</button></div>
  </form></dialog>`;
}

function sessionCard(s, supportSessionResources = false) {
  const duration = s.ended_at ? new Date(s.ended_at).getTime() - new Date(s.started_at).getTime() : null;
  const title = s.title || "Conversation sans titre";
  const statusTone = s.status === "completed" ? "success" : s.status === "open" ? "active" : "neutral";
  const superseded = Boolean(s.superseded_by_operation_id);
  return `<article class="session-card session-row${superseded ? " session-row--superseded" : ""}" data-session-id="${esc(s.id)}">
    <a class="session-card__main" href="/sessions/${encodeURIComponent(s.id)}" data-link>
      <time class="session-card__time">${esc(fmtTime(s.started_at))}</time>
      <div class="session-row__content"><h3>${esc(title)}</h3><div class="meta session-row__meta"><span>${esc(fmtDate(s.started_at))}</span><span>${duration == null ? "En cours" : esc(fmtDuration(duration))}</span><span>${esc(s.speaker_profile_count ?? 0)} profil(s)</span><span>${esc(s.visible_segment_count)} passage(s)</span><span>${esc(originLabel(s.origin))}</span></div></div>
    </a>
    <div class="session-card__side">${superseded ? `<span class="badge warn" title="Session source conservée pour audit">Remplacée</span>` : `<span class="badge ${statusTone === "success" ? "success" : "neutral"}">${esc(s.status)}</span>`}${supportSessionResources ? `<div class="session-row__resources" data-session-resource-id="${esc(s.id)}" data-session-status="${esc(s.status)}" data-session-origin="${esc(s.origin)}" aria-label="Ressources et actions de la session" hidden></div>` : ""}<div class="session-card__actions" aria-label="Actions sur ${esc(title)}">${superseded ? "" : iconAction({ className: "session-list-action rename-session-list", label: `Renommer ${title}`, iconName: "rename", data: { "session-id": s.id, "session-title": title } })}${superseded ? "" : iconAction({ className: "session-list-action delete-session-list", label: `Supprimer ${title}`, iconName: "delete", variant: "danger", data: { "session-id": s.id, "session-title": title } })}</div></div>
  </article>`;
}

function bindSessions() {
  bindSessionListResourceHydration();
  bindSessionStructureOperationsPagination();
  document.querySelector("#session-filters")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const p = new URLSearchParams();
    for (const [k, v] of fd.entries()) {
      if (!v) continue;
      p.set(k, k.startsWith("started_") ? new Date(v).toISOString() : String(v));
    }
    history.pushState({}, "", `/${p.size ? `?${p}` : ""}`);
    render();
  });
  document.querySelector("#clear-session-filters")?.addEventListener("click", () => { history.pushState({}, "", "/"); render(); });

  document.querySelectorAll(".rename-session-list").forEach(button => button.addEventListener("click", async event => {
    event.preventDefault(); event.stopPropagation();
    const id = Number(button.dataset.sessionId || 0);
    const current = button.dataset.sessionTitle || "";
    const title = await promptText({ title: "Renommer la session", label: "Titre", value: current, confirmLabel: "Renommer" });
    if (!id || title == null || !title.trim() || title.trim() === current) return;
    button.disabled = true;
    try { await api.renameSession(id, title.trim()); showToast("Session renommée."); await refreshRouteInPlace(); }
    catch (err) { showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); button.disabled = false; }
  }));
  document.querySelectorAll(".delete-session-list").forEach(button => button.addEventListener("click", async event => {
    event.preventDefault(); event.stopPropagation();
    const id = Number(button.dataset.sessionId || 0);
    const title = button.dataset.sessionTitle || `Session #${id}`;
    if (!id || !await confirmAction({ title: "Supprimer la session", message: `Supprimer définitivement « ${title} » ?`, details: "Les données locales de la session seront supprimées. Les profils globaux sont conservés.", confirmLabel: "Supprimer", destructive: true })) return;
    button.disabled = true;
    try { await api.deleteSession(id); showToast("Session supprimée."); await refreshRouteInPlace(); }
    catch (err) {
      const friendly = err.code === "active_session_conflict" ? "La session live active ne peut pas être supprimée." : err.code === "session_busy" ? "La session est occupée par un traitement ou une préécoute." : err.message;
      showToast(`${friendly}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true); button.disabled = false;
    }
  }));

  const createDialog = document.querySelector("#create-session-dialog");
  document.querySelector("#new-session")?.addEventListener("click", () => {
    beginUiInteraction("session-create");
    createDialog?.showModal();
    document.querySelector("#new-session-title")?.focus();
  });
  createDialog?.addEventListener("close", () => endUiInteraction("session-create"));
  document.querySelector("#cancel-create-session")?.addEventListener("click", () => createDialog?.close());
  document.querySelector("#create-session-form")?.addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const fd = new FormData(form);
    const payload = { replace_active: fd.get("replace_active") === "on" };
    const title = fd.get("title")?.toString().trim();
    if (title) payload.title = title;
    const submit = document.querySelector("#confirm-create-session");
    if (submit) {
      submit.disabled = true;
      submit.setAttribute("aria-busy", "true");
      submit.textContent = "Création…";
    }
    try {
      const result = await api.createSession(payload);
      state.pendingInvalidations.clear();
      showToast(result.replaced_session_id ? `Nouvelle session créée. Session #${result.replaced_session_id} fermée.` : "Nouvelle session créée.");
      createDialog?.close();
      navigate(`/sessions/${result.id}`);
    } catch (err) {
      if (err.code === "active_session_conflict") {
        const replace = form.elements.namedItem("replace_active");
        if (replace) {
          replace.focus();
          replace.closest("label")?.classList.add("attention");
        }
        showToast("Une session live est déjà active. Coche « Remplacer la session live » pour la fermer proprement et créer la nouvelle.", true);
      } else if (err.code === "capture_coordination_unavailable") {
        showToast(`Le daemon de capture n’a pas confirmé la création.${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      } else {
        showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      }
    } finally {
      if (submit) {
        submit.disabled = false;
        submit.removeAttribute("aria-busy");
        submit.textContent = "Créer la session";
      }
    }
  });
}


function sessionActionIcon(name) {
  return icon(name);
}

function sessionActionButton(id, label, iconName, variant = "secondary") {
  return iconAction({ id, label, iconName, className: `session-action-button ${variant}`, variant: variant === "danger" ? "danger" : variant === "primary" ? "primary" : "secondary" });
}

function sessionTabShortcut(target, label, iconName, { badge = null, active = false, stateTone = "neutral" } = {}) {
  const badgeHtml = badge == null ? "" : `<span class="session-tab-shortcut__badge" aria-hidden="true">${esc(badge)}</span>`;
  return `<button class="icon-action session-action-button session-tab-shortcut session-tab-shortcut--${esc(stateTone)}" type="button" data-session-tab-target="${esc(target)}" title="${esc(label)}" data-tooltip="${esc(label)}" aria-label="${esc(label)}" aria-pressed="${active ? "true" : "false"}">${icon(iconName)}${badgeHtml}</button>`;
}

function setSessionActionPending(button, pending, label) {
  if (!button) return;
  button.disabled = Boolean(pending);
  button.toggleAttribute("aria-busy", Boolean(pending));
  button.classList.toggle("is-pending", Boolean(pending));
  if (label) {
    button.setAttribute("aria-label", label);
    button.setAttribute("title", label);
    button.dataset.tooltip = label;
  }
}


async function renderSession(id) {
  const params = new URLSearchParams(location.search);
  const view = params.get("view") === "segments" ? "segments" : "utterances";
  const support14 = hasOperation("GET", "/api/v1/sessions/{session_id}/attachments") && hasOperation("GET", "/api/v1/sessions/{session_id}/documents");
  const support16 = hasOperation("POST", "/api/v1/sessions/{session_id}/speaker-rematch") && hasOperation("POST", "/api/v1/segments/{segment_id}/split");
  const support18 = hasOperation("GET", "/api/v1/sessions/{session_id}/audio");
  // Premier écran volontairement court : le transcript, la session, les speakers
  // locaux et les métadonnées audio utiles à la lecture. Les ressources des
  // onglets latéraux sont chargées après le premier paint.
  const [session, transcript, speakers, suggestionsData, rematchData, audioData] = await Promise.all([
    api.session(id),
    api.transcript(id, view, { limit: 200 }),
    api.sessionSpeakers(id),
    support14 ? api.identitySuggestions(id).catch((err) => { console.warn("[identity-suggestions]", err); return { items: [] }; }) : Promise.resolve({ items: [] }),
    support16 ? api.speakerRematchSuggestions(id, true).catch((err) => { console.warn("[speaker-rematch-suggestions]", err); return { items: [] }; }) : Promise.resolve({ items: [] }),
    support18 ? api.sessionAudio(id).catch((err) => { console.warn("[session-audio]", err); return null; }) : Promise.resolve(null),
  ]);
  const attachmentsData = { items: [] };
  const documentsData = { items: [] };
  const reprocessJobsData = { items: [] };
  const comparisonJobsData = { items: [] };
  const sessionRoutingStatsData = null;
  const batchTranscriptionsData = { items: [] };
  const duration = session.ended_at ? new Date(session.ended_at).getTime() - new Date(session.started_at).getTime() : null;
  const items = transcript.items || [];
  const transcriptPage = transcript.page || { limit: items.length || 200, next_cursor: null, has_more: false };
  const sessionSpeakers = sortSessionSpeakers(apiItems(speakers, "speakers"));
  const profileItems = [...new Map(sessionSpeakers
    .filter(item => item?.speaker_profile_id != null)
    .map(item => [Number(item.speaker_profile_id), {
      id: Number(item.speaker_profile_id),
      display_name: item.display_name || `Profil #${item.speaker_profile_id}`,
      status: "confirmed",
    }])).values()];
  const attachments = apiItems(attachmentsData, "attachments");
  const suggestions = apiItems(suggestionsData, "suggestions");
  const documents = apiItems(documentsData, "documents");
  const rematchSuggestions = apiItems(rematchData, "suggestions").filter(item => item?.status === "proposed");
  const reprocessJobs = apiItems(reprocessJobsData, "jobs");
  const comparisonJobs = apiItems(comparisonJobsData, "jobs");
  const batchJobs = apiItems(batchTranscriptionsData, "batch_transcriptions", "jobs", "items");
  currentSessionBatchJobs = batchJobs;
  currentSessionDetail = session;
  currentSessionResources = { id: String(id), session, audioData, support14, support18, loaded: new Set() };
  currentSessionTranscriptContext = {
    sessionStartedAt: session.started_at,
    view,
    sessionConfirmedProfiles: null,
    proposalByCluster: null,
    audioArchives: null,
    primaryAudio: null,
    page: transcriptPage,
  };
  const proposalByCluster = new Map();
  for (const suggestion of rematchSuggestions) {
    const cluster = String(suggestion?.speaker_cluster || "");
    if (!cluster) continue;
    const normalized = { ...suggestion, proposal_kind: "rematch", proposal_source: suggestion.text_score != null ? "Acoustique + texte" : "Acoustique" };
    const previous = proposalByCluster.get(cluster);
    if (!previous || Number(normalized.combined_score ?? -Infinity) > Number(previous.combined_score ?? -Infinity)) proposalByCluster.set(cluster, normalized);
  }
  for (const suggestion of suggestions) {
    const cluster = String(suggestion?.speaker_cluster || "");
    if (!cluster || !suggestion?.candidate_profile_id) continue;
    const normalized = { ...suggestion, status: "proposed", proposal_kind: "identity", proposal_source: suggestion.acoustic_score != null ? "LLM + acoustique" : "LLM / texte" };
    const previous = proposalByCluster.get(cluster);
    if (!previous || Number(normalized.combined_score ?? normalized.text_score ?? -Infinity) > Number(previous.combined_score ?? previous.text_score ?? -Infinity)) proposalByCluster.set(cluster, normalized);
  }
  const profileById = new Map(profileItems.map(profile => [Number(profile.id), profile]));
  const sessionConfirmedProfiles = [...new Map(sessionSpeakers
    .filter(speaker => speaker?.speaker_profile_id != null)
    .map(speaker => {
      const profile = profileById.get(Number(speaker.speaker_profile_id));
      return profile?.status === "confirmed" ? [Number(profile.id), profile] : null;
    })
    .filter(Boolean)).values()]
    .sort((a, b) => String(a.display_name || `Profil #${a.id}`).localeCompare(String(b.display_name || `Profil #${b.id}`), "fr", { sensitivity: "base" }));
  const usedIdentifiedProfiles = sessionUsedProfileGroups(sessionSpeakers, profileById);
  const diagnosticLink = view === "segments"
    ? iconAction({ className: "icon-btn active", label: "Revenir à la lecture", iconName: "document", href: `/sessions/${id}?view=utterances` })
    : iconAction({ className: "icon-btn", label: "Afficher le diagnostic des segments", iconName: "info", href: `/sessions/${id}?view=segments` });
  const asideCollapsed = state.sessionAsideCollapsed;
  const validTabs = new Set(["speakers", "context", "documents", "audio"]);
  const requestedTab = params.get("tab");
  if (requestedTab && validTabs.has(requestedTab)) state.sessionAsideTab = requestedTab;
  if (!validTabs.has(state.sessionAsideTab)) state.sessionAsideTab = "speakers";
  if (!support14 && ["context", "documents"].includes(state.sessionAsideTab)) state.sessionAsideTab = "speakers";
  if (!support18 && state.sessionAsideTab === "audio") state.sessionAsideTab = "speakers";
  const activeTab = state.sessionAsideTab;
  const audioArchives = apiItems(audioData, "archives").filter(item => item?.available);
  const primaryAudio = audioArchives[0] || null;
  Object.assign(currentSessionTranscriptContext || {}, { sessionConfirmedProfiles, proposalByCluster, audioArchives, primaryAudio });
  const canContinueClosedSession = session.status === "closed"
    && session.origin === "live_capture"
    && audioArchives.length > 0
    && hasOperation("POST", CONTRACT_PATHS.continueSession);
  const correctionCount = rematchSuggestions.length;
  return `
    <div class="page-head session-page-head">
      <div>
        <a href="/" data-link>← Sessions</a>
        <h1>${esc(session.title || "Conversation sans titre")}</h1>
        <p>${esc(fmtDate(session.started_at, { timeStyle: "short" }))} · ${duration == null ? "en cours" : esc(fmtDuration(duration))} · ${esc(originLabel(session.origin))}</p>
      </div>
      <div class="actions session-head-actions">
        <span class="badge neutral" id="deferred-refresh-indicator" hidden>Données reçues · refresh différé</span>
        <div class="session-action-toolbar" role="toolbar" aria-label="Navigation et actions de la session">
          <span class="session-tab-shortcuts" role="group" aria-label="Ouvrir un onglet du panneau latéral">
            ${sessionTabShortcut("speakers", "Interlocuteurs", "speakers", { badge: usedIdentifiedProfiles.length, active: activeTab === "speakers", stateTone: usedIdentifiedProfiles.length ? "active" : "neutral" })}
            ${support14 ? sessionTabShortcut("context", "Contexte et pièces jointes", "attachment", { badge: "…", active: activeTab === "context", stateTone: "neutral" }) : ""}
            ${support14 ? sessionTabShortcut("documents", "Documents", "document", { badge: "…", active: activeTab === "documents", stateTone: "neutral" }) : ""}
            ${support18 ? sessionTabShortcut("audio", "Audio", "audio", { badge: audioData?.audio_retained ? "●" : "○", active: activeTab === "audio", stateTone: audioData?.keep_audio ? "success" : audioData?.audio_retained ? "active" : "neutral" }) : ""}
          </span>
          <span class="session-toolbar-separator" aria-hidden="true"></span>
          ${sessionActionButton("rename-session", "Renommer la session", "rename")}
          ${canContinueClosedSession ? sessionActionButton("continue-session", "Continuer cette session", "play", "primary") : ""}
          ${sessionActionButton("reconcile-speakers", "Regrouper les locuteurs", "reconcile")}
          ${support16 ? sessionActionButton("rematch-speakers", "Réanalyser les inconnus", "rematch") : ""}
          ${support16 ? sessionActionButton("session-corrections-history", "Historique des corrections", "history") : ""}
          ${sessionActionButton("refine-session", "Améliorer la transcription", "refine", "primary")}
          ${session.status === "closed" && !session.superseded_by_operation_id && hasOperation("POST", CONTRACT_PATHS.sessionSplit) ? sessionActionButton("split-session", "Couper la session en deux", "cut") : ""}
          ${session.status === "closed" && !session.superseded_by_operation_id && hasOperation("POST", CONTRACT_PATHS.sessionsMerge) ? sessionActionButton("merge-session", "Regrouper avec une autre session", "merge") : ""}
          ${sessionActionButton("delete-session", "Supprimer la session", "delete", "danger")}
        </div>
      </div>
    </div>
    ${session.superseded_by_operation_id ? `<div class="alert warn"><strong>Session historique.</strong> Cette source a été remplacée par une opération structurelle <span class="code">${esc(session.superseded_by_operation_id)}</span> et reste disponible pour audit.</div>` : session.structure_operation_id ? `<div class="alert compact-alert"><strong>Session dérivée.</strong> Créée par l’opération structurelle <span class="code">${esc(session.structure_operation_id)}</span>.</div>` : ""}
    <div class="grid two session-layout${asideCollapsed ? " session-layout--aside-collapsed" : ""}">
      <section class="panel transcript-panel">
        <div class="panel__head compact-head">
          <div><h2>Transcript</h2><span class="muted">${view === "segments" ? "Diagnostic segments" : "Lecture"}${correctionCount ? ` · ${esc(correctionCount)} proposition(s) à revoir` : ""}</span></div>
          <div class="actions">
            ${iconAction({ id: "toggle-session-aside", className: "icon-btn session-aside-toggle", label: asideCollapsed ? "Afficher le panneau de session" : "Replier le panneau de session", iconName: "panel", pressed: !asideCollapsed })}
            <div class="segmented" role="group" aria-label="Format des horaires du transcript">
              <button class="segment-button time-mode" type="button" data-time-mode="relative" aria-pressed="${state.timeMode === "relative"}">Depuis le début</button>
              <button class="segment-button time-mode" type="button" data-time-mode="clock" aria-pressed="${state.timeMode === "clock"}">Heure réelle</button>
            </div>
            ${diagnosticLink}
            ${hasOperation("GET", CONTRACT_PATHS.rawTranscriptMarkdown) ? `<details class="transcript-export-menu"><summary class="icon-action icon-btn" title="Exporter le transcript" data-tooltip="Exporter le transcript" aria-label="Exporter le transcript">${icon("download")}</summary><div class="transcript-export-menu__menu"><strong>Exporter</strong><label class="checkbox-line"><input id="export-transcript-timestamps" type="checkbox" checked>Inclure les timestamps</label><button class="btn small secondary export-transcript-markdown" id="export-transcript-markdown" type="button">Markdown brut</button><span class="muted">Sans LLM · aucun document créé</span></div></details>` : ""}
          </div>
        </div>
        <div class="session-audio-dock" id="session-audio-dock" hidden><span id="session-audio-dock-label">Audio de session</span><audio id="session-audio-dock-player" controls preload="metadata"></audio>${iconAction({ id: "close-session-audio-dock", className: "icon-btn", label: "Fermer le lecteur", iconName: "close" })}</div>
        <div class="panel__body transcript-body">${items.length ? `<div class="transcript">${items.map(i => transcriptRow(i, session.started_at, view, sessionConfirmedProfiles, proposalByCluster.get(String(i.speaker_cluster || "")), audioArchiveForTranscriptItem(i, audioArchives, primaryAudio))).join("")}</div><div class="transcript-pagination" id="transcript-pagination" ${transcriptPage?.has_more ? "" : "hidden"}><span class="muted" id="transcript-page-summary">${esc(items.length)} passage(s) chargé(s)</span><button class="btn secondary" id="load-more-transcript" type="button" data-cursor="${esc(transcriptPage?.next_cursor || "")}">Charger la suite</button></div>` : empty("Transcript vide.")}</div>
      </section>
      <aside class="session-aside" id="session-aside" aria-label="Contexte et outils de session">
        <div class="session-aside-frame">
        <nav class="session-aside-tabs" aria-label="Outils de la session">
          <button type="button" data-session-tab="speakers" aria-pressed="${activeTab === "speakers"}">Interlocuteurs <span>${esc(usedIdentifiedProfiles.length)}</span></button>
          ${support14 ? `<button type="button" data-session-tab="context" aria-pressed="${activeTab === "context"}">Contexte <span data-session-tab-count="context">…</span></button><button type="button" data-session-tab="documents" aria-pressed="${activeTab === "documents"}">Documents <span data-session-tab-count="documents">…</span></button>` : ""}
          ${support18 ? `<button type="button" data-session-tab="audio" aria-pressed="${activeTab === "audio"}">Audio <span>${audioData?.audio_retained ? "●" : "○"}</span></button>` : ""}
        </nav>
        <div class="session-aside-content">
        <div class="session-tab-panel" data-session-tab-panel="speakers" ${activeTab === "speakers" ? "" : "hidden"}>
          <section class="panel session-side-panel" id="session-speakers-panel">
            <div class="panel__head compact-head"><div><h2>Interlocuteurs identifiés</h2><span class="muted">Une ligne par profil global utilisé dans la session</span></div><div class="actions"><span class="badge neutral">${esc(usedIdentifiedProfiles.length)}</span>${support14 ? `<button class="btn small secondary" id="generate-identity-suggestions" type="button" title="Calculer des propositions affichées directement dans le transcript">Suggestions IA</button>` : ""}</div></div>
            <div class="panel__body compact-speakers">${usedIdentifiedProfiles.length ? usedIdentifiedProfiles.map(profile => sessionUsedProfileCard(profile)).join("") : empty("Aucun profil identifié n’est utilisé dans cette session. Les speakers locaux restent visibles et éditables directement dans le transcript.")}</div>
          </section>
        </div>
        ${support14 ? `<div class="session-tab-panel" data-session-tab-panel="context" ${activeTab === "context" ? "" : "hidden"}><div class="deferred-loading" data-session-deferred="context" role="status"><span class="deferred-loading__title">Chargement du contexte…</span><span class="deferred-loading__bar"></span><span class="deferred-loading__bar"></span></div></div>` : ""}
        ${support14 ? `<div class="session-tab-panel" data-session-tab-panel="documents" ${activeTab === "documents" ? "" : "hidden"}><div class="deferred-loading" data-session-deferred="documents" role="status"><span class="deferred-loading__title">Chargement des documents et batchs…</span><span class="deferred-loading__bar"></span><span class="deferred-loading__bar"></span></div></div>` : ""}
        ${support18 ? `<div class="session-tab-panel" data-session-tab-panel="audio" ${activeTab === "audio" ? "" : "hidden"}><div class="deferred-loading" data-session-deferred="audio" role="status"><span class="deferred-loading__title">Chargement des outils audio…</span><span class="deferred-loading__bar"></span><span class="deferred-loading__bar"></span></div></div>` : ""}
        <section class="panel session-info"><div class="panel__body"><div class="meta"><span>Statut : ${esc(session.status)}</span><span>${esc(session.visible_segment_count)} / ${esc(session.segment_count)} segments</span><span>${esc(session.speaker_count ?? sessionSpeakers.length)} speaker(s)</span></div></div></section>
        </div>
        </div>
      </aside>
    </div>
    ${matchDialog(id, sessionSpeakers, profileItems, suggestions)}
    ${renameSessionDialog(id, session.title || "")}
    ${support14 ? sessionDocumentDialog() : ""}
    ${sessionStructureDialogs(session)}`;
}
function apiItems(data, ...keys) {
  if (Array.isArray(data)) return data;
  if (Array.isArray(data?.items)) return data.items;
  for (const key of keys) if (Array.isArray(data?.[key])) return data[key];
  return [];
}

async function loadAllSpeakerProfiles() {
  const byId = new Map();
  for (const status of ["confirmed", "unknown", "rejected"]) {
    let offset = 0;
    while (true) {
      const data = await api.speakers({ limit: 200, offset, status });
      const items = apiItems(data, "profiles");
      for (const profile of items) if (profile?.id != null) byId.set(String(profile.id), profile);
      const total = Number(data?.page?.total ?? items.length);
      offset += items.length;
      if (!items.length || offset >= total || items.length < 200) break;
    }
  }
  return [...byId.values()];
}

async function loadAllSpeakerAssignments(profileId) {
  const items = [];
  let offset = 0;
  while (true) {
    const data = await api.speakerAssignments(profileId, { limit: 200, offset });
    const pageItems = apiItems(data, "assignments");
    items.push(...pageItems);
    const total = Number(data?.page?.total ?? items.length);
    offset += pageItems.length;
    if (!pageItems.length || offset >= total || pageItems.length < 200) return { items, page: data?.page || { total: items.length, limit: 200, offset: 0 } };
  }
}

async function loadAssignableSpeakerProfiles() {
  const statuses = ["confirmed", "unknown"];
  const byId = new Map();
  for (const status of statuses) {
    let offset = 0;
    while (true) {
      const data = await api.speakers({ limit: 200, offset, status });
      const items = apiItems(data, "profiles");
      for (const profile of items) {
        if (profile?.id != null && !byId.has(String(profile.id))) byId.set(String(profile.id), profile);
      }
      const total = Number(data?.page?.total ?? items.length);
      offset += items.length;
      if (!items.length || offset >= total || items.length < 200) break;
    }
  }
  return [...byId.values()].sort((a, b) => {
    const aConfirmed = a.status === "confirmed" ? 0 : 1;
    const bConfirmed = b.status === "confirmed" ? 0 : 1;
    if (aConfirmed !== bConfirmed) return aConfirmed - bConfirmed;
    return String(a.display_name || `Profil #${a.id}`).localeCompare(String(b.display_name || `Profil #${b.id}`), "fr", { sensitivity: "base" });
  });
}


// Documents/PJ extraits dans features/session-documents.js.

async function endActivePreview({ silent = false } = {}) {
  const previewId = state.activePreviewId;
  state.activePreviewId = null;
  const audio = document.querySelector("#speaker-preview-audio");
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    audio.hidden = true;
    audio.load();
  }
  const sessionAudio = document.querySelector("#session-audio-dock-player");
  if (sessionAudio) {
    sessionAudio.pause();
    sessionAudio.ontimeupdate = null;
    sessionAudio.onended = null;
    sessionAudio.onerror = null;
    sessionAudio.removeAttribute("src");
    sessionAudio.load();
  }
  document.querySelector("#stop-speaker-preview")?.setAttribute("hidden", "");
  if (!previewId) return;
  try {
    await api.endAudioPreview(previewId);
  } catch (err) {
    if (!silent) showToast(`Impossible de terminer la préécoute : ${err.message}`, true);
  }
}

function renameSessionDialog(id, title) {
  return `<dialog id="rename-session-dialog"><form id="rename-session-form"><div class="dialog__head"><h2>Renommer la session</h2></div><div class="dialog__body"><div class="field"><label for="session-title">Titre</label><input class="input" id="session-title" name="title" required minlength="1" value="${esc(title)}" /></div></div><div class="dialog__foot"><button type="button" class="btn ghost" id="cancel-rename-session">Annuler</button><button class="btn" type="submit">Enregistrer</button></div></form></dialog>`;
}




async function hydrateSessionDeferredTab(sessionId, tab) {
  const ctx = currentSessionResources;
  if (!ctx || ctx.id !== String(sessionId) || ctx.loaded.has(tab)) return;
  const panel = document.querySelector(`[data-session-tab-panel="${tab}"]`);
  if (!panel) return;
  ctx.loaded.add(tab);
  try {
    if (tab === "context" && ctx.support14) {
      const attachmentsData = await api.attachments(sessionId, { limit: 50, offset: 0 });
      const attachments = apiItems(attachmentsData, "attachments");
      const attachmentTotal = Number(attachmentsData?.page?.total ?? attachments.length);
      panel.innerHTML = attachmentsPanel(attachments, attachmentsData?.page).replace('class="panel session-tool-panel"', 'class="panel session-tool-panel session-side-panel" id="session-attachments-panel"');
      const count = document.querySelector('[data-session-tab-count="context"]');
      if (count) count.textContent = String(attachmentTotal);
      const shortcut = document.querySelector('[data-session-tab-target="context"] .session-tab-shortcut__badge');
      if (shortcut) shortcut.textContent = String(attachmentTotal);
      bindSessionDocuments(sessionId);
      return;
    }
    if (tab === "documents" && ctx.support14) {
      const [documentsData, batchData, documentJobsData] = await Promise.all([
        api.sessionDocuments(sessionId, { limit: 50, offset: 0 }),
        hasOperation("GET", CONTRACT_PATHS.sessionBatchTranscriptions) ? api.sessionBatchTranscriptions(sessionId, { limit: 50, offset: 0, include_content: false }).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
        hasOperation("GET", CONTRACT_PATHS.sessionDocumentJobs) ? api.sessionDocumentJobs(sessionId, { limit: 50, offset: 0 }).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
      ]);
      const documents = apiItems(documentsData, "documents");
      const documentTotal = Number(documentsData?.page?.total ?? documents.length);
      const batchJobs = apiItems(batchData, "batch_transcriptions", "jobs", "items");
      const documentJobs = apiItems(documentJobsData, "jobs", "items");
      currentSessionBatchJobs = batchJobs;
      panel.innerHTML = `${sessionBatchPanel(ctx.session, ctx.audioData, batchJobs, batchData?.page)}${documentsPanel(documents, batchJobs, documentsData?.page, documentJobs).replace('class="panel session-tool-panel"', 'class="panel session-tool-panel session-side-panel" id="session-documents-panel"')}`;
      const count = document.querySelector('[data-session-tab-count="documents"]');
      if (count) count.textContent = String(documentTotal);
      const shortcut = document.querySelector('[data-session-tab-target="documents"] .session-tab-shortcut__badge');
      if (shortcut) shortcut.textContent = String(documentTotal);
      bindSessionBatch(sessionId, batchJobs);
      bindSessionDocuments(sessionId);
      return;
    }
    if (tab === "audio" && ctx.support18) {
      const [jobsData, comparisonsData, routingStats] = await Promise.all([
        hasOperation("GET", "/api/v1/sessions/{session_id}/audio/reprocess-jobs") ? api.sessionAudioReprocessJobs(sessionId, 20).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
        hasOperation("GET", CONTRACT_PATHS.sessionSttComparisons) ? api.sessionSttComparisons(sessionId, 20).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
        hasOperation("GET", CONTRACT_PATHS.sttRoutingStats) ? api.sttRoutingStats({ session_id: sessionId, limit: 6 }).catch(() => null) : Promise.resolve(null),
      ]);
      panel.innerHTML = sessionAudioPanel(ctx.audioData, sessionId, apiItems(jobsData, "jobs"), apiItems(comparisonsData, "jobs"), routingStats);
      bindSessionProcessing(sessionId);
    }
  } catch (err) {
    ctx.loaded.delete(tab);
    panel.innerHTML = `<div class="alert error compact-alert" role="alert"><strong>Chargement impossible</strong><span>${esc(err.message || "Erreur inconnue")}</span><button class="btn small secondary retry-session-deferred" type="button" data-tab="${esc(tab)}">Réessayer</button></div>`;
    panel.querySelector('.retry-session-deferred')?.addEventListener('click', () => void hydrateSessionDeferredTab(sessionId, tab));
  }
}

// --- Coordination du workspace Session ------------------------------------

function bindSession(id) {
  bindSessionTranscript(id, { ...(currentSessionTranscriptContext || {}), onRowsAppended: root => bindTranscriptAudioJumps(id, root) });
  bindTranscriptAudioJumps(id);
  void bindSessionStructure(id, currentSessionDetail || { id, status: "closed" });
  document.querySelectorAll("[data-session-tab], [data-session-tab-target]").forEach(button => button.addEventListener("click", () => {
    const tab = button.dataset.sessionTab || button.dataset.sessionTabTarget || "speakers";
    if (tab !== "speakers") void hydrateSessionDeferredTab(id, tab);
  }));
  if (state.sessionAsideTab !== "speakers") void hydrateSessionDeferredTab(id, state.sessionAsideTab);

  const renameDialog = document.querySelector("#rename-session-dialog");
  document.querySelector("#rename-session")?.addEventListener("click", () => {
    beginUiInteraction("rename-session");
    renameDialog?.showModal();
  });
  renameDialog?.addEventListener("close", () => endUiInteraction("rename-session"));
  document.querySelector("#cancel-rename-session")?.addEventListener("click", () => renameDialog?.close());
  document.querySelector("#rename-session-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = new FormData(e.currentTarget).get("title")?.toString().trim();
    if (!title) return;
    const submit = e.currentTarget.querySelector('button[type="submit"]');
    if (submit) submit.disabled = true;
    try {
      await api.renameSession(id, title);
      state.pendingInvalidations.add("sessions.changed");
      showToast("Session renommée.");
      renameDialog?.close();
    } catch (err) {
      showToast(err.message, true);
      if (submit) submit.disabled = false;
    }
  });

  document.querySelector("#delete-session")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    if (button.disabled) return;
    const confirmed = await confirmAction({ title: "Supprimer la session", message: "Supprimer définitivement cette session ?", details: "Transcript, jobs/spool, samples, pièces jointes, documents Markdown, suggestions LLM et données locales seront supprimés. Les profils globaux sont conservés.", confirmLabel: "Supprimer", destructive: true });
    if (!confirmed) return;
    beginUiInteraction("session-delete");
    setSessionActionPending(button, true, "Suppression de la session en cours…");
    try {
      const result = await api.deleteSession(id);
      state.pendingInvalidations.clear();
      const files = Number(result?.deleted_files || 0);
      showToast(`Session supprimée${files ? ` · ${files} fichier(s) local(aux)` : ""}.`);
      endUiInteraction("session-delete", { flush: false });
      navigate("/");
    } catch (err) {
      const friendly = err.code === "active_session_conflict"
        ? "La session live active ne peut pas être supprimée. Crée d’abord une nouvelle session ou ferme/remplace la session active."
        : err.code === "session_busy"
          ? "La session est occupée par un job ou une préécoute active. Termine l’opération puis réessaie."
          : err.code === "session_not_found"
            ? "Cette session n’existe plus."
            : err.message;
      showToast(`${friendly}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
      setSessionActionPending(button, false, "Supprimer la session");
      endUiInteraction("session-delete", { flush: false });
    }
  });

  document.querySelector("#refine-session")?.addEventListener("click", async (e) => {
    const button = e.currentTarget;
    if (button.disabled) return;
    beginUiInteraction("session-refine");
    setSessionActionPending(button, true, "Raffinement en cours…");
    try {
      await api.refineSession(id, false);
      state.pendingInvalidations.add("transcript.changed");
      state.pendingInvalidations.add("speakers.changed");
      showToast("Raffinement terminé.");
    } catch (err) {
      showToast(`${err.message}${err.requestId ? ` · request_id ${err.requestId}` : ""}`, true);
    } finally {
      setSessionActionPending(button, false, "Raffiner la transcription");
      endUiInteraction("session-refine");
    }
  });

}

// --- Compatibilité, SSE et invalidations ---------------------------------

function incompatibilityScreen(health, error) {
  const detected = health?.api_version || "indétectable";
  const message = error ? `L’API locale ne répond pas correctement : ${error.message}` : `La version API ${detected} n’est pas compatible avec cette interface.`;
  app.innerHTML = `<main class="compat"><section class="panel"><div class="panel__body"><span class="badge warn">Compatibilité</span><h1>Interface indisponible</h1><p>${esc(message)}</p><div class="grid cards"><div><strong>Version UI</strong><div class="code">${esc(UI.version)}</div></div><div><strong>API détectée</strong><div class="code">${esc(detected)}</div></div><div><strong>API attendue</strong><div class="code">major ${esc(UI.apiMajor)}, minimum ${esc(UI.apiMinimum)}</div></div></div><p>Action recommandée : mettre à jour le frontend ou le backend afin de rétablir une version API v1 compatible. Aucune écriture métier n’est tentée dans cet état.</p>${errorBox(error || new AmbientApiError("Version incompatible", { code: "api_version_incompatible" }), "Diagnostic")}</div></section></main>`;
}

function connectEvents() {
  state.eventSource?.close();
  state.eventStatus = "connecting";
  const source = new EventSource("/api/v1/events");
  state.eventSource = source;
  const setOnline = () => { state.eventStatus = "online"; refreshHeaderOnly(); };
  source.addEventListener("ready", setOnline);
  source.onopen = setOnline;
  source.onerror = () => { state.eventStatus = "offline"; refreshHeaderOnly(); };
  for (const type of ["sessions.changed", "transcript.changed", "speakers.changed"]) {
    source.addEventListener(type, () => scheduleInvalidation(type));
  }
}

function sessionEditorActive() {
  if (route().name !== "session") return false;
  if (interactionLocked()) return true;
  const active = document.activeElement;
  if (active?.closest?.(".tool-form, #match-form, #rename-session-form")) return true;
  const fileInput = document.querySelector('#attachment-file');
  return Boolean(fileInput?.files?.length);
}

function showSpeakersRefreshBanner() {
  state.speakersStale = true;
  const banner = document.querySelector("#speakers-refresh-banner");
  if (banner) banner.hidden = false;
}

function scheduleInvalidation(type) {
  if (type === "sessions.changed") sessionListResourceCache.clear();
  clearTimeout(state.refreshTimer);
  state.refreshTimer = setTimeout(() => {
    const r = route();
    if (r.name === "speakers" && type === "speakers.changed") {
      showSpeakersRefreshBanner();
      return;
    }
    if (r.name === "session" && ["sessions.changed", "transcript.changed", "speakers.changed"].includes(type)) {
      if (["transcript.changed", "speakers.changed"].includes(type) && Date.now() < state.sessionMutationSuppressUntil) return;
      if (sessionEditorActive()) {
        state.pendingInvalidations.add(type);
        noteDeferredRefresh();
        return;
      }
      void refreshRouteInPlace({ preserveScroll: true });
      return;
    }
    if (type === "sessions.changed" && r.name === "sessions") {
      if (interactionLocked()) {
        state.pendingInvalidations.add(type);
        return;
      }
      void refreshRouteInPlace();
      return;
    }
    if (type === "speakers.changed" && r.name === "speaker") void refreshRouteInPlace();
  }, 350);
}

function refreshHeaderOnly() {
  const dots = document.querySelectorAll(".runtime .status-dot");
  if (dots[1]) dots[1].className = `status-dot ${state.eventStatus === "online" ? "ok" : state.eventStatus === "connecting" ? "warn" : "bad"}`;
}

window.addEventListener("popstate", render);
window.addEventListener("beforeunload", () => {
  clearTimeout(state.sessionBatchPollTimer);
  clearTimeout(state.sessionDocumentPollTimer);
  state.eventSource?.close();
  state.adminEventSource?.close();
  state.adminBlobUrls.forEach(url => URL.revokeObjectURL(url));
  if (state.activePreviewId) {
    fetch(`/api/v1/audio-previews/${encodeURIComponent(state.activePreviewId)}`, { method: "DELETE", keepalive: true }).catch(() => {});
  }
});

document.addEventListener("click", (e) => {
  const link = e.target.closest?.("a[data-link]");
  if (!link || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  if (link.origin !== location.origin) return;
  e.preventDefault();
  navigate(link.pathname + link.search + link.hash);
});

(async function bootstrap() {
  try {
    const health = await api.health();
    state.health = health;
    if (!isCompatible(health.api_version)) return incompatibilityScreen(health);
    await refreshCaptureState({ silent: true });
    connectEvents();
    await render();
  } catch (err) {
    incompatibilityScreen(null, err);
  }
})();
