import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const generator = fs.readFileSync(path.join(root, "scripts/generate-contracts.mjs"), "utf8");
const updater = fs.readFileSync(path.join(root, "scripts/update_contract_release.py"), "utf8");
const ccr = fs.readFileSync(path.join(root, "contracts/ccr/CCR-001-unidentify-session-speaker.md"), "utf8");

 test("le workflow de contrat v1 est embarqué", () => {
  assert.ok(fs.existsSync(path.join(root, "contracts/workflow-v1/PROCESS.md")));
  assert.ok(fs.existsSync(path.join(root, "contracts/workflow-v1/instructions/UI-CHAT-INSTRUCTIONS.md")));
});

test("le build consomme contracts/current et non le handoff bootstrap", () => {
  assert.match(generator, /contracts["'], ["']current["'], ["']openapi\.json/);
  assert.doesNotMatch(generator, /handoff["'], ["']contracts["'], ["']openapi\.json/);
});

test("le projet expose l'import d'une Contract Release", () => {
  assert.equal(pkg.scripts["update:contract"], "python3 scripts/update_contract_release.py");
  assert.match(updater, /ambient-transcriber-api-contract/);
  assert.match(updater, /source_of_truth/);
  assert.match(updater, /major API incompatible/);
  execFileSync("python3", [path.join(root, "scripts/update_contract_release.py"), "--help"], { stdio: "pipe" });
});

test("CCR-001 résolue autorise la désidentification publiée en API 1.1.0", () => {
  assert.match(ccr, /Status: released/);
  assert.match(ccr, /API \*\*1\.1\.0\*\*/);
  assert.match(ccr, /DELETE \/api\/v1\/sessions\/\{session_id\}\/speaker-matches\/\{speaker_cluster\}/);
  assert.match(ccr, /speaker_match_method = user-unidentified/);
  const api = fs.readFileSync(path.join(root, "src/api.js"), "utf8");
  assert.match(api, /speaker-matches\/\$\{encodeURIComponent\(speakerCluster\)\}/);
  assert.match(api, /method: "DELETE"/);
});

test("CCR-002 résolue publie la preview audio isolée en API 1.2.0", () => {
  const ccr2 = fs.readFileSync(path.join(root, "contracts/ccr/CCR-002-speaker-audio-preview-no-reingestion.md"), "utf8");
  assert.match(ccr2, /Status: accepted-with-changes/);
  assert.match(ccr2, /API \*\*1\.2\.0\*\*/);
  assert.match(ccr2, /POST \/api\/v1\/sessions\/\{session_id\}\/speaker-samples\/\{sample_id\}\/preview/);
  assert.match(ccr2, /GET \/api\/v1\/audio-previews\/\{preview_id\}\/media/);
  assert.match(ccr2, /DELETE \/api\/v1\/audio-previews\/\{preview_id\}/);
  assert.match(ccr2, /parole réelle simultanée.*perdue/i);
});

test("CCR-003 publie merge split audit undo en API 1.3.0", () => {
  const ccr3 = fs.readFileSync(path.join(root, "contracts/ccr/CCR-003-speaker-profile-management.md"), "utf8");
  assert.match(ccr3, /Status: released/);
  assert.match(ccr3, /API 1\.3\.0/);
  assert.match(ccr3, /POST \/api\/v1\/speakers\/\{profile_id\}\/merge/);
  assert.match(ccr3, /POST \/api\/v1\/speakers\/\{profile_id\}\/split/);
  assert.match(ccr3, /GET \/api\/v1\/speaker-operations/);
  assert.match(ccr3, /speaker-operations\/\{operation_id\}\/undo/);
});

test("l'importeur accepte les répertoires de types types ou typescript", () => {
  assert.match(updater, /TYPE_DIR_ALTERNATIVES = \{"types", "typescript"\}/);
});

test("CCR-004/005/006 sont archivées comme released en API 1.4.0", () => {
  for (const [name, capability] of [
    ["CCR-004-speaker-identity-assistance.md", /suggest|identit/i],
    ["CCR-005-session-markdown-documents.md", /Markdown|summary|conversation/i],
    ["CCR-006-session-attachments.md", /pièces jointes|PJ|base64/i],
  ]) {
    const text = fs.readFileSync(path.join(root, "contracts/ccr", name), "utf8");
    assert.match(text, /Status: released/);
    assert.match(text, /1\.4\.0/);
    assert.match(text, capability);
  }
});

test("CCR-007 est released et publie le cycle de vie session en API 1.5.0", () => {
  const text = fs.readFileSync(path.join(root, "contracts/ccr/CCR-007-session-lifecycle.md"), "utf8");
  assert.match(text, /Status: released/);
  assert.match(text, /API 1\.5\.0/);
  assert.match(text, /POST \/api\/v1\/sessions/);
  assert.match(text, /DELETE \/api\/v1\/sessions\/\{session_id\}/);
  assert.match(text, /active_session_conflict/);
  assert.match(text, /session_busy/);
});
