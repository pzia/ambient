import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createSessionBatchFeature } from "../src/features/session-batch.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const json = rel => JSON.parse(read(rel));
const pkg = json("package.json");
const manifest = json("ambient-ui-manifest.template.json");
const contractManifest = json("contracts/current/manifest.json");
const spec = json("contracts/current/openapi.json");
const catalog = json("src/generated/api-catalog.json");
const apiSource = read("src/api.js");
const batchSource = read("src/features/session-batch.js");
const statusSource = read("src/features/status.js");
const handoffUpdater = read("scripts/update_ui_handoff.py");
const buildSource = read("scripts/build.mjs");
const boundary = read("BACKEND_FRONTEND_BOUNDARY.md");
const ccrBacklog = read("CCR_BACKLOG.md");

function operationCount() {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count += 1;
  }
  return count;
}

test("v0.27 active la Contract Release officielle API 1.18 / backend 1.27", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(contractManifest.api_version, "1.29.0");
  assert.equal(contractManifest.backend_version, "1.38.0");
  assert.equal(contractManifest.source_of_truth, "openapi.yaml");
  assert.equal(operationCount(), 109);
  assert.equal(catalog.operations.length, 109);
});

test("API 1.18 publie exactement les nouvelles opérations batch mutables/compare/promote", () => {
  assert.equal(spec.paths["/api/v1/batch-transcriptions/{batch_id}"].delete.operationId, "deletePendingBatchTranscription");
  assert.equal(spec.paths["/api/v1/batch-transcriptions/{batch_id}/comparison"].get.operationId, "compareBatchTranscription");
  assert.equal(spec.paths["/api/v1/batch-transcriptions/{batch_id}/promote"].post.operationId, "promoteBatchTranscription");
  assert.ok(spec.components.schemas.BatchTranscription.properties.display_name);
  assert.ok(spec.components.schemas.BatchStatus.properties.config_source);
  assert.match(apiSource, /deletePendingBatchTranscription:/);
  assert.match(apiSource, /compareBatchTranscription:/);
  assert.match(apiSource, /promoteBatchTranscription:/);
});

test("Status conserve sa vue Batch dédiée et exploite la progression publiée par API 1.25", () => {
  assert.match(statusSource, /\["batch", "Batch"\]/);
  assert.match(statusSource, /active_mode/);
  assert.match(statusSource, /config_source/);
  assert.match(statusSource, /guarded\.join\(" · "\)/);
  assert.match(statusSource, /progression backend fondée sur les chunks terminés/i);
  assert.match(statusSource, /<progress class="batch-progress"/);
  assert.doesNotMatch(statusSource, /estimated_remaining|progress_percent|progress_ratio/);
});

test("les cartes batch utilisent display_name et la promotion impose dry-run puis confirmation", () => {
  const feature = createSessionBatchFeature({
    api: {}, state: {}, esc: value => String(value ?? ""), fmtDate: value => String(value ?? ""),
    hasOperation: () => true,
    CONTRACT_PATHS: {
      sessionBatchTranscriptions: "/api/v1/sessions/{session_id}/batch-transcriptions",
      batchTranscription: "/api/v1/batch-transcriptions/{batch_id}",
      batchComparison: "/api/v1/batch-transcriptions/{batch_id}/comparison",
      batchPromote: "/api/v1/batch-transcriptions/{batch_id}/promote",
    },
    beginUiInteraction() {}, endUiInteraction() {}, showToast() {}, confirmAction: async () => true,
    refreshRouteInPlace: async () => {},
  });
  const html = feature.sessionBatchPanel(
    { status: "closed" },
    { archives: [{ available: true }] },
    [{ id: "b1", display_name: "Whisper small", backend: "local_whisper", model: "small", config_hash: "deadbeef", state: "completed" }],
  );
  assert.match(html, /<strong>Whisper small<\/strong>/);
  assert.match(html, /config deadbeef/);
  assert.match(html, />Comparer</);
  assert.match(batchSource, /promoteBatchTranscription\(batchId, \{ dry_run: true \}\)/);
  assert.match(batchSource, /await confirmAction\(/);
  assert.match(batchSource, /promoteBatchTranscription\(batchId, \{ dry_run: false \}\)/);
});

test("CCR-032/034 restent backend-CLI et le gap de progression batch est fermé par CCR-055", () => {
  for (const id of ["CCR-031", "CCR-032", "CCR-033", "CCR-034", "CCR-035"]) {
    assert.match(ccrBacklog, new RegExp(id));
  }
  assert.match(boundary, /CCR-032[\s\S]*backend\/CLI-only/i);
  assert.match(boundary, /CCR-034[\s\S]*backend\/CLI-only/i);
  assert.match(ccrBacklog, /CCR-055/);
  assert.match(ccrBacklog, /Aucun gap HTTP connu/i);
});

test("le handoff frontend est importé séparément et ne peut pas remplacer le contrat", () => {
  assert.equal(json("handoff/current/contracts/openapi.json").info.version, "1.29.0");
  assert.match(read("handoff/current/FRONTEND_HANDOFF-v1.29.0.md"), /Frontend handoff — API 1\.29\.0/);
  assert.match(handoffUpdater, /handoff_api != active_api/);
  assert.match(handoffUpdater, /Contrat actif inchangé/);
  assert.doesNotMatch(handoffUpdater, /CURRENT\s*=\s*ROOT\s*\/\s*"contracts"/);
  assert.equal(pkg.scripts["update:handoff"], "python3 scripts/update_ui_handoff.py");
  assert.equal(pkg.scripts["update:legacy-handoff"], "python3 scripts/update_handoff.py");
  assert.doesNotMatch(buildSource, /handoff\//);
  assert.doesNotMatch(buildSource, /handoff_bundle_version/);
});
