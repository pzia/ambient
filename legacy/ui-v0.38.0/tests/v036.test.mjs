import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = relative => fs.readFileSync(path.join(root, relative), "utf8");
const json = relative => JSON.parse(read(relative));
const spec = json("contracts/current/openapi.json");
const app = read("src/app.js");
const api = read("src/api.js");
const transcript = read("src/features/session-transcript.js");
const documents = read("src/features/session-documents.js");
const operationCount = Object.values(spec.paths).reduce((sum, item) => sum + Object.keys(item).filter(method => ["get", "post", "put", "patch", "delete", "options", "head", "trace"].includes(method)).length, 0);

test("v0.38.0 active API 1.27 / backend 1.36 / SQLite v23 avec 109 opérations", () => {
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(json("contracts/current/manifest.json").backend_version, "1.38.0");
  assert.equal(json("handoff/current/manifest.json").sqlite_schema_version, 25);
  assert.equal(operationCount, 109);
});

test("CCR-058 expose l'export Markdown brut sans document LLM", () => {
  const route = spec.paths["/api/v1/sessions/{session_id}/transcript.md"]?.get;
  assert.equal(route?.operationId, "downloadRawTranscriptMarkdown");
  assert.ok(route?.parameters?.some(parameter => parameter.name === "timestamps"));
  assert.equal(route?.responses?.["200"]?.content?.["text/markdown"]?.schema?.type, "string");
  assert.match(api, /downloadRawTranscriptMarkdown:/);
  assert.match(api, /headers\.set\("Accept", "text\/markdown"\)/);
  assert.match(app, /Markdown brut/);
  assert.match(app, /export-transcript-timestamps/);
  assert.match(documents, /Exporter le transcript \(\.md\)/);
  assert.match(documents, /export-transcript-markdown/);
  assert.match(transcript, /querySelectorAll\("\.export-transcript-markdown"\)/);
  assert.match(transcript, /empty_transcript/);
  assert.match(transcript, /Sans LLM|raw-transcript-export/);
});

test("le backlog speaker autorise l'attribution ciblée même sans speaker_cluster", () => {
  assert.match(transcript, /const canReassign = hasOperation\([\s\S]*?&& passageSegmentIds\.length;/);
  assert.doesNotMatch(transcript, /const canReassign[^\n]*&& item\.speaker_cluster/);
  assert.match(transcript, /unresolved-speaker-trigger reassign-speaker-passage/);
  assert.match(transcript, /Attribuer un interlocuteur à ce passage/);
  assert.match(transcript, /if \(!hasSourceCluster && !profileId\) return showToast\("Choisis un profil confirmé\.", true\)/);
});
