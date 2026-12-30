import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { nearestSessionSplitBoundaryIndex } from "../src/features/session-structure.js";

const source = fs.readFileSync(new URL("../src/features/session-structure.js", import.meta.url), "utf8");
const backlog = fs.readFileSync(new URL("../BACKLOG.md", import.meta.url), "utf8");

test("v0.38.0 accélère le choix temporel du split sans changer le payload backend", () => {
  assert.match(source, /session-split-range/);
  assert.match(source, /session-split-clock/);
  assert.match(source, /data-delta-ms="-900000"/);
  assert.match(source, /data-delta-ms="900000"/);
  assert.match(source, /split-boundary-nearby/);
  assert.match(source, /before_segment_id: beforeSegmentId/);
  assert.match(source, /dry_run: true/);
  assert.match(source, /dry_run: false/);
});

test("la recherche de frontière la plus proche fonctionne sur une longue session", () => {
  const boundaries = [10_000, 60_000, 120_000, 3_600_000].map((started_at_ms, index) => ({ id: index + 1, started_at_ms }));
  assert.equal(nearestSessionSplitBoundaryIndex(boundaries, 0), 0);
  assert.equal(nearestSessionSplitBoundaryIndex(boundaries, 55_000), 1);
  assert.equal(nearestSessionSplitBoundaryIndex(boundaries, 90_000), 1); // égalité => frontière précédente
  assert.equal(nearestSessionSplitBoundaryIndex(boundaries, 3_500_000), 3);
  assert.equal(nearestSessionSplitBoundaryIndex([], 10_000), -1);
});

test("le backlog formalise les deux évolutions backend demandées", () => {
  assert.match(backlog, /ne pas le relancer automatiquement avant une plage de nuit/i);
  assert.match(backlog, /manual_stop_until_unrestricted/);
  assert.match(backlog, /réutiliser\/découper la retranscription batch existante/i);
  assert.match(backlog, /apparaissent batchées sans nouveau calcul STT/i);
});
