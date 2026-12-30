import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const manifest = JSON.parse(fs.readFileSync(path.join(root, "ambient-ui-manifest.template.json"), "utf8"));

test("aucune dépendance npm tierce n'est nécessaire", () => {
  assert.equal(pkg.dependencies, undefined);
  assert.equal(pkg.devDependencies, undefined);
});

test("le manifest UI respecte le schéma de handoff", () => {
  assert.equal(manifest.schema_version, 1);
  assert.equal(manifest.name, "ambient-transcriber-ui");
  assert.equal(manifest.api.major, 1);
  assert.equal(manifest.entrypoint, "index.html");
});


test("le ZIP projet exclut les secrets et données locales", () => {
  const packager = fs.readFileSync(path.join(root, "scripts/package_project.py"), "utf8");
  assert.match(packager, /"local"/);
  assert.match(packager, /"\.env"/);
  assert.match(packager, /"\.env\.local"/);
});
