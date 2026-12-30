#!/usr/bin/env bash
set -euo pipefail

APPLY=0
HOT_ROOT="$HOME/.local/share/ambient-transcriber/hot"
ARCHIVE_ROOT=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --hot-root) HOT_ROOT="${2:?}"; shift 2 ;;
    --archive-root) ARCHIVE_ROOT="${2:?}"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 --archive-root /media/.../AudioWork [--hot-root PATH] [--apply]"; exit 0 ;;
    *) echo "Argument inconnu: $1" >&2; exit 2 ;;
  esac
done
[[ -n "$ARCHIVE_ROOT" ]] || { echo "--archive-root obligatoire" >&2; exit 2; }

CONFIG="$(ambient-transcriber config-path)"
OLD_STATUS="$(ambient-transcriber storage-status)"
OLD_DB="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["database_path"])' <<<"$OLD_STATUS")"
OLD_EVENT="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["event_log_path"])' <<<"$OLD_STATUS")"
NEW_DB="$HOT_ROOT/transcriber.sqlite3"
NEW_EVENT="$HOT_ROOT/pipewire-events.jsonl"
RET="$ARCHIVE_ROOT/retained-audio"
STAGE="$HOT_ROOT/retained-audio-staging"

echo "DB       : $OLD_DB -> $NEW_DB"
echo "Event log: $OLD_EVENT -> $NEW_EVENT"
echo "Archives : $RET"
echo "Staging  : $STAGE"
if [[ "$APPLY" != 1 ]]; then
  echo "DRY-RUN. Relancer avec --apply."; exit 0
fi

systemctl --user stop ambient-transcriber.service ambient-transcriber-api.service || true
mkdir -p "$HOT_ROOT" "$RET" "$STAGE"
BACKUP="$CONFIG.bak-storage-$(date +%Y%m%d-%H%M%S)"
cp -a "$CONFIG" "$BACKUP"

if [[ "$OLD_DB" != "$NEW_DB" && -f "$OLD_DB" ]]; then
  python3 - "$OLD_DB" <<'PY'
import sqlite3,sys
con=sqlite3.connect(sys.argv[1]); con.execute('PRAGMA wal_checkpoint(TRUNCATE)'); con.close()
PY
  cp -a "$OLD_DB" "$NEW_DB.tmp"
  mv "$NEW_DB.tmp" "$NEW_DB"
fi
if [[ "$OLD_EVENT" != "$NEW_EVENT" && -f "$OLD_EVENT" ]]; then cp -a "$OLD_EVENT" "$NEW_EVENT"; fi

python3 - "$CONFIG" "$HOT_ROOT" "$ARCHIVE_ROOT" "$NEW_DB" "$NEW_EVENT" "$RET" "$STAGE" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1]); vals={
 'data_root':sys.argv[2], 'hot_root':sys.argv[2], 'archive_root':sys.argv[3],
 'database_path':sys.argv[4], 'event_log_path':sys.argv[5],
 'retained_audio_path':sys.argv[6], 'retained_audio_staging_path':sys.argv[7],
 'archive_on_close':'true',
}
lines=p.read_text(encoding='utf-8').splitlines(); start=None
for i,l in enumerate(lines):
    if l.strip()=='[storage]': start=i; break
if start is None:
    if lines and lines[-1].strip(): lines.append('')
    lines.append('[storage]'); start=len(lines)-1
end=next((i for i in range(start+1,len(lines)) if lines[i].strip().startswith('[') and lines[i].strip().endswith(']')),len(lines))
seen=set()
for i in range(start+1,end):
    st=lines[i].strip()
    for k,v in vals.items():
        if st.startswith(k+' ') or st.startswith(k+'='):
            lines[i]=f'{k} = {v}' if k=='archive_on_close' else f'{k} = "{v}"'; seen.add(k)
insert=end
for k,v in vals.items():
    if k not in seen:
        lines.insert(insert,f'{k} = {v}' if k=='archive_on_close' else f'{k} = "{v}"'); insert+=1
p.write_text('\n'.join(lines).rstrip()+'\n',encoding='utf-8')
PY

systemctl --user restart ambient-transcriber.service ambient-transcriber-api.service
echo "Backup: $BACKUP"
ambient-transcriber storage-status
