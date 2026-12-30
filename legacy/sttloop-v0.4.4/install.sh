#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
command -v python3 >/dev/null || { echo "python3 manquant" >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo "ffmpeg manquant: sudo apt install ffmpeg" >&2; exit 1; }
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/pip install -e '.[vosk]'
[ -f .env ] || cp .env.example .env
cat <<'TXT'
Installation terminée.
1) Editez .env (provider Albert par défaut) ou copiez .env.voxtral.example vers .env.
2) Renseignez la clé API + STTLOOP_AUDIO_ROOT.
3) Vérifiez: .venv/bin/sttloop doctor && .venv/bin/sttloop quota
4) Cron-friendly: .venv/bin/sttloop run --max-minutes 110 --teacher-count 500
5) UI humaine:   .venv/bin/sttloop review
TXT
