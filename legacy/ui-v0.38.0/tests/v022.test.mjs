import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const manifest = JSON.parse(fs.readFileSync(new URL("../ambient-ui-manifest.template.json", import.meta.url), "utf8"));
const spec = fs.readFileSync(new URL("../contracts/current/openapi.yaml", import.meta.url), "utf8");

function statusBlock() {
  return fs.readFileSync(new URL("../src/features/status.js", import.meta.url), "utf8");
}

test("v0.22 exige API 1.15 et embarque CCR-028", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.ui_version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.match(spec, /version: 1\.29\.0/);
  assert.match(spec, /\/api\/v1\/stt\/hallucination-guard:/);
});

test("le client API expose le diagnostic read-only hallucination guard", () => {
  assert.match(api, /sttHallucinationGuard: \(params = \{\}\)/);
  assert.match(api, /\/api\/v1\/stt\/hallucination-guard/);
  assert.match(app, /hallucinationGuard: "\/api\/v1\/stt\/hallucination-guard"/);
  assert.match(statusBlock(), /api\.sttHallucinationGuard\(\{ limit: 20 \}\)/);
});

test("Status présente CCR-028 sans JSON et sans faux transcript", () => {
  const block = statusBlock();
  assert.match(app, /Garde anti-hallucination Whisper/);
  assert.match(app, /segments filtrés/);
  assert.match(app, /Hallucination Whisper connue/);
  assert.match(app, /Sortie non lexicale/);
  assert.match(app, /Ils ne sont ni des lignes de transcript ni des erreurs de job/);
  assert.doesNotMatch(block, /json-view/);
  assert.doesNotMatch(block, /adminJson\(/);
  assert.doesNotMatch(block, /JSON\.stringify/);
});

test("les onglets de colonne droite sont dans un frame de panneau et restent sticky", () => {
  const aside = app.slice(app.indexOf('<aside class="session-aside"'), app.indexOf('</aside>', app.indexOf('<aside class="session-aside"')) + 8);
  assert.match(aside, /session-aside-frame/);
  assert.ok(aside.indexOf("session-aside-frame") < aside.indexOf("session-aside-tabs"));
  assert.ok(aside.indexOf("session-aside-tabs") < aside.indexOf("session-aside-content"));
  assert.match(styles, /\.session-aside-frame \{[^}]*border:/s);
  assert.match(styles, /\.session-aside-tabs \{[^}]*top: 0;[^}]*z-index: 10;/s);
  assert.match(styles, /\.session-aside-content \{[^}]*padding:/s);
});

test("la synthèse Status rend le filtrage visible au premier niveau", () => {
  const block = statusBlock();
  assert.match(block, /<strong>Filtrage<\/strong>/);
  assert.match(block, /hallucinationGuard\?\.suppressed_segments/);
  assert.match(styles, /grid-template-columns: repeat\(8, minmax\(0,1fr\)\)/);
});
