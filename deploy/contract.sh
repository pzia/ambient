#!/bin/bash
set -eu
python -c 'from ambient.api import app;import json;print(json.dumps(app.openapi(),sort_keys=True,indent=2))' > contracts/openapi.json
cd frontend
node_modules/.bin/openapi-typescript ../contracts/openapi.json -o schema.ts
