import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { api } from "../src/api.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const json = rel => JSON.parse(read(rel));
const app = read("src/app.js");
const apiSource = read("src/api.js");
const transcriptFeature = read("src/features/session-transcript.js");
const processingFeature = read("src/features/session-processing.js");
const spec = json("contracts/current/openapi.json");

function operationCount(openapi) {
  const methods = new Set(["get", "post", "put", "patch", "delete"]);
  return Object.values(openapi.paths || {}).reduce((count, item) => count + Object.keys(item).filter(key => methods.has(key)).length, 0);
}

test("v0.32 active API 1.23 / backend 1.32 sans ajouter de route", () => {
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(json("contracts/current/manifest.json").backend_version, "1.38.0");
  assert.equal(operationCount(spec), 109);
});

test("API 1.22 pagine le transcript par curseur opaque et l'UI charge 200 passages au premier écran", () => {
  const op = spec.paths["/api/v1/sessions/{session_id}/transcript"].get;
  const names = op.parameters.map(item => item.name).filter(Boolean);
  assert.ok(names.includes("limit"));
  assert.ok(names.includes("cursor"));
  assert.match(app, /api\.transcript\(id, view, \{ limit: 200 \}\)/);
  assert.match(app, /id="load-more-transcript"/);
  assert.match(transcriptFeature, /page\.next_cursor/);
  assert.match(transcriptFeature, /cursor \}/);
});

test("le wrapper transcript transmet limit/cursor sans décoder le curseur", async () => {
  const originalFetch = globalThis.fetch;
  let observed;
  globalThis.fetch = async (url, init) => {
    observed = { url: String(url), init };
    return new Response(JSON.stringify({ items: [], page: { limit: 200, next_cursor: null, has_more: false } }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  try {
    await api.transcript(42, "utterances", { limit: 200, cursor: "opaque+cursor==" });
  } finally {
    globalThis.fetch = originalFetch;
  }
  assert.match(observed.url, /^\/api\/v1\/sessions\/42\/transcript\?/);
  assert.match(observed.url, /view=utterances/);
  assert.match(observed.url, /limit=200/);
  assert.match(observed.url, /cursor=opaque%2Bcursor%3D%3D/);
  assert.equal(observed.init.cache, undefined);
});

test("API 1.23 laisse Cache-Control/ETag piloter fetch et n'impose plus no-store côté client", () => {
  assert.doesNotMatch(apiSource, /cache\s*:\s*["']no-store["']/);
  assert.equal(spec.paths["/api/v1/storage"].get["x-ambient-cache-control"], "private, max-age=30, stale-while-revalidate=60");
  assert.equal(spec.paths["/api/v1/sessions/{session_id}/transcript"].get["x-ambient-cache-control"], "private, no-cache");
  assert.ok(spec.paths["/api/v1/sessions/{session_id}/transcript"].get.responses["304"]);
});

test("les listes batch Session omettent le Markdown lourd et les lignes ajoutées gardent leurs actions audio", () => {
  assert.match(app, /sessionBatchTranscriptions\(sessionId, \{ limit: 20, offset: 0, include_content: false \}\)/);
  assert.match(processingFeature, /function bindTranscriptAudioJumps\(/);
  assert.match(processingFeature, /audioJumpBound/);
  assert.match(app, /onRowsAppended: root => bindTranscriptAudioJumps\(id, root\)/);
});
