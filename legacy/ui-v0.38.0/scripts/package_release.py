#!/usr/bin/env python3
"""Crée l'archive de release immuable à partir de dist/."""
from __future__ import annotations

import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
RELEASES = ROOT / "releases"


def main() -> None:
    manifest = json.loads((DIST / "ambient-ui-manifest.json").read_text(encoding="utf-8"))
    version = manifest["ui_version"]
    output = RELEASES / f"ambient-transcriber-ui-v{version}.zip"
    output.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(DIST.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(DIST).as_posix())

    print(output)


if __name__ == "__main__":
    main()
