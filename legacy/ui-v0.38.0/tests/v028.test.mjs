import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const json = rel => JSON.parse(read(rel));
const pkg = json("package.json");
const manifest = json("ambient-ui-manifest.template.json");
const contractManifest = json("contracts/current/manifest.json");
const spec = json("contracts/current/openapi.json");
const catalog = json("src/generated/api-catalog.json");
const apiSource = read("src/api.js");
const appSource = read("src/app.js");
const statusSource = read("src/features/status.js");
const updater = read("scripts/update_ui_handoff.py");
const ccrBacklog = read("CCR_BACKLOG.md");
const boundary = read("BACKEND_FRONTEND_BOUNDARY.md");

function operationCount() {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count += 1;
  }
  return count;
}

test("v0.28 active API 1.19 / backend 1.28 / 102 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(contractManifest.api_version, "1.29.0");
  assert.equal(contractManifest.backend_version, "1.38.0");
  assert.equal(operationCount(), 109);
  assert.equal(catalog.operations.length, 109);
});

test("CCR-036 publie et encapsule la sélection STT Live/Batch", () => {
  assert.equal(spec.paths["/api/v1/stt"].get.operationId, "getSttSelection");
  assert.equal(spec.paths["/api/v1/stt"].patch.operationId, "setSttSelection");
  assert.equal(spec.paths["/api/v1/stt/models"].get.operationId, "listSttModels");
  assert.ok(spec.components.schemas.SttModelDescriptor.properties.selectable);
  assert.ok(spec.components.schemas.SttSelectionStatus.properties.restart_required);
  assert.match(apiSource, /sttSelection: \(\) => ambientFetch\("\/api\/v1\/stt"\)/);
  assert.match(apiSource, /sttModels: \(\) => ambientFetch\("\/api\/v1\/stt\/models"\)/);
  assert.match(apiSource, /setSttSelection: \(scope, modelId\).*scope, model_id: modelId/);
  assert.match(appSource, /sttSelection: "\/api\/v1\/stt"/);
});

