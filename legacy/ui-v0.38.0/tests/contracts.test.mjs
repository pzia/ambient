import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const spec = JSON.parse(fs.readFileSync(path.join(root, "contracts/current/openapi.json"), "utf8"));
const app = readUiRuntimeSource();
const api = fs.readFileSync(path.join(root, "src/api.js"), "utf8");

const required = [
  "/api/v1/health", "/api/v1/sessions", "/api/v1/sessions/{session_id}",
  "/api/v1/sessions/{session_id}/transcript", "/api/v1/sessions/{session_id}/speakers",
  "/api/v1/sessions/{session_id}/speaker-matches", "/api/v1/speakers",
  "/api/v1/speakers/{profile_id}", "/api/v1/speakers/{profile_id}/samples",
  "/api/v1/sessions/{session_id}/speakers/{speaker_cluster}/samples",
  "/api/v1/sessions/{session_id}/speaker-samples/{sample_id}/preview",
  "/api/v1/audio-previews/{preview_id}/media", "/api/v1/audio-previews/{preview_id}",
  "/api/v1/speakers/{profile_id}/merge", "/api/v1/speakers/{profile_id}/split",
  "/api/v1/speaker-operations", "/api/v1/speaker-operations/{operation_id}/undo",
  "/api/v1/sessions/{session_id}/attachments", "/api/v1/session-attachments/{attachment_id}",
  "/api/v1/sessions/{session_id}/speaker-identity-suggestions",
  "/api/v1/sessions/{session_id}/documents", "/api/v1/session-documents/{document_id}",
  "/api/v1/search", "/api/v1/events", "/api/v1/control/pause", "/api/v1/control/resume"
];

test("les endpoints utilisés existent dans OpenAPI", () => {
  for (const endpoint of required) assert.ok(spec.paths[endpoint], endpoint);
});

test("le code applicatif n'embarque aucune URL backend absolue", () => {
  assert.doesNotMatch(api, /https?:\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?\/api/i);
});

test("les appels runtime sont relatifs et SSE respecte le contrat", () => {
  assert.match(app, /EventSource\("\/api\/v1\/events"\)/);
  assert.match(api, /fetch\(path/);
  assert.match(api, /path\.startsWith\("\/api\/v1\/"\)/);
});

test("la stratégie d'erreur exploite code et request_id", () => {
  assert.match(api, /payload\?\.error\?\.code/);
  assert.match(api, /payload\?\.error\?\.request_id/);
});

test("le matching respecte le choix sans mutation 'je ne sais pas'", () => {
  assert.match(app, /decision === "unknown"/);
  assert.match(app, /profile_id: null, display_name: displayName/);
});


test("la désidentification suit exactement CCR-001 released et est gated par version API", () => {
  assert.match(api, /unidentifySpeaker: \(id, speakerCluster\) => ambientFetch\(`\/api\/v1\/sessions\/\$\{encodeURIComponent\(id\)\}\/speaker-matches\/\$\{encodeURIComponent\(speakerCluster\)\}`/);
  assert.match(app, /hasOperation\("DELETE", "\/api\/v1\/sessions\/\{session_id\}\/speaker-matches\/\{speaker_cluster\}"\)/);
  assert.match(app, /speaker_cluster_not_found/);
});


test("la preview CCR-002 reste locale et n'utilise jamais le micro navigateur", () => {
  assert.match(api, /sessionSpeakerAudioSamples:/);
  assert.match(api, /startAudioPreview:/);
  assert.match(api, /endAudioPreview:/);
  assert.ok(api.includes('/api/v1/audio-previews/'));
  assert.doesNotMatch(app + api, /getUserMedia|MediaRecorder/);
});

test("merge split audit undo suivent le contrat API 1.3", () => {
  assert.match(api, /mergeSpeaker:/);
  assert.match(api, /splitSpeaker:/);
  assert.match(api, /speakerOperations:/);
  assert.match(api, /undoSpeakerOperation:/);
  assert.match(app, /hasOperation\("POST", "\/api\/v1\/speakers\/\{profile_id\}\/merge"\)/);
});
