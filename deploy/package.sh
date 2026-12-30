#!/bin/bash
set -euo pipefail
test -s frontend/dist/index.html
# Génère le SBOM CycloneDX
python3 deploy/generate_sbom.py . sbom.cdx.json
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --exclude=__pycache__ --exclude='*.pyc' -czf ambient-linux-x86_64.tar.gz ambient deploy gnome-extension contracts frontend/dist frontend/package-lock.json pyproject.toml uv.lock LICENSE README.md docs sbom.cdx.json
sha256sum ambient-linux-x86_64.tar.gz > ambient-linux-x86_64.tar.gz.sha256
