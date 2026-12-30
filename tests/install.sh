#!/bin/bash
set -eu
export HOME=$(mktemp -d)
export XDG_DATA_HOME=$HOME/data XDG_CONFIG_HOME=$HOME/config
deploy/install.sh --no-services
export PATH="$HOME/.local/bin:$PATH"
ambient version
ambient doctor --json
ambient backup "$HOME/manual.zip"
XDG_DATA_HOME=$HOME/restored ambient restore "$HOME/manual.zip"
XDG_DATA_HOME=$HOME/restored ambient doctor --deep

# Interrupt real installation at dependency setup, publication and activation.
mkdir "$HOME/shims"
export REAL_UV=$(command -v uv)
cat >"$HOME/shims/uv" <<'SH'
#!/bin/bash
if [[ $FAIL == uv ]]; then exit 75; fi
exec "$REAL_UV" "$@"
SH
for cmd in ln systemctl; do
cat >"$HOME/shims/$cmd" <<'SH'
#!/bin/bash
if [[ $0 == */systemctl ]]; then
  [[ $FAIL != "$2" ]]
  exit
fi
if [[ $FAIL == launcher && $1 == -sfn ]] || [[ $FAIL == unit && $2 == */ambient-core.service ]]; then exit 75; fi
exec /usr/bin/ln "$@"
SH
done
chmod +x "$HOME"/shims/*
export PATH="$HOME/shims:$PATH"
export XDG_DATA_HOME=$HOME/retry XDG_CONFIG_HOME=$HOME/retry-conf
unlink "$HOME/.local/bin/ambient"
for fault in uv launcher unit daemon-reload enable; do
 if FAIL=$fault deploy/install.sh; then exit 1; fi
 test -f "$XDG_DATA_HOME/ambient/.installing"
done
FAIL=none deploy/install.sh
test ! -e "$XDG_DATA_HOME/ambient/.installing"
ambient version
