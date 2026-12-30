import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const manifest = JSON.parse(fs.readFileSync(new URL("../ambient-ui-manifest.template.json", import.meta.url), "utf8"));
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));

function statusBlock() {
  return fs.readFileSync(new URL("../src/features/status.js", import.meta.url), "utf8");
}

function operationCount() {
  return Object.values(spec.paths).reduce((sum, item) => sum + ["get","post","put","patch","delete","head","options","trace"].filter(method => item[method]).length, 0);
}

test("v0.23 cible API 1.16 et le contrat CCR-029 complet", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.ui_version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(operationCount(), 109);
  assert.ok(spec.paths["/api/v1/stt/routing/stats"]?.get);
});

test("le client expose les statistiques persistantes de routage", () => {
  assert.match(api, /sttRoutingStats: \(params = \{\}\)/);
  assert.match(api, /\/api\/v1\/stt\/routing\/stats/);
  assert.match(app, /sttRoutingStats: "\/api\/v1\/stt\/routing\/stats"/);
});

test("Status utilise overflow_audio comme jauge principale et respecte la couverture texte", () => {
  const block = statusBlock();
  assert.match(block, /api\.sttRoutingStats\(\{ limit: 12 \}\)/);
  assert.match(app, /Part réellement traitée localement ou déportée vers le provider/);
  assert.match(app, /pct\.overflow_audio/);
  assert.match(app, /Couverture texte partielle/);
  assert.match(app, /coverage_percent/);
  assert.match(app, /Il n’est pas présenté comme exhaustif/);
  assert.doesNotMatch(block, /json-view/);
  assert.doesNotMatch(block, /adminJson\(/);
  assert.doesNotMatch(block, /JSON\.stringify/);
});

test("le diagnostic de session demande ses propres stats et les affiche dans Audio", () => {
  assert.match(app, /api\.sttRoutingStats\(\{ session_id: sessionId, limit: 6 \}\)/);
  assert.match(app, /Routage STT de cette session/);
  assert.match(app, /Répartition persistante des chunks réellement transcrits/);
  assert.match(app, /sessionAudioPanel\(ctx\.audioData, sessionId, apiItems\(jobsData, "jobs"\), apiItems\(comparisonsData, "jobs"\), routingStats\)/);
});

test("le rendu des stats expose local, overflow, raisons, transitions et décisions récentes", () => {
  assert.match(app, /audio local/);
  assert.match(app, /Causes de délestage/);
  assert.match(app, /Vers API overflow/);
  assert.match(app, /Décisions récentes/);
  assert.match(styles, /\.routing-share-bar/);
  assert.match(styles, /\.routing-stats-recent/);
});
