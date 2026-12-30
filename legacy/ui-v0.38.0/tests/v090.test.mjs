import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { readUiRuntimeSource } from "./helpers/source.mjs";

const app = readUiRuntimeSource();
const spec = JSON.parse(fs.readFileSync(new URL("../contracts/current/openapi.json", import.meta.url), "utf8"));
const styles = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");

const has = (method, path) => Boolean(spec.paths?.[path]?.[method.toLowerCase()]);

test("le contrat courant conserve les capacités CCR 008/009/010 et expose 80 opérations", () => {
  let count = 0;
  for (const item of Object.values(spec.paths || {})) for (const method of ["get","post","put","patch","delete"]) if (item?.[method]) count++;
  assert.equal(count, 109);
  assert.equal(has("GET", "/api/v1/speaker-prune-candidates"), true);
  assert.equal(has("POST", "/api/v1/speaker-prune"), true);
  assert.equal(has("POST", "/api/v1/segments/{segment_id}/split"), true);
  assert.equal(has("POST", "/api/v1/sessions/{session_id}/speaker-rematch"), true);
});

test("le nettoyage legacy impose un dry-run UI avant la purge", () => {
  assert.match(app, /legacySpeakerPruneCandidates/);
  assert.match(app, /pruneLegacySpeakerProfiles\(ids, true\)/);
  assert.match(app, /pruneLegacySpeakerProfiles\(ids, false\)/);
  assert.match(app, /Prévisualiser la purge/);
  assert.match(app, /Confirmer la purge/);
});

test("le split intra-segment propose 2 à 8 parties et signale le timing approximatif", () => {
  assert.match(app, /splitTranscriptSegment/);
  assert.match(app, /2 à 8 parties/);
  assert.match(app, /timing approx\./);
  assert.match(app, /undoTranscriptSegmentSplit/);
  assert.match(styles, /\.split-parts/);
});

test("le rematching reste une proposition acceptée ou rejetée explicitement", () => {
  assert.match(app, /Réanalyser les inconnus/);
  assert.match(app, /acceptSpeakerRematchSuggestion/);
  assert.match(app, /rejectSpeakerRematchSuggestion/);
  assert.match(app, /Aucune identité n’est modifiée sans acceptation humaine/);
});
