import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const css = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const components = fs.readFileSync(new URL("../src/ui-components.js", import.meta.url), "utf8");
const build = fs.readFileSync(new URL("../scripts/build.mjs", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));

test("les invariants Dense Workspace restent valides avec le contrat courant API 1.13 / 80 opérations", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(spec.info.version, "1.29.0");
  let count = 0;
  for (const item of Object.values(spec.paths || {})) for (const method of ["get","post","put","patch","delete"]) if (item?.[method]) count++;
  assert.equal(count, 109);
});

test("la surface principale est fluide et la densité est pilotée par tokens", () => {
  assert.match(css, /--control-h: 2rem/);
  assert.match(css, /--panel-padding: \.65rem/);
  assert.match(css, /\.topbar__inner \{ max-width: none; width: 100%/);
  assert.match(css, /\.main \{ max-width: none; width: 100%/);
  assert.match(css, /\.session-layout \{ grid-template-columns: minmax\(0, 1fr\) clamp\(300px, 27vw, 430px\)/);
});

test("les composants métier de présentation sont mutualisés", () => {
  for (const symbol of ["iconAction", "resourceIndicator", "speechItem", "documentActions"]) assert.match(components, new RegExp(`export function ${symbol}`));
  assert.match(build, /"ui-components\.js"/);
  const uses = app.match(/speechItem\(\{/g) || [];
  assert.ok(uses.length >= 4, `speechItem doit être réutilisé dans plusieurs écrans, trouvé ${uses.length}`);
});

test("SpeechItem homogénéise transcript recherche profil et réexamen", () => {
  assert.match(app, /function transcriptRow[\s\S]*return speechItem\(/);
  assert.match(app, /function searchHit[\s\S]*return speechItem\(/);
  assert.match(app, /function sampleCard[\s\S]*return speechItem\(/);
  assert.match(app, /className: "rematch-card"/);
  assert.match(app, /Chaque proposition reprend la même présentation qu’un passage de conversation/);
});

test("désolidariser un passage est une action directe annulable", () => {
  assert.match(app, /className: "detach-speaker-passage"/);
  assert.match(app, /Désolidariser ce passage de/);
  assert.match(app, /target_speaker_cluster: null, target_profile_id: null/);
  assert.match(app, /undoSpeakerSegmentReassignment\(result\.operation_id\)/);
  assert.match(app, /label: "Annuler"/);
});

test("les ressources de session sont accessibles depuis la barre d’actions compacte", () => {
  assert.match(app, /sessionTabShortcut\("speakers"/);
  assert.match(app, /sessionTabShortcut\("context"/);
  assert.match(app, /sessionTabShortcut\("documents"/);
  assert.match(app, /sessionTabShortcut\("audio"/);
  assert.match(app, /session-tab-shortcut__badge/);
  assert.doesNotMatch(app, /session-info-strip/);
  assert.match(components, /resource-indicator--/);
});

test("les documents LLM sont lisibles copiables et téléchargeables en Markdown", () => {
  assert.match(app, /copyMarkdown\(doc\)/);
  assert.match(app, /navigator\.clipboard\?\.writeText/);
  assert.match(app, /new Blob\(\[String\(doc\?\.markdown/);
  assert.match(app, /\.md`/);
  assert.match(components, /copy-session-document/);
  assert.match(components, /download-session-document/);
});

test("les actions icônes ont tooltip ARIA et cibles tactiles adaptées", () => {
  assert.match(components, /data-tooltip=/);
  assert.match(components, /aria-label=/);
  assert.match(css, /@media \(pointer: coarse\)/);
  assert.match(css, /--control-h: 2\.75rem/);
});
