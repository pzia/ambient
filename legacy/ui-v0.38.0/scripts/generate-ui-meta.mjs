import fs from "node:fs";
import path from "node:path";

import { GENERATED, ROOT, readJson } from "./lib/project.mjs";

const pkg = readJson(path.join(ROOT, "package.json"));
const manifest = readJson(path.join(ROOT, "ambient-ui-manifest.template.json"));

if (!pkg.version) throw new Error("package.json sans version");
if (Number(manifest.api?.major) !== 1 || !manifest.api?.minimum) {
  throw new Error("Manifest UI incomplet: api.major/api.minimum requis");
}

const meta = {
  version: pkg.version,
  apiMajor: Number(manifest.api.major),
  apiMinimum: String(manifest.api.minimum),
};

fs.mkdirSync(GENERATED, { recursive: true });
fs.writeFileSync(
  path.join(GENERATED, "ui-meta.js"),
  `/** AUTO-GÉNÉRÉ depuis package.json + ambient-ui-manifest.template.json. Ne pas éditer. */\nexport const UI_META = Object.freeze(${JSON.stringify(meta, null, 2)});\n`,
);

console.log(`Métadonnées UI générées: v${meta.version}, API >= ${meta.apiMinimum}.`);
