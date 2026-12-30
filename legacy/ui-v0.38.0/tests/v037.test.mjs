import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { createSessionBatchFeature } from "../src/features/session-batch.js";
import { createSessionDocumentsFeature } from "../src/features/session-documents.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const json = rel => JSON.parse(fs.readFileSync(path.join(ROOT, rel), "utf8"));
const esc = value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const fmtDate = value => String(value || "—");

function batchFeature() {
  return createSessionBatchFeature({
    api: {}, state: {}, esc, fmtDate,
    hasOperation: () => true,
    CONTRACT_PATHS: { batchCancel: "/cancel", batchTranscription: "/batch/{id}", batchComparison: "/comparison", sessionBatchTranscriptions: "/sessions/{id}/batch" },
    beginUiInteraction() {}, endUiInteraction() {}, showToast() {},
    confirmAction: async () => true, refreshRouteInPlace: async () => {},
  });
}

function documentsFeature() {
  return createSessionDocumentsFeature({
    api: {}, state: {}, esc, showToast() {}, fmtDate, formatBytes: value => String(value),
    documentActions: id => `<button data-id="${id}">doc</button>`,
    iconAction: () => "", icon: name => `[${name}]`,
    beginUiInteraction() {}, endUiInteraction() {}, confirmAction: async () => true,
  });
}

test("v0.38.0 active API 1.28 / backend 1.37 / SQLite v25 avec 109 opérations", () => {
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").api.minimum, "1.29.0");
  assert.equal(json("contracts/current/openapi.json").info.version, "1.29.0");
  assert.equal(json("contracts/current/manifest.json").backend_version, "1.38.0");
  const spec = json("contracts/current/openapi.json");
  const count = Object.values(spec.paths).reduce((sum, item) => sum + Object.keys(item).filter(key => ["get", "post", "put", "patch", "delete"].includes(key)).length, 0);
  assert.equal(count, 109);
});

test("API 1.28 expose les variantes de documents et l’état de nettoyage LLM", () => {
  const spec = json("contracts/current/openapi.json");
  const doc = spec.components.schemas.SessionDocument;
  const batch = spec.components.schemas.BatchTranscription;
  assert.deepEqual(doc.properties.variant.enum, ["generated", "raw", "cleaned"]);
  for (const field of ["raw_markdown", "raw_document_id", "cleanup_document_id", "cleanup_state", "cleanup_attempts", "cleanup_provider", "cleanup_model", "cleanup_last_error", "cleanup_next_attempt_at", "cleanup_updated_at"]) {
    assert.ok(batch.properties[field], field);
  }
});

test("un STT completed + cleanup pending reste présenté comme STT terminé, nettoyage en attente", () => {
  const html = batchFeature().batchJobRow({
    id: "b-1", state: "completed", display_name: "Batch test", cleanup_state: "pending",
    raw_document_id: 10, document_id: 10, completed_at: "2026-09-14T18:00:00Z",
  });
  assert.match(html, /STT terminé/);
  assert.match(html, /nettoyage LLM en attente/);
  assert.doesNotMatch(html, /STT en erreur/);
});

test("Documents affiche Brut/Nettoyé et conserve le bouton d’export transcript brut", () => {
  const feature = documentsFeature();
  const html = feature.documentsPanel([
    { id: 10, mode: "batch_transcript", variant: "raw", batch_transcription_id: "b-1", filename: "raw.md", created_at: "2026-09-14T18:00:00Z" },
    { id: 11, mode: "batch_transcript", variant: "cleaned", batch_transcription_id: "b-1", filename: "cleaned.md", created_at: "2026-09-14T18:05:00Z" },
  ], [{ id: "b-1", state: "completed", backend: "local_moss", model: "moss", raw_document_id: 10, cleanup_document_id: 11 }]);
  assert.match(html, /Exporter le transcript \(\.md\)/);
  assert.match(html, />Brut</);
  assert.match(html, />Nettoyé</);
});

test("l’importeur de handoff accepte le layout compact 1.28 sans manifest source", () => {
  const script = fs.readFileSync(path.join(ROOT, "scripts/update_ui_handoff.py"), "utf8");
  assert.match(script, /Bundle compact 1\.28\+/);
  assert.match(script, /ensure_handoff_manifest/);
  assert.equal(json("handoff/current/manifest.json").api_version, "1.29.0");
});
