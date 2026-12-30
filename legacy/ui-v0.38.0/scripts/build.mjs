import fs from "node:fs";
import path from "node:path";

import { DIST, ROOT, SRC, readJson, runNodeScript, sha256Prefix } from "./lib/project.mjs";

const ASSETS_DIR = path.join(DIST, "assets");
const RUNTIME_MODULES = [
  "api.js",
  "capabilities.js",
  "dialogs.js",
  "formatters.js",
  "state.js",
  "ui-components.js",
  "features/speakers.js",
  "features/search.js",
  "features/status.js",
  "features/admin.js",
  "features/session-documents.js",
  "features/session-processing.js",
  "features/session-batch.js",
  "features/session-transcript.js",
  "features/session-structure.js",
  "generated/ui-meta.js",
];

function fingerprintedName(moduleName, contents) {
  const ext = path.extname(moduleName);
  const base = path.basename(moduleName, ext);
  return `${base}.${sha256Prefix(contents)}${ext}`;
}

function writeFingerprintedModule(moduleName) {
  const contents = fs.readFileSync(path.join(SRC, moduleName));
  const builtName = fingerprintedName(moduleName, contents);
  fs.writeFileSync(path.join(ASSETS_DIR, builtName), contents);
  return builtName;
}

function rewriteAppImports(appText, catalogName, builtModules) {
  let rewritten = appText.replace('from "./generated/api-catalog.js"', `from "./${catalogName}"`);
  for (const [moduleName, builtName] of builtModules) {
    rewritten = rewritten.replace(`from "./${moduleName}"`, `from "./${builtName}"`);
  }
  return rewritten;
}

// Les fichiers générés font partie de l'entrée du build, jamais du code source manuel.
runNodeScript("generate-ui-meta.mjs");
runNodeScript("generate-contracts.mjs");

fs.rmSync(DIST, { recursive: true, force: true });
fs.mkdirSync(ASSETS_DIR, { recursive: true });

const BRAND_SOURCE_DIR = path.join(SRC, "brand");
const BRAND_DIST_DIR = path.join(ASSETS_DIR, "brand");
if (fs.existsSync(BRAND_SOURCE_DIR)) {
  fs.mkdirSync(BRAND_DIST_DIR, { recursive: true });
  for (const name of fs.readdirSync(BRAND_SOURCE_DIR)) {
    fs.copyFileSync(path.join(BRAND_SOURCE_DIR, name), path.join(BRAND_DIST_DIR, name));
  }
}

const catalog = fs.readFileSync(path.join(SRC, "generated", "api-catalog.js"));
const catalogName = fingerprintedName("api-catalog.js", catalog);
fs.writeFileSync(path.join(ASSETS_DIR, catalogName), catalog);

const builtModules = new Map(
  RUNTIME_MODULES.map((moduleName) => [moduleName, writeFingerprintedModule(moduleName)]),
);

const appSource = fs.readFileSync(path.join(SRC, "app.js"), "utf8");
const app = Buffer.from(rewriteAppImports(appSource, catalogName, builtModules));
const css = fs.readFileSync(path.join(SRC, "styles.css"));
const appName = `app.${sha256Prefix(app)}.js`;
const cssName = `styles.${sha256Prefix(css)}.css`;
fs.writeFileSync(path.join(ASSETS_DIR, appName), app);
fs.writeFileSync(path.join(ASSETS_DIR, cssName), css);

let html = fs.readFileSync(path.join(SRC, "index.html"), "utf8");
html = html
  .replace("__APP_ASSET__", `/assets/${appName}`)
  .replace("__STYLE_ASSET__", `/assets/${cssName}`);
fs.writeFileSync(path.join(DIST, "index.html"), html);

const manifest = readJson(path.join(ROOT, "ambient-ui-manifest.template.json"));
const packageJson = readJson(path.join(ROOT, "package.json"));
const openapi = readJson(path.join(ROOT, "contracts", "current", "openapi.json"));
manifest.ui_version = packageJson.version;
manifest.version = packageJson.version;

const contractMajor = Number(String(openapi.info.version).split(".")[0]);
if (contractMajor !== Number(manifest.api.major)) {
  throw new Error(`Major OpenAPI ${contractMajor} incompatible avec manifest ${manifest.api.major}`);
}
fs.writeFileSync(path.join(DIST, "ambient-ui-manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);

const contractSourcePath = path.join(ROOT, "contracts", "current", "source.json");
const contractManifestPath = path.join(ROOT, "contracts", "current", "manifest.json");
const contractSource = fs.existsSync(contractManifestPath)
  ? { source_kind: "contract-release", ...readJson(contractManifestPath) }
  : readJson(contractSourcePath);

const buildInfo = {
  ui_version: packageJson.version,
  api_contract_version: openapi.info.version,
  api_contract_source: contractSource.source_kind || "contract-release",
  contract_workflow_version: "1",
  backend_contract_version: contractSource.backend_version || null,
  contract_source_of_truth: contractSource.source_of_truth || "openapi.yaml",
  assets: [appName, cssName, catalogName, ...builtModules.values()],
};
fs.writeFileSync(path.join(DIST, "build-info.json"), `${JSON.stringify(buildInfo, null, 2)}\n`);

console.log(`Build statique créé dans dist/ (${appName}, ${cssName}, ${catalogName}).`);
