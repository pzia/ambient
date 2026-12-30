import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const json = rel => JSON.parse(read(rel));
const spec = json("contracts/current/openapi.json");
const app = read("src/app.js");
const batch = read("src/features/session-batch.js");
const status = read("src/features/status.js");

function operationCount(openapi) {
  const methods = new Set(["get", "post", "put", "patch", "delete"]);
  return Object.values(openapi.paths || {}).reduce((count, item) => count + Object.keys(item).filter(key => methods.has(key)).length, 0);
}

test("v0.33 active API 1.24 / backend 1.33 / SQLite v22 sans nouvelle route", () => {
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(json("contracts/current/manifest.json").backend_version, "1.38.0");
  assert.equal(operationCount(spec), 109);
});

test("CCR-054 publie l'identité logique et les métadonnées de reprise sur BatchTranscription", () => {
  const props = spec.components.schemas.BatchTranscription.properties;
  for (const name of ["logical_key", "recovered_after_restart", "recovery_count", "recovered_at"]) assert.ok(props[name], name);
  assert.match(batch, /Reprise après redémarrage/);
  assert.match(batch, /recovery_count/);
  assert.match(batch, /logical_key/);
  assert.match(status, /Reprise après redémarrage/);
});

test("la liste Sessions distingue job batch actif et document batch publié", () => {
  assert.match(app, /\["pending", "running", "cancelling"\]/);
  assert.match(app, /session-resource-link--batch-active/);
  assert.match(app, /stateName === "running" \? "En cours"/);
  assert.match(app, /stateName === "cancelling" \? "Arrêt en cours"/);
  assert.match(app, /session-resource-link--batch"/);
});

test("l'indicateur batch de la liste reste lazy et évite le Markdown lourd", () => {
  assert.match(app, /IntersectionObserver/);
  assert.match(app, /sessionBatchTranscriptions\(sessionId, \{ limit: 20, offset: 0, include_content: false \}\)/);
  assert.match(app, /recovered_after_restart/);
  assert.match(app, /<small>Reprise<\/small>/);
});
