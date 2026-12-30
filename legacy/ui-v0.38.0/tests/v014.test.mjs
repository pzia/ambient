import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const manifest = JSON.parse(fs.readFileSync(new URL("../ambient-ui-manifest.template.json", import.meta.url), "utf8"));
const uiMeta = fs.readFileSync(new URL("../src/generated/ui-meta.js", import.meta.url), "utf8");

const has = (method, route) => Boolean(spec.paths?.[route]?.[method.toLowerCase()]);

test("v0.14 active API 1.11.0 et backend minimum cohérent", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.match(uiMeta, /"apiMinimum": "1\.29\.0"/);
});

test("la diarisation locale 1.10 est exposée en lecture seule", () => {
  assert.equal(has("GET", "/api/v1/diarization/backends"), true);
  assert.equal(has("GET", "/api/v1/diarization/status"), true);
  assert.match(api, /diarizationStatus:/);
  assert.match(api, /diarizationBackends:/);
  assert.match(app, /function diarizationBackendCatalogView/);
  assert.match(app, /sherpa-onnx local/);
  assert.match(app, /speaker\.diarization\.backend/);
  assert.doesNotMatch(api, /setDiarization|selectDiarization|diarization\/backends.*method:\s*"POST"/);
});

test("Status distingue STT et diarisation et respecte la priorité des labels natifs", () => {
  assert.match(app, /<h2>Diarisation<\/h2>/);
  assert.match(app, /sttHasNativeDiarization/);
  assert.match(app, /labels speakers natifs/);
  assert.match(app, /best-effort/);
  assert.match(app, /diarization_backend_status/);
});

test("l'observabilité STT montre les champs runtime binaires 1.10", () => {
  assert.match(app, /local_moss/);
  assert.match(app, /item\.binary/);
  assert.match(app, /item\.threads/);
  assert.match(app, /item\.last_duration_ms/);
});

test("API Explorer suit les 73 opérations 1.10", () => {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count++;
  }
  assert.equal(count, 109);
});
