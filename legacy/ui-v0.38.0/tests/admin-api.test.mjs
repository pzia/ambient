import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const spec = JSON.parse(fs.readFileSync(path.join(root, "contracts/current/openapi.json"), "utf8"));
const catalog = JSON.parse(fs.readFileSync(path.join(root, "src/generated/api-catalog.json"), "utf8"));
const app = readUiRuntimeSource();
const api = fs.readFileSync(path.join(root, "src/api.js"), "utf8");
const generator = fs.readFileSync(path.join(root, "scripts/generate-contracts.mjs"), "utf8");
const build = fs.readFileSync(path.join(root, "scripts/build.mjs"), "utf8");

function specKeys() {
  const keys = [];
  for (const [route, item] of Object.entries(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) {
      if (item[method]) keys.push(`${method.toUpperCase()} ${route}`);
    }
  }
  return keys.sort();
}

test("le catalogue admin expose exactement toutes les opérations OpenAPI connues", () => {
  const expected = specKeys();
  const actual = catalog.operations.map(operation => operation.key).sort();
  assert.deepEqual(actual, expected);
  assert.equal(actual.length, 109);
  assert.equal(catalog.api_contract_version, spec.info.version);
});

test("le catalogue est généré et embarqué dans le build offline", () => {
  assert.match(generator, /api-catalog\.json/);
  assert.match(generator, /api-catalog\.js/);
  assert.match(build, /api-catalog\./);
  assert.match(app, /import \{ API_CATALOG \} from "\.\/generated\/api-catalog\.js"/);
});

test("le nouvel onglet API Admin est routé et visible dans la navigation", () => {
  assert.match(app, /path === "\/admin"/);
  assert.match(app, />Administration<\/a>/);
  assert.match(app, /href="\/api-explorer"/);
  assert.match(app, /case "admin": return renderAdmin\(\)/);
  assert.match(app, /function bindAdmin\(\)/);
});

test("l'administration couvre runtime STT métriques et mutations contractuelles", () => {
  assert.match(api, /sttStatus:/);
  assert.match(api, /sttPause:/);
  assert.match(api, /sttResume:/);
  assert.match(api, /metrics:/);
  assert.match(app, /confirmAction\(/);
  assert.match(app, /function renderApiExplorer\(\)/);
  assert.match(app, /function bindApiExplorer\(\)/);
});

test("les cas spéciaux SSE et audio sont exploitables dans l'onglet admin", () => {
  assert.match(app, /new EventSource\("\/api\/v1\/events"\)/);
  assert.match(app, /knownEvents = \["ready", "sessions\.changed", "transcript\.changed", "speakers\.changed"\]/);
  assert.match(app, /contentType\.startsWith\("audio\/"\)/);
  assert.match(app, /<audio controls src=/);
});
