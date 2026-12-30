import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const manifest = JSON.parse(fs.readFileSync(new URL("../ambient-ui-manifest.template.json", import.meta.url), "utf8"));
const has = (method, route) => Boolean(spec.paths?.[route]?.[method.toLowerCase()]);

test("v0.15 active API 1.11 et 73 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  let count = 0;
  for (const item of Object.values(spec.paths || {})) for (const method of ["get","post","put","patch","delete"]) if (item?.[method]) count++;
  assert.equal(count, 109);
});

test("CCR-013 quotas provider est intégré dans Status", () => {
  assert.equal(has("GET", "/api/v1/provider-quotas"), true);
  assert.match(api, /providerQuotas:/);
  assert.match(app, /Quotas provider/);
  assert.match(app, /q\.remaining/);
  assert.match(app, /q\.resets_at/);
});

test("CCR-014 affectations complètes de profil est intégré", () => {
  assert.equal(has("GET", "/api/v1/speakers/{profile_id}/assignments"), true);
  assert.match(api, /speakerAssignments:/);
  assert.match(app, /Présence dans les sessions/);
  assert.match(app, /play-assignment-sample/);
});

test("CCR-015 reprocessing audio impose un dry-run UI avant lancement", () => {
  assert.equal(has("POST", "/api/v1/sessions/{session_id}/audio/reprocess"), true);
  assert.equal(has("GET", "/api/v1/sessions/{session_id}/audio/reprocess-jobs"), true);
  assert.match(api, /reprocessSessionAudio:/);
  assert.match(app, /dry_run: dryRun/);
  assert.match(app, /Prévisualiser/);
  assert.match(app, /lastPlan\.destructive/);
});

test("CCR-018 réaffecte uniquement les segments du passage et expose undo", () => {
  assert.equal(has("POST", "/api/v1/sessions/{session_id}/speaker-segment-reassignments"), true);
  assert.equal(has("POST", "/api/v1/speaker-segment-reassignment-operations/{operation_id}/undo"), true);
  assert.match(api, /reassignSpeakerSegments:/);
  assert.match(api, /undoSpeakerSegmentReassignment:/);
  assert.match(app, /Ce passage est une autre personne/);
  assert.match(app, /passageSegmentIds/);
});

test("backlog audio: chaque item montre un bouton même si audio indisponible", () => {
  assert.match(app, /Audio non disponible pour ce passage/);
  assert.match(app, /audioArchiveForTranscriptItem/);
  assert.match(app, /"audio-end"/);
  assert.match(app, /iconAction\(\{ className: "utterance-audio-jump"/);
});

test("réexamen speaker permet d'écouter avant accepter ou rejeter", () => {
  assert.match(app, /listen-rematch-sample/);
  assert.match(app, /Écoute l’extrait avant de décider/);
  assert.match(app, /accept-rematch/);
  assert.match(app, /reject-rematch/);
});

test("un profil peut être désidentifié atomiquement de toute la session", () => {
  assert.equal(has("DELETE", "/api/v1/sessions/{session_id}/speaker-profile-assignments/{profile_id}"), true);
  assert.match(app, /session-profile-absent/);
  assert.match(app, /Personne absente de cette session/);
  assert.match(api, /unidentifySessionProfile:/);
  assert.match(app, /await api\.unidentifySessionProfile\(id, profileId\)/);
  assert.match(app, /already_absent/);
});
