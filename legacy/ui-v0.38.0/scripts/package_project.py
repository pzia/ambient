#!/usr/bin/env python3
"""Crée le ZIP projet destiné à `npm run update:project`."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent.parent
EXCLUDED_TOP = {".git", "node_modules", "packages", "local"}
EXCLUDED_NAMES = {".DS_Store", "__pycache__", ".env", ".env.local"}


def included_project_files():
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT)
        if rel.parts and rel.parts[0] in EXCLUDED_TOP:
            continue
        if any(part in EXCLUDED_NAMES for part in rel.parts):
            continue
        if path.suffix == ".pyc" or path.is_symlink() or not path.is_file():
            continue
        yield path, rel


def main() -> None:
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    version = package["version"]
    default_output = ROOT / "packages" / f"ambient-transcriber-ui-v{version}-project.zip"

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=default_output)
    args = parser.parse_args()

    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    root_name = f"ambient-transcriber-ui-v{version}"

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path, rel in included_project_files():
            archive.write(path, (Path(root_name) / rel).as_posix())

    print(output)


if __name__ == "__main__":
    main()
