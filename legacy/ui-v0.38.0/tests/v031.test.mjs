import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const json = rel => JSON.parse(read(rel));
const app = read("src/app.js");
const status = read("src/features/status.js");
const transcript = read("src/features/session-transcript.js");
const sessionDocuments = read("src/features/session-documents.js");
const styles = read("src/styles.css");
const build = read("scripts/build.mjs");

test("v0.31 conserve API 1.21 et introduit le chargement progressif sans changement de contrat", () => {
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").api.minimum, "1.29.0");
  assert.equal(json("contracts/current/openapi.json").info.version, "1.29.0");
  assert.match(app, /hydrateSessionDeferredTab/);
  assert.match(status, /const needs = \{/);
});

test("Session ne met plus les profils globaux et ressources latérales sur le chemin critique", () => {
  const renderBlock = app.slice(app.indexOf("async function renderSession"), app.indexOf("function apiItems"));
  assert.doesNotMatch(renderBlock, /loadAssignableSpeakerProfiles\(\)/);
  assert.doesNotMatch(renderBlock, /api\.sessionDocuments\(id\)/);
  assert.doesNotMatch(renderBlock, /api\.attachments\(id\)/);
  assert.match(app, /data-session-deferred="documents"/);
  assert.match(app, /data-session-deferred="audio"/);
  assert.match(transcript, /speaker-profiles-lazy/);
});

test("Status charge les familles API selon le sous-onglet et garde une overview légère", () => {
  assert.match(status, /overview: new Set\(\["health", "runtime", "stt", "metrics", "captureState"\]\)/);
  assert.match(status, /batch: new Set\(\["health", "runtime", "metrics", "captureState", "batch"\]\)/);
  assert.match(status, /statusDeferredLinkPanel\("Traitement STT"/);
  assert.match(status, /Chargement différé/);
});

test("le Visual Kit v1.0.0 fournit marque, favicon et langage visuel des états différés", () => {
  assert.ok(fs.existsSync(path.join(root, "src/brand/ambient-mark.svg")));
  assert.ok(fs.existsSync(path.join(root, "src/brand/favicon.svg")));
  assert.match(styles, /--ambient-brand: #3157d5/);
  assert.match(styles, /border-left: 4px solid var\(--ambient-brand\)/);
  assert.match(styles, /prefers-reduced-motion/);
  assert.match(build, /BRAND_SOURCE_DIR/);
  assert.match(read("src/index.html"), /assets\/brand\/favicon\.svg/);
});


test("les bindings Documents/PJ restent idempotents avec le chargement différé", () => {
  assert.match(sessionDocuments, /function bindOnce\(/);
  assert.match(sessionDocuments, /data-ambient-bound-/);
  assert.match(sessionDocuments, /bindOnce\(document\.querySelector\("#attachment-upload-form"/);
  assert.match(sessionDocuments, /bindOnce\(documentDialog, "session-document-close"/);
});
