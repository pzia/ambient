import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const json = rel => JSON.parse(read(rel));

const pkg = json("package.json");
const manifest = json("ambient-ui-manifest.template.json");
const spec = json("contracts/current/openapi.json");
const appSource = read("src/app.js");
const transcriptSource = read("src/features/session-transcript.js");
const ccr = read("contracts/ccr/CCR-039-global-speaker-learning-reset.md");

// Ce fichier conserve le garde-fou du hotfix 0.28.1, même si la baseline courante évolue.
test("l'injection speaker Session corrigée en 0.28.1 reste présente", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.equal(manifest.api.minimum, "1.29.0");
  assert.match(transcriptSource, /createSessionTranscriptFeature\(\{[\s\S]*loadAssignableSpeakerProfiles,[\s\S]*\}\) \{/);
  assert.match(appSource, /createSessionTranscriptFeature\(\{[\s\S]*loadAssignableSpeakerProfiles,[\s\S]*\}\);/);
});

test("CCR-039 demandée en 0.28.1 est désormais résolue et publiée en API 1.20", () => {
  assert.match(ccr, /Status: \*\*resolved\*\*/);
  assert.match(ccr, /API target: \*\*v1\.20\.0\*\*/);
  assert.equal(spec.paths["/api/v1/speaker-recognition/reset"].post.operationId, "resetSpeakerRecognition");
  assert.equal(fs.existsSync(path.join(root, "contracts/current/change-requests/CCR-039-global-speaker-learning-reset.md")), true);
});

test("la décision finale conserve le mode acoustique et le reset total sans effacer les contenus Session", () => {
  assert.match(ccr, /scope=acoustic|Scope `acoustic`/i);
  assert.match(ccr, /conserve les profils, noms et affectations humaines/i);
  assert.match(ccr, /scope=full|Scope `full`/i);
  assert.match(ccr, /sans toucher au texte, à l’audio, aux documents\/PJ ou aux batch transcripts/i);
});
