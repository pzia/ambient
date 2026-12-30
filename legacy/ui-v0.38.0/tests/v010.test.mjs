import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));
const uiComponents = fs.readFileSync(new URL("../src/ui-components.js", import.meta.url), "utf8");

const has = (method, path) => Boolean(spec.paths?.[path]?.[method.toLowerCase()]);

test("CCR-011 API 1.7 expose status benchmark et reindex speaker", () => {
  assert.equal(has("GET", "/api/v1/speaker-recognition/status"), true);
  assert.equal(has("POST", "/api/v1/speaker-recognition/benchmark"), true);
  assert.equal(has("POST", "/api/v1/speaker-recognition/reindex"), true);
  assert.match(api, /speakerRecognitionStatus:/);
  assert.match(api, /benchmarkSpeakerRecognition:/);
  assert.match(api, /reindexSpeakerSamples:/);
});

test("l'UI de reconnaissance respecte dry-run et absence de téléchargement implicite", () => {
  assert.match(app, /Reconnaissance speaker/);
  assert.match(app, /Aucun téléchargement de modèle n’est déclenché par cette UI/);
  assert.match(app, /dry_run: true/);
  assert.match(app, /dry_run: false/);
  assert.match(app, /speakerReindexDryRunSignature/);
});

test("les doublons 1.7 affichent les preuves multi-modèles et restent à fusion humaine", () => {
  assert.match(app, /candidate\.profile_a_id/);
  assert.match(app, /candidate\.profile_b_id/);
  assert.match(app, /model_scores/);
  assert.match(app, /Preuves multi-modèles/);
  assert.match(app, /confirmAction\(/);
});

test("les actions de session sont iconisées avec tooltip et accessibilité", () => {
  assert.match(app, /sessionActionButton/);
  assert.match(app, /iconAction\(\{/);
  assert.match(uiComponents, /class="icon-action/);
  assert.match(uiComponents, /data-tooltip=/);
  assert.match(uiComponents, /aria-label=/);
  assert.match(styles, /\.session-action-button\[data-tooltip\]::before/);
  assert.match(styles, /\.session-action-button\.is-pending::after/);
});

test("une vue Status synthétique est disponible avec quotas contractés", () => {
  assert.match(app, /path === "\/status"/);
  assert.match(app, /function renderStatus\(\)/);
  assert.match(app, />Quotas provider<\/h2>/);
  assert.match(app, /q\.remaining/);
  assert.match(styles, /\.status-grid/);
});