test("Status → STT respecte selectable, scopes indépendants et restart_required", () => {
  assert.match(statusSource, /\["stt", "STT"\]/);
  assert.match(statusSource, /item\?\.selectable === true/);
  assert.match(statusSource, /sttSelectionScopePanel\("live"/);
  assert.match(statusSource, /sttSelectionScopePanel\("batch"/);
  assert.match(statusSource, /restart_required/);
  assert.match(statusSource, /setSttSelection\(scope, modelId\)/);
  assert.doesNotMatch(statusSource, /model_path\s*:\s*|path\s*:\s*modelId/);
});

test("CCR-037 projette guarded/unrestricted sans recalculer les fenêtres", () => {
  const schedule = spec.components.schemas.BatchSchedule.properties;
  assert.ok(schedule.guarded_windows);
  assert.ok(schedule.unrestricted_windows);
  assert.deepEqual(schedule.active_mode.enum, ["closed", "guarded", "unrestricted"]);
  assert.match(statusSource, /schedule\.guarded_windows/);
  assert.match(statusSource, /schedule\.unrestricted_windows/);
  assert.match(statusSource, /schedule\.active_mode/);
  assert.match(statusSource, /schedule\.block_reason/);
  assert.match(statusSource, /Batch si machine libre/);
  assert.match(statusSource, /Batch autorisé même en activité/);
  assert.match(statusSource, /Compatibilité API 1\.18/);
});

test("le handoff 1.19 est archivé dans son layout natif sans devenir normatif", () => {
  assert.equal(json("handoff/current/manifest.json").api_version, "1.29.0");
  assert.equal(json("handoff/current/contracts/openapi.json").info.version, "1.29.0");
  assert.match(read("handoff/current/FRONTEND_HANDOFF-v1.29.0.md"), /Frontend handoff — API 1\.29\.0/);
  assert.match(updater, /handoff_openapi_path/);
  assert.match(updater, /contracts" \/ "openapi\.json/);
  assert.match(updater, /Contrat actif inchangé/);
});

test("le backlog distingue résolution backend et couverture frontend pour CCR-036/037", () => {
  assert.match(ccrBacklog, /CCR-036[\s\S]*intégré/);
  assert.match(ccrBacklog, /CCR-037[\s\S]*intégré/);
  assert.match(boundary, /frontend n'envoie jamais de chemin de modèle STT local/i);
  assert.match(boundary, /unrestricted[\s\S]*ne doit donc pas afficher un faux blocage/i);
});

import { createStatusFeature } from "../src/features/status.js";

function statusRuntime({ view, operations, sttSelection, sttModels, batch }) {
  const previousLocation = globalThis.location;
  globalThis.location = { search: `?view=${view}` };
  const opSet = new Set(operations);
  const CONTRACT_PATHS = {
    sttSelection: "/api/v1/stt",
    sttModels: "/api/v1/stt/models",
    sttRouting: "/api/v1/stt/routing",
    sttRoutingStats: "/api/v1/stt/routing/stats",
    hallucinationGuard: "/api/v1/stt/hallucination-guard",
    captureSources: "/api/v1/capture-sources",
    batchStatus: "/api/v1/batch/status",
    batchTranscription: "/api/v1/batch-transcriptions/{batch_id}",
    captureSourcePreferences: "/api/v1/capture-sources/preferences",
  };
  const api = {
    health: async () => ({ ok: true, api_version: "1.29.0", queue: {} }),
    status: async () => ({}),
    sttStatus: async () => ({ stt_mode: "active", backend: "local_whisper" }),
    metrics: async () => ({ jobs: {} }),
    sttSelection: async () => sttSelection,
    sttModels: async () => sttModels,
    batchStatus: async () => batch,
  };
  const feature = createStatusFeature({
    api,
    state: { eventStatus: "online" },
    hasOperation: (method, path) => opSet.has(`${method} ${path}`),
    esc: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;"),
    route() {}, showToast() {}, confirmAction: async () => true, refreshRouteInPlace: async () => {},
    apiItems: (value, ...keys) => {
      if (Array.isArray(value)) return value;
      for (const key of keys) if (Array.isArray(value?.[key])) return value[key];
      return [];
    },
    adminSettled: result => result.status === "fulfilled" ? result.value : ({ error: result.reason }),
    CONTRACT_PATHS,
    fmtDate: value => String(value ?? ""), fmtDuration: value => String(value ?? ""), formatBytes: value => String(value ?? 0), UI: {},
  });
  return feature.renderStatus().finally(() => { globalThis.location = previousLocation; });
}

test("Status → STT se rend réellement avec un catalogue 1.19", async () => {
  const html = await statusRuntime({
    view: "stt",
    operations: ["GET /api/v1/stt", "GET /api/v1/stt/models", "PATCH /api/v1/stt"],
    sttSelection: {
      live: { model_id: "turbo", backend: "local_whisper", provider: null, model: "turbo" },
      batch: { model_id: "small", backend: "local_whisper", provider: null, model: "small" },
      restart_required: true,
    },
    sttModels: {
      active: { live: "turbo", batch: "small" },
      items: [
        { id: "turbo", display_name: "Whisper turbo", backend: "local_whisper", model: "turbo", language: "fr", source: "registry", scopes: ["live"], active: { live: true, batch: false }, configured: true, available: true, ready: true, selectable: true },
        { id: "small", display_name: "Whisper small", backend: "local_whisper", model: "small", language: "fr", source: "registry", scopes: ["batch"], active: { live: false, batch: true }, configured: true, available: true, ready: true, selectable: true },
        { id: "missing", display_name: "Profil absent", backend: "local_whisper", model: "x", language: "fr", source: "registry", scopes: ["live"], active: { live: false, batch: false }, configured: true, available: false, ready: false, selectable: false },
      ],
    },
  });
  assert.match(html, /STT Live/);
  assert.match(html, /STT Batch offline/);
  assert.match(html, /Restart des services requis/);
  assert.match(html, /Profil absent/);
  assert.doesNotMatch(html, /data-model-id="missing"/);
});

test("Status → Batch respecte le mode unrestricted même sous pression live", async () => {
  const html = await statusRuntime({
    view: "batch",
    operations: ["GET /api/v1/batch/status"],
    batch: {
      enabled: true,
      auto_enqueue_closed_sessions: true,
      window_open: true,
      windows: ["19:00-23:00"],
      timezone: "Europe/Paris",
      pause_when_live_session_open: true,
      require_idle_processing_queue: true,
      pressure: { open_sessions: 1, processing_jobs: 2, batch_pending: 1, batch_running: 0, batch_completed: 2, batch_failed: 0 },
      stt: { backend: "local_whisper", model: "small" },
      recent: [], config_source: { stale: false },
      schedule: { guarded_windows: ["19:00-23:00"], unrestricted_windows: ["23:00-07:00"], active_mode: "unrestricted", block_reason: "none", legacy_windows_in_use: false },
    },
  });
  assert.match(html, /Batch autorisé même en activité/);
  assert.match(html, /23:00-07:00/);
  assert.match(html, /autorisé · libre/);
  assert.doesNotMatch(html, /Une session live est ouverte ; le batch cède la priorité/);
});
