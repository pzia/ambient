import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const json = rel => JSON.parse(fs.readFileSync(path.join(root, rel), "utf8"));
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const spec = json("contracts/current/openapi.json");
const contractManifest = json("contracts/current/manifest.json");
const pkg = json("package.json");
const manifest = json("ambient-ui-manifest.template.json");
const catalog = json("src/generated/api-catalog.json");
const app = readUiRuntimeSource();
const apiSource = read("src/api.js");
const batchSource = read("src/features/session-batch.js");
const statusSource = read("src/features/status.js");
const structureSource = read("src/features/session-structure.js");

function operationCount() {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count++;
  }
  return count;
}

function operation(method, route) {
  return spec.paths?.[route]?.[method.toLowerCase()];
}

test("v0.30 active la Contract Release API 1.21 / backend 1.30 / 106 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.ui_version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(contractManifest.api_version, "1.29.0");
  assert.equal(contractManifest.backend_version, "1.38.0");
  assert.equal(operationCount(), 109);
  assert.equal(catalog.operations.length, 109);
});

test("CCR-041/042 publient Run now et annulation coopérative batch", () => {
  assert.equal(operation("POST", "/api/v1/batch/run-now")?.operationId, "runBatchNow");
  assert.equal(operation("POST", "/api/v1/batch-transcriptions/{batch_id}/cancel")?.operationId, "cancelBatchTranscription");
  assert.deepEqual(spec.components.schemas.BatchTranscription.properties.state.enum, ["pending", "running", "cancelling", "cancelled", "completed", "failed"]);
  assert.ok(spec.components.schemas.BatchTranscription.properties.run_now);
  assert.ok(spec.components.schemas.BatchTranscription.properties.bypassed_guards);
  assert.match(apiSource, /runBatchNow: \(sessionId, forceNewVersion = false\)/);
  assert.match(apiSource, /cancelBatchTranscription: \(batchId\)/);
  assert.match(batchSource, /Lancer maintenant/);
  assert.match(batchSource, /Exécution forcée/);
  assert.match(batchSource, /\["pending", "running", "cancelling"\]/);
  assert.match(batchSource, /stateName === "completed" \? batchDownloadUrl\(job\) : ""/);
});

test("CCR-043 rend le retraitement d'une session déjà batchée explicite", () => {
  assert.ok(spec.components.schemas.BatchStatus.properties.auto_reprocess_completed_sessions);
  assert.match(batchSource, /const enqueueLabel = hasCompleted \? "Retraiter" : "Mettre en file"/);
  assert.match(batchSource, /Aucun changement de modèle ne déclenche de retraitement automatique/);
  assert.match(batchSource, /data-force="\$\{hasCompleted \? "true" : "false"\}"/);
  assert.match(statusSource, /Retraiter automatiquement les sessions déjà batchées/);
});

test("CCR-044 traite les batchs pending comme conséquence du merge et les running comme blockers", () => {
  const mergeResult = spec.components.schemas.SessionMergeResult.properties;
  assert.ok(mergeResult.pending_batch_jobs_to_cancel);
  assert.ok(mergeResult.pending_batch_jobs_cancelled);
  assert.ok(mergeResult.new_batch_will_be_enqueued);
  assert.ok(mergeResult.new_batch);
  assert.match(structureSource, /pending_batch_jobs_to_cancel/);
  assert.match(structureSource, /supersédés par le merge/);
  assert.match(structureSource, /offerCancelMergeBlockers/);
  assert.match(structureSource, /api\.cancelBatchTranscription/);
  assert.match(structureSource, /Nouveau batch enfilé sur la session résultante/);
});

test("CCR-045 sépare Record de la préférence Live via capture/state", () => {
  assert.equal(operation("GET", "/api/v1/capture/state")?.operationId, "getCaptureState");
  assert.equal(operation("PATCH", "/api/v1/capture/state")?.operationId, "patchCaptureState");
  assert.deepEqual(spec.components.schemas.CaptureState.required, ["recording_enabled", "live_transcription_preference", "live_transcription_active"]);
  assert.deepEqual(Object.keys(spec.components.schemas.CaptureStatePatch.properties).sort(), ["live_transcription_preference", "recording_enabled"]);
  assert.match(apiSource, /captureState: \(\) => ambientFetch\("\/api\/v1\/capture\/state"\)/);
  assert.match(apiSource, /patchCaptureState: \(payload\) => ambientFetch\("\/api\/v1\/capture\/state"/);
  assert.match(app, /id="record-toggle"/);
  assert.match(app, /id="live-transcription-toggle"/);
  assert.match(app, /api\.patchCaptureState\(\{ \[field\]: next \}\)/);
  assert.match(app, /livePreferred = capture\.live_transcription_preference === true/);
  assert.match(app, /liveActive = capture\.live_transcription_active === true/);
});

test("Status expose annulation batch et contrôles Record/Live sans confondre préférence et activité", () => {
  assert.match(statusSource, /cancel-status-batch/);
  assert.match(statusSource, /String\(result\?\.state \|\| ""\)\.toLowerCase\(\) === "cancelling"/);
  assert.match(statusSource, /\["cancelled", "completed", "failed"\]/);
  assert.match(statusSource, /data-field="recording_enabled"/);
  assert.match(statusSource, /data-field="live_transcription_preference"/);
  assert.match(statusSource, /api\.patchCaptureState\(\{ \[field\]: !Boolean\(current\[field\]\) \}\)/);
});

test("l'explorateur Admin ne référence plus les helpers Pause/Reprise supprimés", () => {
  const admin = read("src/features/admin.js");
  assert.doesNotMatch(admin, /scheduleCaptureHealthReconciliation/);
  assert.doesNotMatch(admin, /refreshCaptureControl/);
  assert.match(admin, /await refreshCaptureState\?\.\(\{ silent: true \}\)/);
  assert.doesNotMatch(app, /scheduleCaptureHealthReconciliation,/);
});
