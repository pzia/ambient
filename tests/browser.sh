#!/bin/bash
set -eu
export XDG_DATA_HOME=$(mktemp -d)
.venv/bin/python -m ambient setup
export TEST_TOKEN=$(cat "$XDG_DATA_HOME/ambient/hot/token")
.venv/bin/python -m ambient api &
pid=$!
trap 'kill "$pid" || true' EXIT
cd frontend
node_modules/.bin/playwright test editor.spec.ts --reporter=line
cd ..
.venv/bin/python tests/mcp_stdio.py
