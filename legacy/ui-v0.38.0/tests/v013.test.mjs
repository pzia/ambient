import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));

const has = (method, route) => Boolean(spec.paths?.[route]?.[method.toLowerCase()]);

test("v0.13 active API 1.11.0 et expose les backends STT locaux", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(has("GET", "/api/v1/stt/backends"), true);
  assert.match(api, /sttBackends:/);
  assert.match(app, /sttBackendCatalogView/);
  assert.match(app, /Whisper local/);
  assert.match(app, /MOSS local/);
  assert.match(app, /local_vosk/);
  assert.match(styles, /\.stt-backend-list/);
});

test("le catalogue backend reste read-only et la sélection passe par les model_id contractuels", () => {
  assert.match(app, /Status → STT/);
  assert.match(api, /setSttSelection/);
  assert.doesNotMatch(api, /setSttBackend|selectSttBackend|stt\/backends.*method:\s*"POST"/);
});

test("l'onglet Interlocuteurs de session agrège les profils globaux utilisés", () => {
  assert.match(app, /function sessionUsedProfileGroups/);
  assert.match(app, /if \(speaker\?\.speaker_profile_id == null\) continue/);
  assert.match(app, /groups\.get\(profileId\)/);
  assert.match(app, /clusters\.includes/);
  assert.match(app, /Une ligne par profil global utilisé dans la session/);
  assert.match(app, /sessionUsedProfileCard/);
  assert.match(app, /Aucun profil identifié n’est utilisé dans cette session/);
  assert.doesNotMatch(app, /sessionSpeakers\.map\(s => sessionSpeakerCard\(s\)\)/);
});

test("API Explorer suit les 73 opérations 1.9", () => {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) {
    for (const method of ["get", "post", "put", "patch", "delete"]) if (item?.[method]) count++;
  }
  assert.equal(count, 109);
});
