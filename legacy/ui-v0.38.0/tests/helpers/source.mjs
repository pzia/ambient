import fs from "node:fs";

const ROOT = new URL("../../", import.meta.url);
const RUNTIME_SOURCES = [
  "src/app.js",
  "src/features/speakers.js",
  "src/features/search.js",
  "src/features/status.js",
  "src/features/admin.js",
  "src/features/session-documents.js",
  "src/features/session-processing.js",
  "src/features/session-batch.js",
  "src/features/session-transcript.js",
];

/**
 * Source runtime logique de l'UI, utilisée par les tests de régression textuels.
 * Les anciens tests ciblaient app.js seul ; ce helper suit désormais le découpage
 * modulaire sans réintroduire de dépendance à l'organisation physique des vues.
 */
export function readUiRuntimeSource() {
  return RUNTIME_SOURCES
    .map((relativePath) => fs.readFileSync(new URL(relativePath, ROOT), "utf8"))
    .join("\n");
}
