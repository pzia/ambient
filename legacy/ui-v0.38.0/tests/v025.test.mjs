import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const manifest = JSON.parse(fs.readFileSync(new URL("../ambient-ui-manifest.template.json", import.meta.url), "utf8"));
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));
const catalog = JSON.parse(fs.readFileSync(new URL("../src/generated/api-catalog.json", import.meta.url), "utf8"));
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const app = fs.readFileSync(new URL("../src/app.js", import.meta.url), "utf8");
const batch = fs.readFileSync(new URL("../src/features/session-batch.js", import.meta.url), "utf8");
const documents = fs.readFileSync(new URL("../src/features/session-documents.js", import.meta.url), "utf8");
const processing = fs.readFileSync(new URL("../src/features/session-processing.js", import.meta.url), "utf8");
const status = fs.readFileSync(new URL("../src/features/status.js", import.meta.url), "utf8");

test("la baseline courante conserve les capacités batch introduites en v0.25", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(catalog.operations.length, 109);
  const contractManifest = JSON.parse(fs.readFileSync(new URL("../contracts/current/manifest.json", import.meta.url), "utf8"));
  assert.equal(contractManifest.backend_version, "1.38.0");
  assert.equal(contractManifest.source_of_truth, "openapi.yaml");
});

test("CCR-030 expose les six opérations batch et téléchargement", () => {
  const required = [
    ["get", "/api/v1/batch/status"],
    ["post", "/api/v1/batch/enqueue"],
    ["get", "/api/v1/sessions/{session_id}/batch-transcriptions"],
    ["post", "/api/v1/sessions/{session_id}/batch-transcriptions"],
    ["get", "/api/v1/batch-transcriptions/{batch_id}"],
    ["get", "/api/v1/session-documents/{document_id}/download"],
  ];
  for (const [method, path] of required) assert.ok(spec.paths[path]?.[method], `${method.toUpperCase()} ${path}`);
  assert.ok(spec.paths["/api/v1/session-documents/{document_id}/download"].get.responses["200"].content["text/markdown"]);
});

test("le client API encapsule le batch sans fetch direct dans les features", () => {
  assert.match(api, /batchStatus: \(\) => ambientFetch\("\/api\/v1\/batch\/status"\)/);
  assert.match(api, /enqueueSessionBatchTranscription:/);
  assert.match(api, /batchTranscription:/);
  assert.doesNotMatch(batch + documents + processing, /\bfetch\s*\(/);
});

test("la session présente le batch comme version parallèle et non comme remplacement", () => {
  assert.match(batch, /version parallèle|ne modifie jamais le transcript live/i);
  assert.match(batch, /L’exécution peut attendre la fenêtre configurée/i);
  assert.match(documents, /batch_transcript/);
  const contractTypes = fs.readFileSync(new URL("../contracts/current/typescript/ambient-api.ts", import.meta.url), "utf8");
  assert.match(contractTypes, /SessionDocumentMode = .*"batch_transcript"/);
  assert.match(documents, /produit uniquement par le worker batch/i);
  assert.doesNotMatch(documents, /option value="batch_transcript"/);
  assert.match(app, /api\.sessionBatchTranscriptions\(sessionId(?:,|\))/);
  assert.match(app, /bindSessionBatch\(sessionId, batchJobs\)/);
});

test("Status projette le batch de manière structurée", () => {
  assert.match(status, /function batchStatusPanel\(/);
  assert.match(status, /Mode actif/);
  assert.match(status, /priorité live/i);
  assert.match(status, /STT batch/);
  assert.doesNotMatch(status, /JSON\.stringify\(/);
});

test("le découpage Session réduit app.js et garde des factories explicites", () => {
  assert.ok(app.split("\n").length < 2600);
  assert.match(documents, /export function createSessionDocumentsFeature/);
  assert.match(processing, /export function createSessionProcessingFeature/);
  assert.match(batch, /export function createSessionBatchFeature/);
});

test("la documentation source CCR-030 et le checksum officiel sont archivés", () => {
  const ccr = fs.readFileSync(new URL("../contracts/ccr/CCR-030-offline-batch-transcription.md", import.meta.url), "utf8");
  const ref = fs.readFileSync(new URL("../contracts/reference/BATCH_TRANSCRIPTION-v1.26.0.md", import.meta.url), "utf8");
  const checksum = fs.readFileSync(new URL("../contracts/reference/ambient-transcriber-api-contract-v1.17.0.zip.sha256", import.meta.url), "utf8");
  assert.match(ccr, /API target: \*\*v1\.17\.0\*\*/);
  assert.match(ref, /ne modifie jamais la transcription live/i);
  assert.match(checksum, /^0a31bbb9b72078750fdaa05465c9f268dbb5f64f94102fec5827b3e342d18dba\s+/);
});
