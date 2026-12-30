import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const app = fs.readFileSync(new URL("../src/app.js", import.meta.url), "utf8");
const build = fs.readFileSync(new URL("../scripts/build.mjs", import.meta.url), "utf8");
const features = ["speakers", "search", "status", "admin", "session-documents", "session-processing", "session-batch", "session-transcript", "session-structure"];

test("app.js délègue les domaines à des feature factories", () => {
  for (const name of features) {
    assert.match(app, new RegExp(`from \\\"\\./features/${name}\\.js\\\"`));
    const source = fs.readFileSync(new URL(`../src/features/${name}.js`, import.meta.url), "utf8");
    const factory = name.split("-").map(part => part[0].toUpperCase() + part.slice(1)).join("");
    assert.match(source, new RegExp(`export function create${factory}Feature\\(`));
  }
});

test("app.js reste sous la barre des 1500 lignes après extraction", () => {
  assert.ok(app.split("\n").length < 1500);
});

test("le build fingerprint les modules de feature", () => {
  for (const name of features) assert.match(build, new RegExp(`features/${name}\\.js`));
});

test("les features hors Administration ne construisent pas de fetch direct", () => {
  for (const name of ["speakers", "search", "status", "session-documents", "session-processing", "session-batch", "session-transcript", "session-structure"]) {
    const source = fs.readFileSync(new URL(`../src/features/${name}.js`, import.meta.url), "utf8");
    assert.doesNotMatch(source, /\bfetch\s*\(/);
  }
});
