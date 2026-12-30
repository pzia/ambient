import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { ROOT, sha256Prefix } from "../scripts/lib/project.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

test("les helpers Node utilisent la racine canonique et un hash déterministe", () => {
  assert.equal(ROOT, root);
  assert.equal(sha256Prefix(Buffer.from("ambient")), "31d18c0def");
});

test("l'extraction ZIP Python partagée rejette une traversée de chemin", () => {
  const script = `
import sys, tempfile, zipfile
from pathlib import Path
sys.path.insert(0, ${JSON.stringify(path.join(root, "scripts"))})
from project_utils import safe_extract_zip

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    archive = base / "bad.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../escape.txt", "nope")
    try:
        safe_extract_zip(archive, base / "out")
    except SystemExit as exc:
        if exc.code != 2:
            raise
    else:
        raise AssertionError("archive dangereuse acceptée")
`;
  execFileSync("python3", ["-c", script], { cwd: root, stdio: "pipe" });
});
