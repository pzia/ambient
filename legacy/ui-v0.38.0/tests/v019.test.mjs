import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const components = fs.readFileSync(new URL("../src/ui-components.js", import.meta.url), "utf8");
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

test("les capacités v0.19 restent présentes sous le contrat courant", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.ok(operationCount() >= 80);
  assert.match(catalog, /"api_contract_version": "1\.29\.0"/);
});

test("la désidentification profil/session n'utilise plus le fallback par cluster", () => {
  const route = "/api/v1/sessions/{session_id}/speaker-profile-assignments/{profile_id}";
  assert.equal(Boolean(spec.paths?.[route]?.delete), true);
  assert.equal(spec.paths[route].delete.operationId, "unidentifyProfileFromSession");
  assert.match(api, /unidentifySessionProfile: .*speaker-profile-assignments/);
  assert.match(app, /await api\.unidentifySessionProfile\(id, profileId\)/);
  const start = app.indexOf('document.querySelectorAll(".session-profile-absent")');
  const end = app.indexOf('document.querySelector("#session-corrections-history")', start);
  assert.ok(start >= 0 && end > start);
  assert.doesNotMatch(app.slice(start, end), /api\.unidentifySpeaker\(id,/);
});

test("EML est un contexte local garanti par le contrat et reflété par l'UI", () => {
  const route = "/api/v1/sessions/{session_id}/attachments";
  assert.match(spec.paths[route].post.description, /\.eml \/ message\/rfc822/);
  assert.match(spec.paths[route].post.description, /text\/plain est préféré à text\/html/);
  assert.match(app, /mime_type: isEml \? "message\/rfc822"/);
  assert.match(app, /kind: isEml \? "source_document"/);
  assert.match(app, /E-mail \.eml extrait localement/);
  assert.match(components, /email:/);
});

test("un retraitement pending/running peut être arrêté sans tuer le daemon", () => {
  const route = "/api/v1/audio-reprocess-jobs/{job_id}/cancel";
  assert.equal(Boolean(spec.paths?.[route]?.post), true);
  assert.equal(spec.paths[route].post.operationId, "cancelAudioReprocessJob");
  assert.match(spec.paths[route].post.description, /running devient cancelling puis cancelled/);
  const jobState = spec.components.schemas.AudioReprocessJob.properties.state.enum;
  assert.deepEqual(jobState, ["pending", "running", "cancelling", "cancelled", "completed", "failed"]);
  assert.match(api, /cancelAudioReprocessJob/);
  assert.match(app, /cancel-audio-reprocess-job/);
  assert.match(app, /stateValue === "cancelling"/);
});

test("une session closed live est continuable uniquement lorsqu'un archive audio reste disponible", () => {
  const route = "/api/v1/sessions/{session_id}/continue";
  assert.equal(Boolean(spec.paths?.[route]?.post), true);
  assert.equal(spec.paths[route].post.operationId, "continueSession");
  assert.match(app, /session\.status === "closed"/);
  assert.match(app, /session\.origin === "live_capture"/);
  assert.match(app, /apiItems\(audio, "archives"\)\.some\(item => item\?\.available\)/);
  assert.match(app, /continue-session-list/);
  assert.match(app, /active_session_conflict/);
  assert.match(app, /result = await run\(true\)/);
});

test("la comparaison STT est exposée comme workflow non destructif avec historique", () => {
  assert.equal(Boolean(spec.paths?.["/api/v1/stt/comparison-targets"]?.get), true);
  assert.equal(Boolean(spec.paths?.["/api/v1/sessions/{session_id}/stt-comparisons"]?.post), true);
  assert.equal(Boolean(spec.paths?.["/api/v1/sessions/{session_id}/stt-comparisons"]?.get), true);
  assert.equal(Boolean(spec.paths?.["/api/v1/stt-comparison-jobs/{job_id}"]?.get), true);
  assert.match(api, /sttComparisonTargets/);
  assert.match(api, /createSessionSttComparison/);
  assert.match(api, /sessionSttComparisons/);
  assert.match(app, /Comparer les modèles STT/);
  assert.match(app, /openSttComparisonDialog/);
  assert.match(app, /openSttComparisonJobsDialog/);
  assert.match(app, /word_agreement/);
  assert.match(components, /compare:/);
});

test("le retraitement ne peut pas lancer un payload différent du dernier dry-run", () => {
  assert.match(app, /const invalidatePlan = \(\) => \{/);
  assert.match(app, /form\?\.addEventListener\("input", invalidatePlan\)/);
  assert.match(app, /form\?\.addEventListener\("change", invalidatePlan\)/);
  assert.match(app, /lastPayload = payloadFromForm\(true\)/);
  assert.match(app, /const payload = \{ \.\.\.lastPayload, dry_run: false,/);
  assert.doesNotMatch(app, /const payload = payloadFromForm\(false\)/);
});

test("les CCR locales 019/020/022 sont marquées résolues et l'annulation est renumérotée 023", () => {
  const c19 = fs.readFileSync(new URL("../contracts/ccr/CCR-019-session-profile-unidentify-all.md", import.meta.url), "utf8");
  const c20 = fs.readFileSync(new URL("../contracts/ccr/CCR-020-eml-session-context.md", import.meta.url), "utf8");
  const c21 = fs.readFileSync(new URL("../contracts/ccr/CCR-021-cancel-audio-reprocess-job.md", import.meta.url), "utf8");
  const c22 = fs.readFileSync(new URL("../contracts/ccr/CCR-022-continue-closed-session.md", import.meta.url), "utf8");
  const c23 = fs.readFileSync(new URL("../contracts/ccr/CCR-023-cancel-audio-reprocess-job-resolved.md", import.meta.url), "utf8");
  assert.match(c19, /Status: released/);
  assert.match(c19, /Released in API: 1\.12\.0/);
  assert.match(c20, /Status: released/);
  assert.match(c22, /Released in API: 1\.13\.0/);
  assert.match(c21, /superseded \/ renumbered/);
  assert.match(c21, /CCR-023/);
  assert.match(c23, /Status: released/);
});
