import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const catalog = fs.readFileSync(new URL("../src/generated/api-catalog.js", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const manifest = JSON.parse(fs.readFileSync(new URL("../ambient-ui-manifest.template.json", import.meta.url), "utf8"));
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));

function operationCount() {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count++;
  }
  return count;
}

test("v0.20 exige API 1.14 et embarque les 83 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(operationCount(), 109);
  assert.match(catalog, /"api_contract_version": "1\.29\.0"/);
});

test("CCR-025 expose inventaire et mutation atomique des sources de capture", () => {
  assert.equal(spec.paths["/api/v1/capture-sources"].get.operationId, "listCaptureSources");
  assert.equal(spec.paths["/api/v1/capture-sources/preferences"].patch.operationId, "updateCaptureSourcePreferences");
  assert.match(api, /captureSources:/);
  assert.match(api, /updateCaptureSourcePreferences:/);
  assert.match(app, /captureSourcesPanel/);
  assert.match(app, /capture-source-preference/);
  assert.match(app, /await api\.updateCaptureSourcePreferences\(\[\{ key, enabled \}\]\)/);
  assert.match(styles, /capture-source-row/);
});

test("le retraitement peut filtrer les archives par source_key", () => {
  const request = spec.components.schemas.AudioReprocessRequest.properties;
  assert.ok(request.source_keys);
  assert.ok(spec.components.schemas.AudioArchive.properties.source_key);
  assert.match(app, /name="source_key"/);
  assert.match(app, /source_keys: sourceKeys\.length \? selectedSourceKeys : null/);
  assert.match(app, /Sélectionne au moins une source audio/);
});

test("CCR-026 rend le routage hybride observable sans suggérer la migration d'un job running", () => {
  assert.equal(spec.paths["/api/v1/stt/routing"].get.operationId, "getSttRoutingStatus");
  assert.match(api, /sttRouting:/);
  assert.match(app, /Routage STT hybride/);
  assert.match(app, /uniquement aux nouveaux jobs/);
  assert.match(app, /Un job déjà lancé ne change jamais de moteur/);
});

test("CCR-024 distingue hot, archive et staging sans faux signal de perte", () => {
  const storage = spec.components.schemas.StorageStatus.properties;
  assert.ok(storage.hot_root);
  assert.ok(storage.archive_root);
  assert.ok(storage.retained_audio_staging_path);
  assert.ok(storage.archive_on_close);
  assert.match(app, /Stockage hot \/ cold/);
  assert.match(app, /copie chaude reste la source de vérité/);
  assert.match(styles, /storage-tier-list/);
});

test("CCR-027 ajoute warmup, répétitions et médiane au benchmark STT", () => {
  const request = spec.components.schemas.SttComparisonRequest.properties;
  assert.equal(request.repetitions.minimum, 1);
  assert.equal(request.repetitions.maximum, 5);
  assert.equal(request.warmup.type, "boolean");
  assert.match(app, /name="repetitions"/);
  assert.match(app, /name="warmup"/);
  assert.match(app, /latency_median_ms/);
  assert.match(app, /ranking\?\.speed/);
  assert.match(app, /result\.reference_provided.*quality_then_speed/);
});

test("les CCR 024 à 027 sont archivées comme résolues", () => {
  for (const [name, marker] of [
    ["CCR-024-hot-cold-storage-tiers.md", /Status: resolved/],
    ["CCR-025-capture-source-selection.md", /Status: resolved/],
    ["CCR-026-hybrid-stt-overflow-routing.md", /Status: resolved/],
    ["CCR-027-whisper-profiles-benchmark.md", /Status: resolved/],
  ]) {
    const text = fs.readFileSync(new URL(`../contracts/ccr/${name}`, import.meta.url), "utf8");
    assert.match(text, marker);
    assert.match(text, /API 1\.14\.0/);
  }
});
