import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const api = fs.readFileSync(new URL("../src/api.js", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const components = fs.readFileSync(new URL("../src/ui-components.js", import.meta.url), "utf8");
const ccr19 = fs.readFileSync(new URL("../contracts/ccr/CCR-019-session-profile-unidentify-all.md", import.meta.url), "utf8");
const ccr20 = fs.readFileSync(new URL("../contracts/ccr/CCR-020-eml-session-context.md", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));

test("les ressources Sessions v0.17 restent compatibles avec le contrat courant API 1.13 / 80 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(spec.info.version, "1.29.0");
  let count = 0;
  for (const item of Object.values(spec.paths || {})) for (const method of ["get","post","put","patch","delete"]) if (item?.[method]) count++;
  assert.equal(count, 109);
});

test("la liste Sessions hydrate paresseusement ses ressources", () => {
  assert.match(app, /sessionListResourceCache/);
  assert.match(app, /IntersectionObserver/);
  assert.match(app, /rootMargin: "240px 0px"/);
  assert.match(app, /const calls = \[api\.attachments\(sessionId, \{ limit: 50, offset: 0 \}\), api\.sessionDocuments\(sessionId, \{ limit: 50, offset: 0, include_content: false \}\), shouldLoadAudio \? api\.sessionAudio\(sessionId\)/);
  assert.match(app, /data-session-resource-id/);
  assert.match(app, /if \(types\.has\("sessions.changed"\)\) sessionListResourceCache\.clear\(\)/);
});

test("contexte résumé et conversation sont distingués dans la liste Sessions", () => {
  assert.match(app, />Contexte</);
  assert.match(app, />Résumé</);
  assert.match(app, />Conversation</);
  assert.match(app, /latestDocumentForMode\(documents, "summary"\)/);
  assert.match(app, /latestDocumentForMode\(documents, "conversation"\)/);
  assert.match(components, /summary:/);
  assert.match(components, /conversation:/);
  assert.match(css, /\.session-resource-link--llm/);
});

test("les documents LLM de la liste deep-linkent vers la production exacte", () => {
  assert.match(app, /\?tab=documents&document_id=/);
  assert.match(app, /const requestedTab = params\.get\("tab"\)/);
  assert.match(app, /requestedDocumentId/);
  assert.match(app, /open-session-document\[data-document-id=/);
});

test("CCR-019 est publiée et utilisée atomiquement", () => {
  const pathValue = "/api/v1/sessions/{session_id}/speaker-profile-assignments/{profile_id}";
  assert.equal(Boolean(spec.paths?.[pathValue]?.delete), true);
  assert.match(api, /unidentifySessionProfile/);
  assert.match(app, /CONTRACT_PATHS\.unidentifySessionProfile/);
  assert.match(app, /await api\.unidentifySessionProfile\(id, profileId\)/);
  assert.doesNotMatch(app.slice(app.indexOf('document.querySelectorAll(".session-profile-absent")'), app.indexOf('document.querySelector("#session-corrections-history")')), /api\.unidentifySpeaker\(id, cluster\)/);
});

test("les fichiers EML sont envoyés comme message/rfc822 avec extraction garantie", () => {
  assert.match(app, /\.eml\$\/i/);
  assert.match(app, /mime_type: isEml \? "message\/rfc822"/);
  assert.match(app, /kind: isEml \? "source_document"/);
  assert.match(app, /extraction_status === "ready"/);
  assert.match(app, /extrait localement/);
  assert.match(components, /email:/);
  assert.match(spec.paths["/api/v1/sessions/{session_id}/attachments"].post.description, /message\/rfc822/);
});
