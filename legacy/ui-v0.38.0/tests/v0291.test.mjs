import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const json = rel => JSON.parse(read(rel));
const app = read("src/app.js");
const transcript = read("src/features/session-transcript.js");
const styles = read("src/styles.css");

test("v0.29.1 regroupe la navigation Session dans la barre sticky", () => {
  assert.equal(json("package.json").version, "0.38.0");
  assert.equal(json("ambient-ui-manifest.template.json").ui_version, "0.38.0");
  assert.match(styles, /\.session-page-head \{ position: sticky/);
  assert.match(app, /session-tab-shortcuts/);
  for (const target of ["speakers", "context", "documents", "audio"]) {
    assert.match(app, new RegExp(`sessionTabShortcut\\("${target}"`));
  }
});

test("la rangée de ressources au-dessus du transcript est supprimée sans toucher aux onglets latéraux", () => {
  assert.doesNotMatch(app, /sessionSummaryStrip|session-info-strip/);
  for (const target of ["speakers", "context", "documents", "audio"]) {
    assert.match(app, new RegExp(`data-session-tab="${target}"`));
  }
  assert.match(app, /class="session-aside-tabs"/);
});

test("les raccourcis sticky et les onglets latéraux partagent le même état actif", () => {
  assert.match(transcript, /\[data-session-tab-target\][\s\S]*aria-pressed/);
  assert.match(transcript, /button\.dataset\.sessionTabTarget === tabId/);
  assert.match(styles, /\.session-tab-shortcut\[aria-pressed="true"\]/);
  assert.match(styles, /\.session-tab-shortcut__badge/);
});
