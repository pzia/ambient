import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { icon } from "../src/ui-components.js";

const app = fs.readFileSync(new URL("../src/app.js", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");
const pkg = JSON.parse(fs.readFileSync(new URL("../package.json", import.meta.url), "utf8"));

test("v0.26.2 signale les documents batch dans la liste Sessions", () => {
  assert.equal(pkg.version, "0.38.0");
  assert.match(app, /mode === "batch_transcript"/);
  assert.match(app, /latestDocumentForMode\(batchDocuments, "batch_transcript"\)/);
  assert.match(app, /session-resource-link--batch/);
  assert.match(app, />Batch<\/span><strong>/);
  assert.match(app, /tab=documents&document_id=/);
  assert.match(css, /\.session-resource-link--batch/);
});

test("l’icône Batch est explicite et ne retombe pas sur l’icône générique", () => {
  assert.notEqual(icon("batch"), icon("more"));
  assert.match(icon("batch"), /class="ui-icon"/);
});
