#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
base=${XDG_DATA_HOME:-$HOME/.local/share}/ambient
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
bin=$HOME/.local/bin
test -s frontend/dist/index.html
mkdir -p "$base/releases" "$bin" "$units"
if [[ -e "$bin/ambient" && $(readlink "$bin/ambient" || true) != "$base/current/launcher" ]]; then echo "Commande déjà présente"; exit 1; fi
if [[ -e "$base/current" ]]; then echo "Déjà installé. Utiliser ambient update"; exit 0; fi
for unit in "$units/ambient-api.service" "$units/ambient-core.service"; do
 if [[ -e "$unit" || -L "$unit" ]]; then echo "Unité déjà présente : $unit"; exit 1; fi
done
stage=$(mktemp -d "$base/releases/alpha.XXXXXXXX")
mkdir "$stage/frontend"
mkdir "$stage/ambient" "$stage/deploy"
cp ambient/*.py ambient/LICENSE.vad "$stage/ambient/"
cp deploy/*.sh deploy/*.py deploy/tiny.c "$stage/deploy/"
cp -r contracts pyproject.toml uv.lock "$stage/"
cp -r frontend/dist "$stage/frontend/"
cd "$stage"
uv sync --frozen --no-dev --no-install-project
.venv/bin/python -m ambient setup
cat > "$stage/launcher" <<'LAUNCH'
#!/bin/bash
set -eu
export PYTHONPATH="$(dirname "$(readlink -f "$0")")"
exec "$PYTHONPATH/.venv/bin/python" -s -P -m ambient "$@"
LAUNCH
chmod 700 launcher
ln -s "$stage" "$base/current"
ln -sfn "$base/current/launcher" "$bin/ambient"
for part in api core; do
cat >"$units/ambient-$part.service" <<UNIT
[Unit]
Description=Ambient $part
After=pipewire-pulse.service
[Service]
ExecStart="$bin/ambient" $part
Environment="XDG_DATA_HOME=$(dirname "$base")"
Restart=on-failure
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
KillMode=mixed
TimeoutStopSec=15
[Install]
WantedBy=default.target
UNIT
done
if [[ ${1:-} != --no-services ]]; then
 systemctl --user daemon-reload
 systemctl --user enable --now ambient-api ambient-core
fi
