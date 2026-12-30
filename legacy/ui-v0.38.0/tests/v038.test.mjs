import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

import { createSessionDocumentsFeature } from "../src/features/session-documents.js";

const json = rel => JSON.parse(fs.readFileSync(new URL(`../${rel}`, import.meta.url), "utf8"));
const read = rel => fs.readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const esc = value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");

function documentsFeature() {
  return createSessionDocumentsFeature({
    api: {}, state: {}, esc, showToast() {}, fmtDate: value => String(value || "—"), formatBytes: value => String(value),
    documentActions: id => `<button data-document-id="${id}">doc</button>`, iconAction: () => "", icon: name => `[${name}]`,
    beginUiInteraction() {}, endUiInteraction() {}, confirmAction: async () => true, refreshRouteInPlace: async () => {},
  });
}

test("v0.38.0 active API 1.29 / backend 1.38 / SQLite v25 avec 109 opérations", () => {
  const spec = json("contracts/current/openapi.json");
  const manifest = json("contracts/current/manifest.json");
  const handoff = json("handoff/current/manifest.json");
  const count = Object.values(spec.paths).reduce((sum, item) => sum + Object.keys(item).filter(key => ["get", "post", "put", "patch", "delete"].includes(key)).length, 0);
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(manifest.backend_version, "1.38.0");
  assert.equal(handoff.sqlite_schema_version, 25);
  assert.equal(count, 109);
});

test("API 1.29 rend la génération de documents asynchrone et observable", () => {
  const spec = json("contracts/current/openapi.json");
  const post = spec.paths["/api/v1/sessions/{session_id}/documents"].post;
  assert.ok(post.responses["202"]);
  assert.equal(post.responses["202"].content["application/json"].schema.$ref, "#/components/schemas/DocumentGenerationJob");
  assert.ok(spec.paths["/api/v1/document-jobs/{job_id}"].get);
  assert.ok(spec.paths["/api/v1/sessions/{session_id}/document-jobs"].get);
  assert.deepEqual(spec.components.schemas.DocumentGenerationJob.properties.state.enum, ["pending", "running", "retry_wait", "completed", "failed", "cancelled"]);
  const api = read("src/api.js");
  assert.match(api, /sessionDocumentJobs:/);
  assert.match(api, /documentJob:/);
});

test("Documents affiche la file persistante et identifie les jobs post-batch", () => {
  const html = documentsFeature().documentsPanel([], [], null, [{
    id: "job-1", mode: "summary", state: "retry_wait", attempts: 2,
    batch_transcription_id: "batch-1", next_attempt_at: "2026-10-19T23:00:00Z",
    last_error: "provider unavailable", updated_at: "2026-10-19T22:59:00Z",
  }]);
  assert.match(html, /File documentaire/);
  assert.match(html, /Nouvel essai/);
  assert.match(html, /post-batch/);
  assert.match(html, /2 tentatives/);
  assert.match(html, /provider unavailable/);
  assert.match(html, /Exporter le transcript \(\.md\)/);
});

test("la génération utilisateur traite le POST comme un job planifié et le polling suit la session", () => {
  const docs = read("src/features/session-documents.js");
  const state = read("src/state.js");
  assert.match(docs, /const job = await api\.generateSessionDocument/);
  assert.match(docs, /planifié · suivi dans la file documentaire/);
  assert.match(docs, /api\.sessionDocumentJobs\(sessionId/);
  assert.match(docs, /scheduleDocumentJobPolling\(sessionId\)/);
  assert.match(state, /sessionDocumentPollTimer: null/);
});

test("le ReferenceError relativeTimestamp de la fiche locuteur est corrigé par injection explicite", () => {
  const app = read("src/app.js");
  const speakers = read("src/features/speakers.js");
  assert.match(speakers, /speechItem,\s*relativeTimestamp,/);
  const factory = app.slice(app.indexOf("createSpeakersFeature({"), app.indexOf("const {\n  sessionStructureDialogs"));
  assert.match(factory, /relativeTimestamp/);
});

test("les deux demandes batch précédentes restent ouvertes faute de contrat 1.29", () => {
  const backlog = read("BACKLOG.md");
  assert.match(backlog, /Batch arrêté : ne pas le relancer automatiquement avant une plage de nuit/);
  assert.match(backlog, /Split de session : réutiliser\/découper la retranscription batch existante/);
  const types = read("contracts/current/typescript/ambient-api.ts");
  assert.doesNotMatch(types, /manual_stop_until_unrestricted|resume_not_before|batch_reuse/);
});
