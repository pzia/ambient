import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const manifest = JSON.parse(fs.readFileSync(new URL("../ambient-ui-manifest.template.json", import.meta.url), "utf8"));

function statusBlock() {
  return fs.readFileSync(new URL("../src/features/status.js", import.meta.url), "utf8");
}

test("v0.21 conserve API 1.14 et refond Status", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.match(app, /Vue d’ensemble/);
  assert.match(app, /Traitement/);
  assert.match(app, /Capture & audio/);
  assert.match(app, /Système/);
  assert.match(styles, /status-summary-strip/);
});

test("Status n'affiche jamais de JSON brut", () => {
  const block = statusBlock();
  assert.doesNotMatch(block, /json-view/);
  assert.doesNotMatch(block, /adminJson\(/);
  assert.doesNotMatch(block, /JSON\.stringify/);
  assert.match(block, /Aucun JSON brut n’est affiché ici/);
});

test("la queue STT est un signal de premier niveau", () => {
  const block = statusBlock();
  assert.match(block, /File de traitement STT/);
  assert.match(block, /pendingAudioSeconds/);
  assert.match(block, /runningAudioSeconds/);
  assert.match(block, /oldest_pending_age_seconds/);
  assert.match(block, /status-queue-metrics/);
  assert.match(block, /L’API ne publie pas encore une liste globale ligne par ligne/);
});

test("la synthèse permanente couvre capture STT queue route diarisation provider stockage", () => {
  const block = statusBlock();
  for (const label of ["Capture", "STT", "Queue", "Route", "Diarisation", "Provider", "Stockage"]) {
    assert.match(block, new RegExp(`<strong>${label}</strong>`));
  }
});

test("les sources de capture sont pilotables depuis Status", () => {
  const block = statusBlock();
  assert.match(block, /captureSourcesPanel\(captureSourcesData\)/);
  assert.match(block, /capture-source-preference/);
  assert.match(block, /api\.updateCaptureSourcePreferences/);
});

test("les détails techniques de Status restent structurés", () => {
  const block = statusBlock();
  assert.match(block, /statusKv/);
  assert.match(block, /statusObjectKv/);
  assert.match(block, /Backend & runtime/);
  assert.match(block, /Stockage hot \/ cold/);
  assert.match(block, /Reconnaissance speaker/);
});
