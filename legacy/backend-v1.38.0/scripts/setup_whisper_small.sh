#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: setup_whisper_small.sh [--copy-turbo-hot] [--bench AUDIO.wav] [--reference REF.txt] [--all]

Installe Whisper small à côté du turbo, sous storage.hot_root, sans remplacer le
backend actif. Ajoute les profils speech.models.whisper-turbo / whisper-small.
EOF
}

COPY_TURBO=0
BENCH=""
REFERENCE=""
ALL=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --copy-turbo-hot) COPY_TURBO=1; shift ;;
    --bench) BENCH="${2:?audio manquant}"; shift 2 ;;
    --reference) REFERENCE="${2:?référence manquante}"; shift 2 ;;
    --all) ALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Argument inconnu: $1" >&2; usage; exit 2 ;;
  esac
done

CONFIG="$(ambient-transcriber config-path)"
STATUS_JSON="$(ambient-transcriber storage-status)"
HOT_ROOT="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["hot_root"])' <<<"$STATUS_JSON")"
SMALL_DIR="$HOT_ROOT/models/whisper/small"
TURBO_HOT="$HOT_ROOT/models/whisper/large-v3-turbo"

echo "Config   : $CONFIG"
echo "Hot root : $HOT_ROOT"

echo "== Runtime faster-whisper =="
ambient-transcriber stt-whisper-install

echo "== Téléchargement small =="
ambient-transcriber stt-whisper-model-install small --output-dir "$SMALL_DIR"

CURRENT_TURBO="$(python3 - "$CONFIG" <<'PY'
import sys,tomllib
with open(sys.argv[1],'rb') as f: c=tomllib.load(f)
print(c.get('speech',{}).get('local_whisper',{}).get('model',''))
PY
)"

if [[ "$COPY_TURBO" == 1 && -d "$CURRENT_TURBO" && "$CURRENT_TURBO" != "$TURBO_HOT" ]]; then
  echo "== Copie turbo vers SSD =="
  mkdir -p "$(dirname "$TURBO_HOT")"
  rm -rf "$TURBO_HOT.tmp"
  cp -a "$CURRENT_TURBO" "$TURBO_HOT.tmp"
  mv "$TURBO_HOT.tmp" "$TURBO_HOT"
  CURRENT_TURBO="$TURBO_HOT"
fi

if [[ ! -d "$CURRENT_TURBO" ]]; then
  echo "ATTENTION: modèle turbo courant introuvable: $CURRENT_TURBO" >&2
fi

BACKUP="$CONFIG.bak-models-$(date +%Y%m%d-%H%M%S)"
cp -a "$CONFIG" "$BACKUP"

python3 - "$CONFIG" "$CURRENT_TURBO" "$SMALL_DIR" "$COPY_TURBO" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1]); turbo=sys.argv[2]; small=sys.argv[3]; update_active=sys.argv[4]=='1'
lines=p.read_text(encoding='utf-8').splitlines()

def bounds(lines, name):
    start=next((i for i,l in enumerate(lines) if l.strip()==f'[{name}]'),None)
    if start is None: return None,None
    end=next((i for i in range(start+1,len(lines)) if lines[i].strip().startswith('[') and lines[i].strip().endswith(']')),len(lines))
    return start,end

def remove_section(lines, name):
    start,end=bounds(lines,name)
    return lines if start is None else lines[:start]+lines[end:]

def set_key(lines, section, key, value):
    start,end=bounds(lines,section)
    if start is None:
        if lines and lines[-1].strip(): lines.append('')
        lines += [f'[{section}]', f'{key} = "{value}"']
        return lines
    for i in range(start+1,end):
        st=lines[i].strip()
        if st.startswith(key+' ') or st.startswith(key+'='):
            lines[i]=f'{key} = "{value}"'; return lines
    lines.insert(end,f'{key} = "{value}"'); return lines

if update_active and turbo:
    lines=set_key(lines,'speech.local_whisper','model',turbo)
for sec in ('speech.models.whisper-turbo','speech.models.whisper-small'):
    lines=remove_section(lines,sec)
while lines and not lines[-1].strip(): lines.pop()
lines += ['', '[speech.models.whisper-turbo]', 'backend = "local_whisper"', f'model = "{turbo}"', '',
          '[speech.models.whisper-small]', 'backend = "local_whisper"', f'model = "{small}"', '']
p.write_text('\n'.join(lines),encoding='utf-8')
PY

echo "Backup   : $BACKUP"
echo "== Cibles configurées =="
ambient-transcriber stt-comparison-targets

DAEMON_WAS_ACTIVE=0
if systemctl --user is-active --quiet ambient-transcriber.service; then DAEMON_WAS_ACTIVE=1; fi

if [[ -n "$BENCH" ]]; then
  OUT="/tmp/ambient-stt-bench-$(date +%Y%m%d-%H%M%S).json"
  args=(stt-compare "$BENCH" --warmup --runs 2 --output "$OUT")
  if [[ "$ALL" != 1 ]]; then
    args+=(--target whisper-turbo --target whisper-small)
  fi
  if [[ -n "$REFERENCE" ]]; then args+=(--reference "$REFERENCE"); fi
  echo "== Benchmark isolé (daemon arrêté pour ne pas fausser le CPU) =="
  systemctl --user stop ambient-transcriber.service || true
  trap 'if [[ "$DAEMON_WAS_ACTIVE" == 1 ]]; then systemctl --user restart ambient-transcriber.service; fi' EXIT
  ambient-transcriber "${args[@]}"
  echo "Résultat: $OUT"
  if [[ "$DAEMON_WAS_ACTIVE" == 1 ]]; then systemctl --user restart ambient-transcriber.service; fi
  trap - EXIT
elif [[ "$DAEMON_WAS_ACTIVE" == 1 ]]; then
  # Recharge notamment le nouveau chemin turbo SSD lorsque --copy-turbo-hot est utilisé.
  systemctl --user restart ambient-transcriber.service
fi

echo "== Statut STT =="
ambient-transcriber stt-status || true
