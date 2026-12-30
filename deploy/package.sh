#!/bin/bash
set -euo pipefail
test -s frontend/dist/index.html
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --exclude=__pycache__ --exclude='*.pyc' -czf ambient-linux-x86_64.tar.gz ambient deploy contracts frontend/dist frontend/package-lock.json pyproject.toml uv.lock LICENSE README.md docs
sha256sum ambient-linux-x86_64.tar.gz > ambient-linux-x86_64.tar.gz.sha256
