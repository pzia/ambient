import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const app = fs.readFileSync(new URL("../src/app.js", import.meta.url), "utf8");
const transcript = fs.readFileSync(new URL("../src/features/session-transcript.js", import.meta.url), "utf8");
const processing = fs.readFileSync(new URL("../src/features/session-processing.js", import.meta.url), "utf8");
const documents = fs.readFileSync(new URL("../src/features/session-documents.js", import.meta.url), "utf8");
const build = fs.readFileSync(new URL("../scripts/build.mjs", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));


test("v0.26 conserve API 1.17 et ramène app.js sous 1500 lignes", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.ok(app.split("\n").length < 1500);
  assert.match(app, /createSessionTranscriptFeature/);
  assert.match(app, /bindSessionTranscript\(id(?:,|\))/);
  assert.match(app, /bindSessionProcessing\(sessionId\)/);
  assert.match(app, /bindSessionDocuments\(sessionId\)/);
});


test("Transcript et speakers de session ont leur propre frontière", () => {
  assert.match(transcript, /export function createSessionTranscriptFeature/);
  assert.match(transcript, /function transcriptRow\(/);
  assert.match(transcript, /function bindSessionTranscript\(/);
  assert.match(transcript, /speaker-quick-profile/);
  assert.match(transcript, /acceptSpeakerRematchSuggestion/);
  assert.match(transcript, /undoSpeakerSegmentReassignment/);
  assert.doesNotMatch(transcript, /\bfetch\s*\(/);
});


test("Documents et Audio possèdent leurs bindings sans remonter dans app.js", () => {
  assert.match(documents, /function bindSessionDocuments\(/);
  assert.match(processing, /function bindSessionProcessing\(/);
  assert.doesNotMatch(app, /attachment-upload-form.*addEventListener/s);
  assert.doesNotMatch(app, /session-audio-reprocess.*addEventListener/s);
});


test("la preview audio de session utilise un helper défini et le lease anti-réingestion", () => {
  assert.match(processing, /async function playSessionAudioArchive\(/);
  assert.match(processing, /api\.startSessionAudioPreview\(sessionId, archiveId\)/);
  assert.match(processing, /\/api\/v1\/audio-previews\//);
  assert.match(processing, /state\.activePreviewId = lease\.preview_id/);
  assert.match(app, /sessionAudio\.ontimeupdate = null/);
  assert.doesNotMatch(app, /playSessionAudioArchive\(/);
});


test("le build fingerprint le module transcript", () => {
  assert.match(build, /features\/session-transcript\.js/);
});
