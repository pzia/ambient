import test from "node:test";
import assert from "node:assert/strict";
import {
  fmtDuration,
  formatBytes,
  formatConfidence,
  originLabel,
  relativeTimestamp,
  statusLabel,
} from "../src/formatters.js";

test("les durées et timestamps restent compacts et lisibles", () => {
  assert.equal(fmtDuration(null), "—");
  assert.equal(fmtDuration(59_000), "59 s");
  assert.equal(fmtDuration(61_000), "1 min 1 s");
  assert.equal(fmtDuration(3_660_000), "1 h 01");
  assert.equal(relativeTimestamp(65_000), "01:05");
  assert.equal(relativeTimestamp(3_665_000), "01:01:05");
});

test("les tailles et scores utilisent les conventions UI existantes", () => {
  assert.equal(formatBytes(-1), "—");
  assert.equal(formatBytes(512), "512 o");
  assert.equal(formatBytes(1536), "1.5 Ko");
  assert.equal(formatBytes(2 * 1024 * 1024), "2.0 Mo");
  assert.equal(formatConfidence(0.876), "88 %");
});

test("les libellés métier connus ont un fallback stable", () => {
  assert.equal(originLabel("live_capture"), "Capture live");
  assert.equal(originLabel("custom"), "custom");
  assert.equal(statusLabel("confirmed"), "Confirmé");
  assert.equal(statusLabel("custom"), "custom");
});
