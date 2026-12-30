#!/usr/bin/env bash
set -euo pipefail

PROVIDER="main"
MODEL=""
OFFLOAD_AUDIO="45.0"
OFFLOAD_OLDEST="30.0"
RECOVER="10.0"
MAX_OVERFLOW="1"

usage() {
  cat <<'TXT'
Usage: enable_hybrid_stt.sh [options]

Active le routage local -> provider pour les NOUVEAUX jobs quand le backlog monte.
Le modèle distant est détecté depuis speech.provider_model ou un profil
[speech.models.*] provider. Sinon fournir --model.

Options:
  --provider NAME              provider de débordement (défaut: main)
  --model MODEL                modèle STT distant explicite
  --offload-audio SECONDS      backlog audio déclenchant l'offload (45)
  --offload-oldest SECONDS     âge du plus vieux job déclenchant l'offload (30)
  --recover SECONDS            retour au local sous ce backlog audio (10)
  --max-overflow N             appels provider concurrents (1)
TXT
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --provider) PROVIDER="${2:?provider manquant}"; shift 2 ;;
    --model) MODEL="${2:?modèle manquant}"; shift 2 ;;
    --offload-audio) OFFLOAD_AUDIO="${2:?}"; shift 2 ;;
    --offload-oldest) OFFLOAD_OLDEST="${2:?}"; shift 2 ;;
    --recover) RECOVER="${2:?}"; shift 2 ;;
    --max-overflow) MAX_OVERFLOW="${2:?}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Argument inconnu: $1" >&2; usage; exit 2 ;;
  esac
done

CONFIG="$(ambient-transcriber config-path)"

if [[ -z "$MODEL" ]]; then
  MODEL="$(python3 - "$CONFIG" "$PROVIDER" <<'PY'
import sys,tomllib
path, provider = sys.argv[1], sys.argv[2]
with open(path,'rb') as f: cfg=tomllib.load(f)
s=cfg.get('speech',{})
if str(s.get('provider','main')) == provider and str(s.get('provider_model','')).strip():
    print(str(s['provider_model']).strip()); raise SystemExit
for raw in (s.get('models') or {}).values():
    if not isinstance(raw,dict) or str(raw.get('backend','')).lower()!='provider':
        continue
    if str(raw.get('provider') or s.get('provider','main')) == provider and str(raw.get('model','')).strip():
        print(str(raw['model']).strip()); raise SystemExit
if str(s.get('backend','')).lower()=='provider' and str(s.get('provider','main'))==provider:
    print(str(s.get('model','')).strip())
PY
)"
fi

if [[ -z "$MODEL" ]]; then
  echo "ERREUR: aucun modèle STT provider détecté pour '$PROVIDER'." >&2
  echo "Ajoute speech.provider_model / un [speech.models.*] provider, ou relance avec --model MODEL." >&2
  exit 3
fi

BACKUP="$CONFIG.bak-routing-$(date +%Y%m%d-%H%M%S)"
cp -a "$CONFIG" "$BACKUP"

python3 - "$CONFIG" "$PROVIDER" "$MODEL" "$OFFLOAD_AUDIO" "$OFFLOAD_OLDEST" "$RECOVER" "$MAX_OVERFLOW" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1]); provider,model=sys.argv[2],sys.argv[3]
values=[
    'mode = "hybrid"',
    f'overflow_provider = "{provider}"',
    f'overflow_model = "{model}"',
    f'offload_after_audio_seconds = {float(sys.argv[4])}',
    f'offload_after_oldest_seconds = {float(sys.argv[5])}',
    f'recover_below_audio_seconds = {float(sys.argv[6])}',
    f'max_overflow_concurrency = {max(1,int(sys.argv[7]))}',
]
lines=p.read_text(encoding='utf-8').splitlines(); name='speech.routing'; start=None
for i,l in enumerate(lines):
    if l.strip()==f'[{name}]': start=i; break
if start is not None:
    end=next((i for i in range(start+1,len(lines)) if lines[i].strip().startswith('[') and lines[i].strip().endswith(']')),len(lines))
    lines=lines[:start]+lines[end:]
while lines and not lines[-1].strip(): lines.pop()
lines += ['', f'[{name}]', *values, '']
p.write_text('\n'.join(lines),encoding='utf-8')
PY

systemctl --user restart ambient-transcriber.service ambient-transcriber-api.service
printf 'Backup: %s\nProvider overflow: %s / %s\n' "$BACKUP" "$PROVIDER" "$MODEL"
ambient-transcriber stt-routing-status
