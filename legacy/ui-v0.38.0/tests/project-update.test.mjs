import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const pkg = JSON.parse(fs.readFileSync(path.join(root, "package.json"), "utf8"));
const updater = fs.readFileSync(path.join(root, "scripts", "update_project.py"), "utf8");

test("le projet expose une commande de mise à jour complète", () => {
  assert.equal(pkg.scripts["update:project"], "python3 scripts/update_project.py");
  assert.equal(pkg.scripts["package:project"], "python3 scripts/package_project.py");
});

test("l'updater valide/build avant de basculer le contenu du projet", () => {
  const check = updater.indexOf('["npm", "run", "check"]');
  const swap = updater.indexOf("swap_contents(staged_root, backup)");
  assert.ok(check >= 0, "npm run check absent");
  assert.ok(swap > check, "la bascule doit avoir lieu après check/build");
  assert.doesNotMatch(updater, /ROOT\.replace\(/, "le répertoire racine ne doit plus être remplacé");
});

test("l'updater prévoit le rollback et le déploiement de release", () => {
  assert.match(updater, /install_ui_release\.py/);
  assert.match(updater, /rollback_contents\(backup, swapped_names\)/);
  assert.match(updater, /--reuse-existing/);
});

test("les scripts Python d'upgrade exposent une aide valide", () => {
  execFileSync("python3", [path.join(root, "scripts", "update_project.py"), "--help"], { stdio: "pipe" });
  execFileSync("python3", [path.join(root, "scripts", "package_project.py"), "--help"], { stdio: "pipe" });
});
