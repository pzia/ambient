import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const app = readUiRuntimeSource();
const css = fs.readFileSync(path.join(root, "src/styles.css"), "utf8");
const api = fs.readFileSync(path.join(root, "src/api.js"), "utf8");
const spec = JSON.parse(fs.readFileSync(path.join(root, "contracts/current/openapi.json"), "utf8"));
const manifest = JSON.parse(fs.readFileSync(path.join(root, "ambient-ui-manifest.template.json"), "utf8"));
const uiMeta = fs.readFileSync(path.join(root, "src/generated/ui-meta.js"), "utf8");

function has(method, route) { return Boolean(spec.paths?.[route]?.[method.toLowerCase()]); }

test("la Contract Release active est API 1.13.0 et le runtime minimum suit", () => {
  assert.equal(spec.info.version, "1.29.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.match(uiMeta, /"apiMinimum": "1\.29\.0"/);
});

test("CCR-004 suggestions d'identité est exploitée sans attribution automatique", () => {
  assert.ok(has("GET", "/api/v1/sessions/{session_id}/speaker-identity-suggestions"));
  assert.ok(has("POST", "/api/v1/sessions/{session_id}/speaker-identity-suggestions"));
  assert.match(api, /identitySuggestions:/);
  assert.match(api, /generateIdentitySuggestions:/);
  assert.match(app, /Suggestions d’identité/);
  assert.match(app, /à confirmer/);
  assert.match(app, /Candidat sélectionné\. Valide pour confirmer l’identité/);
  assert.match(app, /await api\.matchSpeaker\(id, payload\)/);
});

test("CCR-005 documents Markdown conversation et summary est exploitée", () => {
  assert.ok(has("GET", "/api/v1/sessions/{session_id}/documents"));
  assert.ok(has("POST", "/api/v1/sessions/{session_id}/documents"));
  assert.ok(has("GET", "/api/v1/session-documents/{document_id}"));
  assert.match(api, /generateSessionDocument:/);
  assert.match(api, /sessionDocument:/);
  assert.match(app, /value="conversation"/);
  assert.match(app, /value="summary"/);
  assert.match(app, /source_hash/);
  assert.match(css, /\.markdown-view/);
});

test("CCR-006 pièces jointes locales activation suppression et base64 est exploitée", () => {
  assert.ok(has("GET", "/api/v1/sessions/{session_id}/attachments"));
  assert.ok(has("POST", "/api/v1/sessions/{session_id}/attachments"));
  assert.ok(has("PATCH", "/api/v1/session-attachments/{attachment_id}"));
  assert.ok(has("DELETE", "/api/v1/session-attachments/{attachment_id}"));
  assert.match(app, /content_base64: contentBase64/);
  assert.match(app, /enabled_for_llm/);
  assert.match(api, /setAttachmentEnabled:/);
  assert.match(api, /deleteAttachment:/);
  assert.match(app, /file\.arrayBuffer\(\)/);
});

test("le transcript propose temps relatif ou heure réelle et mémorise le choix", () => {
  assert.match(app, /ambient\.session\.timeMode/);
  assert.match(app, /data-time-mode="relative"/);
  assert.match(app, /data-time-mode="clock"/);
  assert.match(app, /data-relative=/);
  assert.match(app, /data-clock=/);
  assert.match(app, /localStorage\.setItem\("ambient\.session\.timeMode", mode\)/);
  assert.match(css, /\.segmented/);
});

test("Record et Live ont chacun un verrou anti-double-clic", () => {
  assert.match(app, /const pendingKey = isRecord \? "capturePending" : "liveTranscriptionPending"/);
  assert.match(app, /if \(state\[pendingKey\]\) return/);
  assert.match(app, /state\[pendingKey\] = true/);
  assert.match(app, /state\[pendingKey\] = false/);
  assert.match(app, /refreshCaptureControls\(\)/);
});

test("les refresh session sont différés pendant les interactions de raffinement", () => {
  assert.match(app, /beginUiInteraction\("session-refine"\)/);
  assert.match(app, /state\.pendingInvalidations\.add\("transcript\.changed"\)/);
  assert.match(app, /sessionEditorActive\(\)/);
  assert.match(app, /noteDeferredRefresh\(\)/);
  assert.match(app, /flushPendingInvalidations\(\)/);
});

test("l'onglet interlocuteurs utilise des boutons de filtre et un refresh explicite", () => {
  assert.match(app, /class="filter-pills"/);
  assert.match(app, /\["", "Tous"\]/);
  assert.match(app, /\["unknown", "Inconnus"\]/);
  assert.match(app, /\["confirmed", "Identifiés"\]/);
  assert.match(app, /showSpeakersRefreshBanner\(\)/);
  assert.match(app, /id="refresh-speakers"/);
  assert.match(css, /\.filter-pill\[aria-pressed="true"\]/);
});

test("CCR-007 création et suppression de session sont exploitées en API 1.5", () => {
  assert.equal(has("POST", "/api/v1/sessions"), true);
  assert.equal(has("DELETE", "/api/v1/sessions/{session_id}"), true);
  assert.match(api, /createSession:/);
  assert.match(api, /deleteSession:/);
  assert.match(app, /replace_active/);
  assert.match(app, /active_session_conflict/);
  assert.match(app, /session_busy/);
  assert.doesNotMatch(app, /data-contract-gap="session-create"/);
  assert.doesNotMatch(app, /data-contract-gap="session-delete"/);
});

test("API 1.5 expose la revue des doublons speakers et le provider route", () => {
  assert.equal(has("GET", "/api/v1/speaker-duplicate-candidates"), true);
  assert.match(api, /duplicateSpeakerCandidates:/);
  assert.match(app, /Doublons probables/);
  assert.match(app, /merge-duplicate-candidate/);
  assert.match(app, /provider_network_route \|\| state\.health\?\.provider_route/);
});

test("la vue interlocuteurs ne dépend pas du chargement des doublons", () => {
  const start = app.indexOf("async function renderSpeakers()");
  const end = app.indexOf("function duplicateCandidatesErrorPanel", start);
  const block = app.slice(start, end);
  assert.match(block, /section === "duplicates" && hasOperation/);
  assert.match(block, /duplicatesError = err/);
  assert.doesNotMatch(block, /Promise\.all\(\[\s\S\]*duplicateSpeakerCandidates/);
});
