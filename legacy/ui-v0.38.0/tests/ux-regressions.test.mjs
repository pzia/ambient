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
const uiComponents = fs.readFileSync(path.join(root, "src/ui-components.js"), "utf8");
const devServer = fs.readFileSync(path.join(root, "scripts/dev-server.mjs"), "utf8");
const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const uiMeta = fs.readFileSync(path.join(root, "src/generated/ui-meta.js"), "utf8");

test("le port backend par défaut est 8766", () => {
  assert.match(devServer, /AMBIENT_API_PORT \|\| 8766/);
});

test("les refresh transcript et speakers de session préservent la position", () => {
  assert.match(app, /function transcriptViewportSnapshot\(\)/);
  assert.match(app, /data-transcript-key/);
  assert.match(app, /refreshRouteInPlace\(\{ preserveScroll: true \}\)/);
  assert.match(app, /snapshot\.atBottom/);
});

test("les speakers du transcript sont directement actionnables", () => {
  assert.match(app, /utterance__speaker-button speaker-name-trigger/);
  assert.match(app, /data-cluster=/);
  assert.match(app, /data-profile-id=/);
  assert.match(css, /\.utterance__speaker-button:focus-visible/);
});

test("la désidentification est disponible sur API 1.1+ et conserve le scroll", () => {
  assert.match(api, /unidentifySpeaker:/);
  assert.match(api, /method: "DELETE"/);
  assert.match(app, /hasOperation\("DELETE", "\/api\/v1\/sessions\/\{session_id\}\/speaker-matches\/\{speaker_cluster\}"\)/);
  assert.match(app, /Le profil global sera conservé/);
  assert.match(app, /refreshRouteInPlace\(\{ preserveScroll: true \}\)/);
});

test("le transcript est compact en forme Nom : texte avec détails sous l’horaire", () => {
  assert.match(app, /speechItem\(\{/);
  assert.match(app, /<time class="transcript-time"/);
  assert.match(app, /<details class="utterance__details">/);
  assert.match(app, /speakerHtml: speakerControl/);
  assert.match(uiComponents, /utterance__meta/);
  assert.match(uiComponents, /utterance__speaker-lead/);
  assert.match(uiComponents, /utterance__text/);
  assert.match(css, /\.speech-item \{[^}]*grid-template-columns: 4\.25rem minmax\(0,1fr\) auto/);
  assert.match(css, /\.utterance__speaker-lead \{ display: inline-flex;[^}]*white-space: nowrap;/);
  assert.match(css, /\.utterance__meta-actions/);
});

test("la preview audio est disponible depuis le dialogue speaker sur API 1.2+", () => {
  assert.match(app, /prepareSpeakerPreview/);
  assert.match(app, /hasOperation\("POST", "\/api\/v1\/sessions\/\{session_id\}\/speaker-samples\/\{sample_id\}\/preview"\)/);
  assert.match(app, /speaker-preview-audio/);
  assert.match(app, /endActivePreview/);
});

test("la gestion réversible des profils est exposée sur API 1.3+", () => {
  assert.match(app, /Fusionner vers…/);
  assert.match(app, /Extraire ce speaker/);
  assert.match(app, /Historique des corrections/);
  assert.match(app, /speaker_operation_conflict/);
});

test("le nom du speaker est le point d’entrée unique des actions courantes", () => {
  assert.match(app, /speaker-name-trigger/);
  assert.match(app, /speaker-name-menu/);
  assert.match(app, /Écouter un extrait/);
  assert.match(app, /Désidentifier/);
  assert.match(app, /Modifier \/ autre profil…/);
});


test("les sélecteurs d’identification et de fusion chargent explicitement les profils confirmed et unknown", () => {
  assert.match(app, /async function loadAssignableSpeakerProfiles\(\)/);
  assert.match(app, /const statuses = \["confirmed", "unknown"\]/);
  assert.match(app, /api\.speakers\(\{ limit: 200, offset, status \}\)/);
  assert.match(app, /offset >= total/);
  assert.match(app, /byId\.has\(String\(profile\.id\)\)/);
  const calls = app.match(/loadAssignableSpeakerProfiles\(\)/g) || [];
  assert.ok(calls.length >= 3, "helper attendu dans sa définition, la session et la fusion speaker");
});
test("la version applicative provient des métadonnées générées", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.match(app, /import \{ UI_META \} from "\.\/generated\/ui-meta\.js"/);
  assert.match(app, /const UI = UI_META/);
  assert.doesNotMatch(app, /version:\s*"0\.\d+\.\d+"/);
  assert.match(uiMeta, /"version": "0\.38\.0"/);
  assert.match(uiMeta, /"apiMinimum": "1\.29\.0"/);
});


test("les refresh SSE de route sont silencieux et ne reconstruisent pas le shell", () => {
  assert.match(app, /async function refreshRouteInPlace/);
  assert.match(app, /main\.innerHTML = content/);
  assert.match(app, /main\.setAttribute\("aria-busy", "true"\)/);
  assert.match(app, /routeRefreshInFlight/);
  assert.match(app, /routeRefreshQueued/);
  const invalidationStart = app.indexOf("function scheduleInvalidation");
  const invalidationBlock = app.slice(invalidationStart, app.indexOf("function refreshHeaderOnly", invalidationStart));
  assert.match(invalidationBlock, /refreshRouteInPlace\(\{ preserveScroll: true \}\)/);
  assert.doesNotMatch(invalidationBlock, /render\(\{ preserveScroll: true \}\)/);
});

test("Record et Live sont mutés indépendamment via capture/state", () => {
  assert.match(app, /id="record-toggle"/);
  assert.match(app, /id="live-transcription-toggle"/);
  assert.match(app, /mutateCaptureState\("recording_enabled"\)/);
  assert.match(app, /mutateCaptureState\("live_transcription_preference"\)/);
  assert.match(app, /api\.patchCaptureState\(\{ \[field\]: next \}\)/);
  assert.match(app, /livePreferred = capture\.live_transcription_preference === true/);
  assert.match(app, /liveActive = capture\.live_transcription_active === true/);
  assert.doesNotMatch(app, /captureExpectedPaused/);
});

test("les mutations speaker ne déclenchent plus de refresh global", () => {
  const flushStart = app.indexOf("function flushPendingInvalidations");
  const flushBlock = app.slice(flushStart, app.indexOf("function showToast", flushStart));
  assert.match(flushBlock, /refreshRouteInPlace\(\{ preserveScroll: true \}\)/);
  assert.doesNotMatch(flushBlock, /render\(/);
  assert.match(app, /await api\.matchSpeaker\(id, payload\)/);
  assert.match(app, /state\.pendingInvalidations\.add\("speakers\.changed"\)/);
});

test("le refresh explicite Interlocuteurs reste dans la vue courante", () => {
  const start = app.indexOf('document.querySelector("#refresh-speakers")');
  const block = app.slice(start, start + 220);
  assert.match(block, /refreshRouteInPlace\(\)/);
  assert.doesNotMatch(block, /render\(\)/);
});
