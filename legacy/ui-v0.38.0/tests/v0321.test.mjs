import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => fs.readFileSync(path.join(root, rel), "utf8");
const app = read("src/app.js");
const processing = read("src/features/session-processing.js");

test("v0.32.1 câble le binding des sauts audio du transcript depuis la feature processing", () => {
  assert.equal(JSON.parse(read("package.json")).version, "0.38.0");
  assert.match(processing, /return \{[\s\S]*bindTranscriptAudioJumps,[\s\S]*\};/);
  assert.match(app, /const \{[\s\S]*bindSessionProcessing,[\s\S]*bindTranscriptAudioJumps,[\s\S]*\} = createSessionProcessingFeature\(/);
  assert.match(app, /onRowsAppended: root => bindTranscriptAudioJumps\(id, root\)/);
  assert.match(app, /\n  bindTranscriptAudioJumps\(id\);/);
});
