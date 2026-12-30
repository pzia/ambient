import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createSessionStructureFeature } from "../src/features/session-structure.js";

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
const structureSource = read("src/features/session-structure.js");
const speakersSource = read("src/features/speakers.js");
const ccrBacklog = read("CCR_BACKLOG.md");
const boundary = read("BACKEND_FRONTEND_BOUNDARY.md");

function operationCount() {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count += 1;
  }
  return count;
}

test("v0.29 active la Contract Release API 1.20 / backend 1.29 / 102 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.ui_version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(contractManifest.api_version, "1.29.0");
  assert.equal(contractManifest.backend_version, "1.38.0");
  assert.equal(operationCount(), 109);
  assert.equal(catalog.operations.length, 109);
});

test("CCR-038 publie split, merge et audit structurel", () => {
  assert.equal(spec.paths["/api/v1/sessions/{session_id}/split"].post.operationId, "splitSession");
  assert.equal(spec.paths["/api/v1/sessions/merge"].post.operationId, "mergeSessions");
  assert.equal(spec.paths["/api/v1/session-structure-operations"].get.operationId, "listSessionStructureOperations");
  assert.equal(spec.paths["/api/v1/session-structure-operations/{operation_id}"].get.operationId, "getSessionStructureOperation");
  assert.ok(spec.components.schemas.SessionSummary.properties.superseded_by_operation_id);
  assert.match(apiSource, /splitSession:/);
  assert.match(apiSource, /mergeSessions:/);
  assert.match(apiSource, /sessionStructureOperations:/);
});

test("l'UI structurelle impose dry-run et ne manipule jamais média/segments côté navigateur", () => {
  assert.match(structureSource, /before_segment_id/);
  assert.match(structureSource, /dry_run: true/);
  assert.match(structureSource, /dry_run: false/);
  assert.match(structureSource, /session_ids:/);
  assert.match(structureSource, /order:/);
  assert.match(structureSource, /Le backend prévisualise puis réalise la découpe/);
  assert.doesNotMatch(structureSource, /\bfetch\s*\(/);
  assert.doesNotMatch(structureSource, /AudioContext|MediaRecorder|getUserMedia/);
  assert.match(appSource, /superseded_by_operation_id/);
  assert.match(appSource, /Couper la session en deux/);
  assert.match(appSource, /Regrouper avec une autre session/);
});

test("les dialogs structurels sont capability-gated et uniquement disponibles pour une session fermée", () => {
  const paths = new Set([
    "POST /api/v1/sessions/{session_id}/split",
    "POST /api/v1/sessions/merge",
  ]);
  const feature = createSessionStructureFeature({
    api: {},
    hasOperation: (method, route) => paths.has(`${method} ${route}`),
    CONTRACT_PATHS: { sessionSplit: "/api/v1/sessions/{session_id}/split", sessionsMerge: "/api/v1/sessions/merge" },
    esc: value => String(value ?? ""),
    fmtDate: value => String(value ?? ""),
    fmtDuration: value => String(value ?? ""),
    apiItems: value => value?.items || [],
    beginUiInteraction() {}, endUiInteraction() {}, showToast() {}, confirmAction: async () => true, navigate() {},
  });
  const closed = feature.sessionStructureDialogs({ id: 42, status: "closed" });
  assert.match(closed, /session-split-dialog/);
  assert.match(closed, /session-merge-dialog/);
  assert.match(closed, /Prévisualiser/);
  const superseded = feature.sessionStructureDialogs({ id: 42, status: "closed", superseded_by_operation_id: "op-1" });
  assert.match(superseded, /déjà été remplacée/);
  assert.match(superseded, /disabled/);
});

test("CCR-039 est publié et l'UI sépare reset acoustic et full", () => {
  assert.equal(spec.paths["/api/v1/speaker-recognition/reset"].post.operationId, "resetSpeakerRecognition");
  assert.ok(spec.components.schemas.SpeakerRecognitionStatus.properties.learning_generation);
  assert.ok(spec.components.schemas.SpeakerRecognitionStatus.properties.historical_samples_excluded);
  assert.match(apiSource, /resetSpeakerRecognition: \(scope = "acoustic", dryRun = true\)/);
  assert.match(speakersSource, /Conserver les noms, oublier les empreintes/);
  assert.match(speakersSource, /data-scope="acoustic"/);
  assert.match(speakersSource, /data-scope="full"/);
  assert.match(speakersSource, /resetSpeakerRecognition\(scope, true\)/);
  assert.match(speakersSource, /resetSpeakerRecognition\(scope, false\)/);
  assert.match(speakersSource, /reindex standard ne réinjecte pas/);
});

test("le backlog distingue désormais résolution backend et intégration frontend de CCR-038/039", () => {
  assert.match(ccrBacklog, /CCR-038[\s\S]*resolved[\s\S]*intégré/);
  assert.match(ccrBacklog, /CCR-039[\s\S]*resolved[\s\S]*intégré/);
  assert.match(boundary, /frontend ne déplace jamais des segments entre sessions/i);
  assert.match(boundary, /scope=acoustic[\s\S]*conserve les identités humaines/i);
});

test("le handoff 1.20 reste séparé du contrat actif", () => {
  assert.equal(json("handoff/releases/1.20.0/manifest.json").api_version, "1.20.0");
  assert.equal(json("handoff/releases/1.20.0/contracts/openapi.json").info.version, "1.20.0");
  assert.match(read("handoff/releases/1.20.0/docs/FRONTEND_HANDOFF-v1.20.0.md"), /Frontend handoff — API 1\.20\.0/);
  assert.match(read("handoff/releases/1.20.0/docs/SESSION_STRUCTURAL_EDITING-v1.20.0.md"), /dry-run/i);
  assert.match(read("handoff/releases/1.20.0/docs/SPEAKER_LEARNING_RESET-v1.20.0.md"), /learning_generation/);
});
