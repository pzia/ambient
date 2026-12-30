import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));

const has = (method, path) => Boolean(spec.paths?.[path]?.[method.toLowerCase()]);

test("API 1.9 conserve stockage et rétention audio avec preview protégée", () => {
  assert.equal(has("GET", "/api/v1/storage"), true);
  assert.equal(has("GET", "/api/v1/sessions/{session_id}/audio"), true);
  assert.equal(has("POST", "/api/v1/sessions/{session_id}/audio/retain"), true);
  assert.equal(has("DELETE", "/api/v1/sessions/{session_id}/audio/retain"), true);
  assert.equal(has("POST", "/api/v1/sessions/{session_id}/audio/{archive_id}/preview"), true);
  assert.equal(has("GET", "/api/v1/audio-retention"), true);
  assert.match(api, /sessionAudio:/);
  assert.match(api, /retainSessionAudio:/);
  assert.match(api, /releaseSessionAudio:/);
  assert.match(api, /startSessionAudioPreview:/);
});

test("l'UI session expose l'audio retenu sans simuler data-move", () => {
  assert.match(app, /function sessionAudioPanel/);
  assert.match(app, /Audio de session/);
  assert.match(app, /Conserver/);
  assert.match(app, /Ne plus protéger/);
  assert.match(app, /play-session-audio-archive/);
  assert.match(app, /preview protégée anti-réingestion/);
  assert.match(app, /Stockage hot \/ cold/);
  assert.doesNotMatch(app, /dataMove:/);
});

test("la liste sessions offre renommer et supprimer sur chaque item", () => {
  assert.match(app, /rename-session-list/);
  assert.match(app, /delete-session-list/);
  assert.match(styles, /\.session-card__actions/);
});

test("la session utilise un panneau droit repliable pour speakers PJ documents et audio", () => {
  assert.match(app, /sessionAsideCollapsed/);
  assert.match(app, /toggle-session-aside/);
  assert.match(app, /session-attachments-panel/);
  assert.match(app, /session-documents-panel/);
  assert.match(app, /session-audio-panel/);
  assert.match(styles, /\.session-layout--aside-collapsed \.session-aside/);
});

test("les interlocuteurs de session sont dédupliqués par profil identifié", () => {
  assert.match(app, /function sessionUsedProfileGroups/);
  assert.match(app, /speaker_profile_id == null/);
  assert.match(app, /Une ligne par profil global utilisé dans la session/);
  assert.match(app, /Clusters rattachés/);
});

test("API Admin suit exhaustivement les 73 opérations 1.9", () => {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) for (const method of ["get","post","put","patch","delete"]) if (item?.[method]) count++;
  assert.equal(count, 109);
});
