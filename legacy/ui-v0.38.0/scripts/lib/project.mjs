import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

/** Chemins canoniques du projet, dérivés de l'emplacement de ce module. */
export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
export const SRC = path.join(ROOT, "src");
export const DIST = path.join(ROOT, "dist");
export const GENERATED = path.join(SRC, "generated");

export function readJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

export function sha256Prefix(contents, length = 10) {
  return crypto.createHash("sha256").update(contents).digest("hex").slice(0, length);
}

export function runNodeScript(scriptName) {
  execFileSync(process.execPath, [path.join(ROOT, "scripts", scriptName)], { stdio: "inherit" });
}
