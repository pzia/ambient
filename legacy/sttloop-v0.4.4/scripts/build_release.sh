#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
version="$(python3 -c 'from sttloop import __version__; print(__version__)')"
name="albert-vosk-loop-${version}"
rm -rf dist && mkdir -p dist
python3 - "$PWD" "$name" <<'PY'
from pathlib import Path
import sys, zipfile
root=Path(sys.argv[1]); name=sys.argv[2]
out=root/'dist'/f'{name}.zip'
skip_top={'.venv','sttloop-work','audio','dist','.git','build','albert_vosk_loop.egg-info','.pytest_cache'}
with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
    for p in root.rglob('*'):
        rel=p.relative_to(root)
        if not rel.parts or rel.parts[0] in skip_top or '__pycache__' in rel.parts or rel.suffix=='.pyc' or rel.name=='.env' or p.is_dir():
            continue
        z.write(p, Path(name)/rel)
print(out)
PY
sha256sum "dist/${name}.zip" > "dist/${name}.zip.sha256"
echo "dist/${name}.zip"
