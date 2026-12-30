import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const app = readUiRuntimeSource();
const api = fs.readFileSync(path.join(root, "src/api.js"), "utf8");
const build = fs.readFileSync(path.join(root, "scripts/build.mjs"), "utf8");
const generator = fs.readFileSync(path.join(root, "scripts/generate-ui-meta.mjs"), "utf8");
const uiMeta = fs.readFileSync(path.join(root, "src/generated/ui-meta.js"), "utf8");
const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const manifest = JSON.parse(fs.readFileSync(path.join(root, "ambient-ui-manifest.template.json"), "utf8"));
const spec = JSON.parse(fs.readFileSync(path.join(root, "contracts/current/openapi.json"), "utf8"));

test("le contrat courant est API 1.13 / 80 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(spec.info.version, "1.29.0");
  let count = 0;
  for (const item of Object.values(spec.paths || {})) for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count++;
  assert.equal(count, 109);
});

test("la version UI a package.json comme source et n'est plus codée en dur dans app.js", () => {
  assert.match(generator, /package\.json/);
  assert.match(generator, /ambient-ui-manifest\.template\.json/);
  assert.match(uiMeta, /"version": "0\.38\.0"/);
  assert.match(app, /const UI = UI_META/);
  assert.doesNotMatch(app, /version:\s*"0\.\d+\.\d+"/);
  assert.match(build, /generate-ui-meta\.mjs/);
  assert.match(build, /manifest\.ui_version = packageJson\.version/);
  assert.match(build, /manifest\.version = packageJson\.version/);
  assert.equal(manifest.ui_version, "0.38.0");
  assert.equal(manifest.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
});

test("l'arrêt coopératif des retraitements est contractuel et activé", () => {
  const pathValue = "/api/v1/audio-reprocess-jobs/{job_id}/cancel";
  assert.equal(Boolean(spec.paths?.[pathValue]?.post), true);
  assert.match(spec.paths[pathValue].post.description, /running devient cancelling puis cancelled/);
  assert.match(api, /cancelAudioReprocessJob/);
  assert.match(app, /hasOperation\("POST", CONTRACT_PATHS\.cancelAudioReprocessJob\)/);
  assert.match(app, /cancel-audio-reprocess-job/);
  assert.match(app, /Arrêt demandé/);
});

test("la continuation d'une session fermée est contractuelle et conditionnée à l'audio", () => {
  const pathValue = "/api/v1/sessions/{session_id}/continue";
  assert.equal(Boolean(spec.paths?.[pathValue]?.post), true);
  assert.match(spec.paths[pathValue].post.description, /session_id/);
  assert.match(api, /continueSession/);
  assert.match(app, /session\.status === "closed"/);
  assert.match(app, /session\.origin === "live_capture"/);
  assert.match(app, /audioArchives\.length > 0/);
  assert.match(app, /hasOperation\("POST", CONTRACT_PATHS\.continueSession\)/);
  assert.match(app, /continue-session-list/);
});
