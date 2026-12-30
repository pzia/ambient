import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createSessionBatchFeature } from "../src/features/session-batch.js";
import { createSessionDocumentsFeature } from "../src/features/session-documents.js";
import { createSessionStructureFeature } from "../src/features/session-structure.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = relative => fs.readFileSync(path.join(root, relative), "utf8");
const app = read("src/app.js");

const factories = [
  ["createSessionDocumentsFeature", "src/features/session-documents.js"],
  ["createSessionBatchFeature", "src/features/session-batch.js"],
  ["createSessionTranscriptFeature", "src/features/session-transcript.js"],
  ["createSpeakersFeature", "src/features/speakers.js"],
  ["createSessionStructureFeature", "src/features/session-structure.js"],
  ["createSearchFeature", "src/features/search.js"],
  ["createStatusFeature", "src/features/status.js"],
  ["createSessionProcessingFeature", "src/features/session-processing.js"],
  ["createAdminFeature", "src/features/admin.js"],
];

function objectKeys(source) {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\/\/.*$/gm, "")
    .split(",")
    .map(part => part.trim())
    .filter(Boolean)
    .map(part => part.split(":")[0].trim())
    .filter(name => /^[A-Za-z_$][\w$]*$/.test(name));
}

function factoryDependencies(name, source) {
  const match = source.match(new RegExp(`export\\s+function\\s+${name}\\s*\\(\\{([\\s\\S]*?)\\}\\)\\s*\\{`));
  assert.ok(match, `signature introuvable pour ${name}`);
  return objectKeys(match[1]);
}

function appFactoryArguments(name) {
  const match = app.match(new RegExp(`${name}\\s*\\(\\{([\\s\\S]*?)\\n\\}\\);`));
  assert.ok(match, `appel app.js introuvable pour ${name}`);
  return new Set(objectKeys(match[1]));
}

test("app.js injecte toutes les dépendances déclarées par chaque feature factory", () => {
  for (const [name, relative] of factories) {
    const expected = factoryDependencies(name, read(relative));
    const actual = appFactoryArguments(name);
    for (const dependency of expected) assert.ok(actual.has(dependency), `${name}: dépendance non câblée ${dependency}`);
  }
});

test("les helpers de wiring historiquement sensibles sont destructurés par app.js", () => {
  assert.match(app, /bindTranscriptAudioJumps,\s*\n\}\s*=\s*createSessionProcessingFeature/);
  assert.match(app, /setSessionActionPending,\s*\n\s*loadAssignableSpeakerProfiles,\s*\n\}\);/);
  assert.match(app, /sessionStructureOperationsPanel, bindSessionStructureOperationsPagination,/);
  assert.match(app, /bindSessionStructureOperationsPagination\(\);/);
});

const esc = value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");
const apiItems = (data, ...keys) => {
  if (Array.isArray(data)) return data;
  for (const key of keys) if (Array.isArray(data?.[key])) return data[key];
  if (Array.isArray(data?.items)) return data.items;
  return [];
};

test("les présentateurs v0.34 rendent progression et pagination sans DOM global", () => {
  const batch = createSessionBatchFeature({
    api: {}, state: {}, esc, fmtDate: String,
    hasOperation: () => true,
    CONTRACT_PATHS: { batchCancel: "/cancel", batchTranscription: "/batch", batchComparison: "/comparison" },
    beginUiInteraction() {}, endUiInteraction() {}, showToast() {}, confirmAction: async () => true, refreshRouteInPlace: async () => {},
  });
  const progress = batch.batchProgressMarkup({ progress: .42, audio_processed_seconds: 42, audio_total_seconds: 100, audio_remaining_seconds: 58, eta_seconds: 31, current_chunk: 2, chunk_count: 5, effective_rtf: .73 });
  assert.match(progress, /<progress class="batch-progress"/);
  assert.match(progress, /42 %/);
  assert.match(progress, /ETA 31 s/);
  assert.match(progress, /2 \/ 5 chunks/);
  assert.equal(batch.batchProgressMarkup({ progress: null, eta_seconds: 10 }), "");

  const documents = createSessionDocumentsFeature({
    api: {}, state: {}, esc, showToast() {}, fmtDate: String, formatBytes: String,
    documentActions: () => "", iconAction: () => "", icon: () => "",
    beginUiInteraction() {}, endUiInteraction() {}, confirmAction: async () => true,
  });
  assert.match(documents.attachmentsPanel([{ id: 1, filename: "a.txt" }], { limit: 1, offset: 0, total: 2 }), /load-more-attachments/);
  assert.match(documents.documentsPanel([{ id: 1, mode: "summary" }], [], { limit: 1, offset: 0, total: 2 }), /load-more-documents/);

  const structure = createSessionStructureFeature({
    api: {}, hasOperation: () => true, CONTRACT_PATHS: {}, esc, fmtDate: String, fmtDuration: String, apiItems,
    beginUiInteraction() {}, endUiInteraction() {}, showToast() {}, confirmAction: async () => true, navigate() {},
  });
  assert.match(structure.sessionStructureOperationsPanel({ operations: [{ id: "op-1", operation_type: "split", created_at: "2026-01-01", source_session_ids: [1], result_session_ids: [2] }], page: { limit: 1, offset: 0, total: 2 } }), /load-more-structure-history/);
});
