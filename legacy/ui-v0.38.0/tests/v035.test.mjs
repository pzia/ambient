import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  BATCH_STATUS_VALUES,
  DEFAULT_BATCH_STATUS_VALUES,
  batchStatusFiltersFromSearch,
  batchStatusFilterParam,
} from "../src/features/status.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = relative => fs.readFileSync(path.join(root, relative), "utf8");
const json = relative => JSON.parse(read(relative));
const spec = json("contracts/current/openapi.json");
const statusSource = read("src/features/status.js");
const adminSource = read("src/features/admin.js");
const operationCount = Object.values(spec.paths).reduce((sum, item) => sum + Object.keys(item).filter(method => ["get", "post", "put", "patch", "delete", "options", "head", "trace"].includes(method)).length, 0);

const values = set => [...set];

test("v0.38.0 active API 1.26 / backend 1.35 / SQLite v23 sans nouvelle route", () => {
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(json("contracts/current/manifest.json").backend_version, "1.38.0");
  assert.equal(json("handoff/current/manifest.json").sqlite_schema_version, 25);
  assert.equal(operationCount, 109);
});

test("le filtre Status → Batch est sérialisable dans l’URL et restaurable après F5", () => {
  assert.deepEqual(values(batchStatusFiltersFromSearch("?view=batch")), DEFAULT_BATCH_STATUS_VALUES);
  assert.deepEqual(values(batchStatusFiltersFromSearch("?view=batch&batch_status=running,failed")), ["running", "failed"]);
  assert.deepEqual(values(batchStatusFiltersFromSearch("?view=batch&batch_status=running,unknown")), ["running"]);
  assert.deepEqual(values(batchStatusFiltersFromSearch("?view=batch&batch_status=all")), BATCH_STATUS_VALUES);
  assert.deepEqual(values(batchStatusFiltersFromSearch("?view=batch&batch_status=none")), []);
  assert.deepEqual(values(batchStatusFiltersFromSearch("?view=batch&batch_status=unknown")), DEFAULT_BATCH_STATUS_VALUES);
  assert.equal(batchStatusFilterParam(new Set(DEFAULT_BATCH_STATUS_VALUES)), null);
  assert.equal(batchStatusFilterParam(new Set(BATCH_STATUS_VALUES)), "all");
  assert.equal(batchStatusFilterParam(new Set()), "none");
  assert.equal(batchStatusFilterParam(new Set(["failed", "running"])), "running,failed");
  assert.match(statusSource, /history\.replaceState\(history\.state, "", next\)/);
  assert.match(statusSource, /activeView === "batch"\) state\.batchStatusFilters = batchStatusFiltersFromSearch\(location\.search\)/);
});

test("API 1.26 ajoute local_vosk de façon additive et l’UI le présente comme Vosk", () => {
  const schemas = spec.components.schemas;
  const backendEnums = [
    schemas.Health.properties.stt_backend.enum,
    schemas.SttStatus.properties.backend.enum,
    schemas.SttBackendDescriptor.properties.id.enum,
    schemas.SttBackendCatalog.properties.selected.enum,
    schemas.SttComparisonTarget.properties.backend.enum,
    schemas.SttSelectionScopeState.properties.backend.enum,
    schemas.SttModelDescriptor.properties.backend.enum,
    schemas.SttSelectionResult.properties.backend.enum,
  ];
  for (const backendEnum of backendEnums) assert.ok(backendEnum.includes("local_vosk"));
  assert.match(statusSource, /local_vosk:\s*"Vosk"/);
  assert.match(statusSource, /stt\.local_vosk\?\.model/);
  assert.match(adminSource, /Vosk/);
  assert.match(adminSource, /Status → STT/);
});

test("CCR-056 ne change pas capture/state : l’UI conserve l’état backend après restart", () => {
  const capture = spec.components.schemas.CaptureState;
  assert.deepEqual(capture.required, ["recording_enabled", "live_transcription_preference", "live_transcription_active"]);
  assert.equal(spec.paths["/api/v1/capture/state"].get.operationId, "getCaptureState");
  assert.equal(spec.paths["/api/v1/capture/state"].patch.operationId, "patchCaptureState");
  assert.match(statusSource, /restaurés tels quels après restart/);
  assert.doesNotMatch(read("src/app.js"), /recording_enabled\s*:\s*true/);
});
