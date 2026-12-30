import test from "node:test";
import assert from "node:assert/strict";
import { createSessionTranscriptFeature } from "../src/features/session-transcript.js";

function noop() {}

function createFeature({ hasOperation = () => false } = {}) {
  return createSessionTranscriptFeature({
    api: {},
    state: { timeMode: "relative" },
    hasOperation,
    esc: value => String(value ?? ""),
    fmtDate: value => String(value ?? ""),
    fmtDuration: value => String(value ?? ""),
    fmtTime: value => String(value ?? ""),
    formatConfidence: value => String(value ?? ""),
    absoluteUtteranceClock: () => "10:00:00",
    absoluteUtteranceTime: () => "10:00:00",
    relativeTimestamp: () => "00:00",
    resourceIndicator: () => "",
    iconAction: ({ label = "" } = {}) => `<button>${label}</button>`,
    icon: name => `<svg data-icon="${name}"></svg>`,
    speechItem: ({ detailsHtml = "", speakerHtml = "", rowActionsHtml = "", text = "" } = {}) => `${detailsHtml}${speakerHtml}<p>${text}</p>${rowActionsHtml}`,
    CONTRACT_PATHS: {},
    beginUiInteraction: noop,
    endUiInteraction: noop,
    showToast: noop,
    confirmAction: async () => false,
    promptText: async () => null,
    refreshRouteInPlace: noop,
    navigate: noop,
    apiItems: value => value || [],
    endActivePreview: noop,
    setSessionActionPending: noop,
    loadAssignableSpeakerProfiles: async () => [],
  });
}

test("session transcript injecte icon() et peut rendre une ligne", () => {
  const feature = createFeature();
  const html = feature.transcriptRow(
    { id: 1, text: "Bonjour", started_at_ms: 0, ended_at_ms: 1000, speaker_cluster: "S1" },
    "2026-09-07T08:00:00Z",
    "segments",
    [],
    null,
    null,
  );
  assert.match(html, /data-icon="info"/);
  assert.match(html, /Bonjour/);
});

test("un passage sans speaker_cluster reste attribuable à un profil via la réaffectation ciblée", () => {
  const feature = createFeature({
    hasOperation: (method, path) => method === "POST" && path === "/api/v1/sessions/{session_id}/speaker-segment-reassignments",
  });
  const html = feature.transcriptRow(
    { id: 7, text: "Qui parle ?", started_at_ms: 0, ended_at_ms: 1000, speaker_cluster: null, speaker_profile_id: null },
    "2026-09-07T08:00:00Z",
    "segments",
    [],
    null,
    null,
  );
  assert.match(html, /Interlocuteur non identifié/);
  assert.match(html, /reassign-speaker-passage/);
  assert.match(html, /data-segment-ids="7"/);
  assert.match(html, /Attribuer ce passage à une personne/);
  assert.doesNotMatch(html, /detach-speaker-passage/);
});
