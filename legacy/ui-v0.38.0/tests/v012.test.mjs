import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const state = fs.readFileSync(new URL("../src/state.js", import.meta.url), "utf8");
const capabilities = fs.readFileSync(new URL("../src/capabilities.js", import.meta.url), "utf8");
const dialogs = fs.readFileSync(new URL("../src/dialogs.js", import.meta.url), "utf8");
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));

const has = (method, path) => Boolean(spec.paths?.[path]?.[method.toLowerCase()]);

test("v0.13 utilise les capacités OpenAPI plutôt que des gates de versions dispersés", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.match(app, /createCapabilities\(API_CATALOG\)/);
  assert.match(app, /function hasOperation\(method, path\)/);
  assert.match(capabilities, /keys = new Set/);
  assert.doesNotMatch(app, /apiSupports\(/);
});

test("l'architecture runtime est découpée sans dépendance externe", () => {
  assert.match(app, /from "\.\/api\.js"/);
  assert.match(app, /from "\.\/state\.js"/);
  assert.match(app, /from "\.\/dialogs\.js"/);
  assert.match(api, /path\.startsWith\("\/api\/v1\/"\)/);
  assert.match(state, /sessionAsideTab/);
  assert.doesNotMatch(app + api + state + dialogs, /https?:\/\/(?!www\.w3\.org)/);
});

test("la Session est un workspace avec navigation sticky et panneau contextuel à onglets", () => {
  assert.match(app, /session-tab-shortcuts/);
  assert.match(app, /sessionTabShortcut/);
  assert.match(app, /session-aside-tabs/);
  for (const tab of ["speakers", "context", "documents", "audio"]) {
    assert.match(app, new RegExp(`data-session-tab="${tab}"`));
    assert.match(app, new RegExp(`sessionTabShortcut\\("${tab}"`));
  }
  assert.match(app, /activateSessionTab/);
  assert.match(styles, /\.session-page-head \{ position: sticky/);
  assert.match(styles, /\.session-tab-shortcuts/);
  assert.doesNotMatch(app, /sessionSummaryStrip|session-info-strip/);
});

test("le nom du speaker centralise identité preview désidentification et éditeur complet", () => {
  assert.match(app, /speaker-name-menu/);
  assert.match(app, /speaker-quick-profile/);
  assert.match(app, /Écouter un extrait/);
  assert.match(app, /Désidentifier/);
  assert.match(app, /Modifier \/ autre profil…/);
  assert.match(app, /event\.key !== "Escape"/);
  assert.doesNotMatch(app, /speakerContext\s*=/);
});

test("les suggestions acoustiques et LLM sont présentées comme propositions à validation humaine", () => {
  assert.match(app, /proposal_kind: "rematch"/);
  assert.match(app, /proposal_kind: "identity"/);
  assert.match(app, /proposal_source/);
  assert.match(app, /speaker-proposal-accept/);
  assert.match(app, /data-proposal-kind/);
  assert.match(app, /acceptSpeakerRematchSuggestion/);
  assert.match(app, /await api\.matchSpeaker\(id, payload\)/);
});

test("la Session expose un historique unifié des corrections et le split depuis la lecture", () => {
  assert.match(app, /openSessionCorrectionsHistory/);
  assert.match(app, /sessionSegmentSplits/);
  assert.match(app, /speakerOperations/);
  assert.match(app, /Historique des corrections/);
  assert.match(app, /Corriger un passage multi-speaker…/);
  assert.match(app, /Deux personnes parlent ici…/);
});

test("pièces jointes et documents IA ont des actions directes et états explicites", () => {
  assert.match(app, /Contexte & pièces jointes/);
  assert.match(app, /Utilisée par l’IA/);
  assert.match(app, /Texte prêt/);
  assert.match(app, /Générer un résumé/);
  assert.match(app, /Mettre la conversation au propre/);
  assert.match(app, /quick-generate-document/);
  assert.match(app, /Options avancées/);
});

test("l'audio retenu peut être relu et retraité depuis un passage", () => {
  assert.equal(has("GET", "/api/v1/sessions/{session_id}/audio"), true);
  assert.equal(has("POST", "/api/v1/sessions/{session_id}/audio/{archive_id}/preview"), true);
  assert.match(app, /session-audio-dock/);
  assert.match(app, /utterance-audio-jump/);
  assert.match(app, /audioSeekSeconds/);
  assert.match(app, /playSessionAudioArchive/);
  assert.match(app, /Retraiter depuis l’audio retenu/);
});

test("Interlocuteurs sépare profils doublons maintenance reconnaissance et historique", () => {
  assert.match(app, /sectionTabs/);
  for (const section of ["profiles", "duplicates", "maintenance", "recognition"]) assert.ok(app.includes(`["${section}",`), section);
  assert.match(app, /Historique/);
  assert.match(app, /paginationControls/);
  assert.match(app, /profileOffset/);
});

test("Sessions et profils utilisent une pagination métier", () => {
  assert.match(app, /Number\(params\.limit \|\| 50\)/);
  assert.match(app, /Number\(params\.offset \|\| 0\)/);
  assert.match(app, /paginationControls\(page/);
  assert.match(app, /profileLimit/);
  assert.match(app, /profileOffset/);
});

test("Recherche ne montre que les filtres contractés et ouvre le résultat au segment", () => {
  assert.match(app, /focus_segment/);
  assert.match(app, /Ouvrir ce passage dans la session/);
  const start = app.indexOf("async function renderSearch()");
  const end = app.indexOf("function bindSearch", start);
  const block = app.slice(start, end);
  assert.doesNotMatch(block, /<input[^>]+disabled/i);
});

test("Status distingue capture STT provider et quotas", () => {
  assert.match(app, />Record & transcription live<\/h2>/);
  assert.match(app, />Transcription STT<\/h2>/);
  assert.match(app, />Routage STT<\/h2>/);
  assert.match(app, />Quotas provider<\/h2>/);
  assert.match(app, /providerQuotas/);
});

test("Administration et Explorateur API sont deux routes distinctes", () => {
  assert.match(app, /path === "\/admin"/);
  assert.match(app, /path === "\/api-explorer"/);
  assert.match(app, /function renderAdmin\(\)/);
  assert.match(app, /function renderApiExplorer\(\)/);
  assert.match(app, /Explorateur OpenAPI/);
});

test("les confirmations et prompts utilisent le dialogue commun", () => {
  assert.match(dialogs, /export function confirmAction/);
  assert.match(dialogs, /export function promptText/);
  assert.match(dialogs, /dialog.id = 'ambient-action-dialog'/);
  assert.doesNotMatch(app, /window\.(confirm|prompt)/);
});

test("les trois gaps backend de convergence sont formalisés", () => {
  for (const name of [
    "CCR-013-provider-quota-status.md",
    "CCR-014-speaker-profile-assignments.md",
    "CCR-015-retained-audio-reprocessing.md",
  ]) assert.equal(fs.existsSync(new URL(`../contracts/ccr/${name}`, import.meta.url)), true, name);
});

test("parcours métier principal garde toutes les mutations contractées nécessaires", () => {
  for (const fragment of [
    "createSession:", "pause:", "resume:", "matchSpeaker:", "addAttachment:",
    "generateSessionDocument:", "retainSessionAudio:", "splitTranscriptSegment:", "deleteSession:",
  ]) assert.match(api, new RegExp(fragment.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
  assert.match(app, /state\.pendingInvalidations/);
  assert.match(app, /refreshRouteInPlace/);
});
