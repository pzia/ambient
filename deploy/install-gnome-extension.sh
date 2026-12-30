#!/bin/bash
set -euo pipefail
exec python3 -I "$(dirname "$0")/gnome_extension.py"
