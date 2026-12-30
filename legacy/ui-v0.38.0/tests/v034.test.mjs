import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = relative => fs.readFileSync(path.join(root, relative), "utf8");
const json = relative => JSON.parse(read(relative));
const spec = json("contracts/current/openapi.json");
const statusSource = read("src/features/status.js");
const batchSource = read("src/features/session-batch.js");
const documentsSource = read("src/features/session-documents.js");
const speakersSource = read("src/features/speakers.js");
const structureSource = read("src/features/session-structure.js");
const styles = read("src/styles.css");

const operationCount = Object.values(spec.paths).reduce((sum, item) => sum + Object.keys(item).filter(method => ["get", "post", "put", "patch", "delete", "options", "head", "trace"].includes(method)).length, 0);

test("les acquis v0.34 / CCR-055 restent présents dans la baseline courante", () => {
  const [major, minor] = String(spec.info.version).split(".").map(Number);
  assert.equal(major, 1);
  assert.ok(minor >= 25);
  assert.ok(Number(String(json("ambient-ui-manifest.template.json").api.minimum).split(".")[1]) >= 25);
  assert.equal(json("handoff/current/manifest.json").sqlite_schema_version, 25);
  assert.equal(operationCount, 109);
});

test("CCR-055 expose la progression fine backend et l'UI respecte null/états terminaux", () => {
  const props = spec.components.schemas.BatchTranscription.properties;
  for (const key of ["progress", "audio_total_seconds", "audio_processed_seconds", "audio_remaining_seconds", "eta_seconds", "current_chunk", "chunk_count", "effective_rtf", "processing_elapsed_seconds"]) assert.ok(props[key], key);
  assert.match(batchSource, /raw == null\) return ""/);
  assert.match(batchSource, /job\?\.eta_seconds/);
  assert.match(batchSource, /batchProgressToken/);
  assert.match(statusSource, /progression backend fondée sur les chunks terminés/i);
  assert.doesNotMatch(statusSource, /progress\s*=\s*jobState\s*===\s*["']completed["']\s*\?\s*1/);
});

test("Status → Batch filtre les statuts localement avec pending + running par défaut", () => {
  assert.match(read("src/state.js"), /batchStatusFilters:\s*new Set\(\["pending", "running"\]\)/);
  for (const status of ["pending", "running", "cancelling", "completed", "cancelled", "failed"]) assert.match(statusSource, new RegExp(`\\["${status}"`));
  assert.match(statusSource, /data-batch-status-filter/);
  assert.match(statusSource, /batch-filter-active/);
  assert.match(statusSource, /DEFAULT_BATCH_STATUS_VALUES/);
  assert.match(statusSource, /batchStatusFiltersFromSearch/);
});

test("la pagination secondaire couvre Documents, PJ, historique batch, structure et opérations speaker", () => {
  assert.match(documentsSource, /load-more-attachments/);
  assert.match(documentsSource, /load-more-documents/);
  assert.match(batchSource, /load-more-session-batch/);
  assert.match(structureSource, /load-more-structure-history/);
  assert.match(speakersSource, /load-more-speaker-operations/);
  assert.match(speakersSource, /speakerOperations\(\{ limit, offset \}\)/);
});

test("l'alignement Visual Kit rend les nouveaux contrôles sharp et les états lisibles sans couleur seule", () => {
  assert.match(styles, /\.batch-progress-block[\s\S]*border-left:\s*4px solid var\(--ambient-brand\)/);
  assert.match(styles, /\.batch-status-filterbar/);
  assert.match(styles, /\.secondary-pagination/);
  assert.match(styles, /\.filter-pill[^\n]*border-radius:\s*var\(--ambient-radius-xs/);
  assert.match(statusSource, /En attente/);
  assert.match(statusSource, /En cours/);
  assert.match(statusSource, /Arrêt en cours/);
});
