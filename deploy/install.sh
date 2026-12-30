#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
base=${XDG_DATA_HOME:-$HOME/.local/share}/ambient
units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
bin=$HOME/.local/bin
test -s frontend/dist/index.html
mkdir -p "$base/releases" "$bin" "$units"
exec 9>"$base/update.lock"
flock -n 9
stage=$base/releases/initial
pending=$base/.installing
if [[ -e "$bin/ambient" || -L "$bin/ambient" ]]; then
 [[ $(readlink "$bin/ambient" || true) == "$base/current/launcher" ]] || { echo "Commande déjà présente"; exit 1; }
fi
if [[ ! -f $pending ]]; then
 if [[ -e "$base/current" || -L "$base/current" ]]; then
   test -x "$bin/ambient" && test -s "$units/ambient-api.service" && test -s "$units/ambient-core.service" || { echo "Installation incomplète sans journal"; exit 1; }
   echo "Déjà installé. Utiliser ambient update"; exit 0
 fi
 for path in "$units/ambient-api.service" "$units/ambient-core.service" "$stage"; do
   if [[ -e "$path" || -L "$path" ]]; then echo "Chemin déjà présent : $path"; exit 1; fi
 done
 touch "$pending"
 sync -f "$base"
fi
if [[ ! -L "$base/current" ]]; then
mkdir -p "$stage"
mkdir -p "$stage/frontend"
mkdir -p "$stage/ambient" "$stage/deploy"
cp ambient/*.py ambient/LICENSE.vad "$stage/ambient/"
cp -r ambient/applet "$stage/ambient/"
cp deploy/*.sh deploy/*.py deploy/Tiny.lock deploy/tiny.c "$stage/deploy/"
cp -r LICENSE contracts pyproject.toml uv.lock "$stage/"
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
# Launcher applet : utilise le Python du venv avec accès aux packages GI système
cat > "$stage/applet-launcher" <<'LAUNCH'
#!/bin/bash
set -eu
RELEASE_DIR="$(dirname "$(readlink -f "$0")")"
export PYTHONPATH="$RELEASE_DIR:/usr/lib/python3/dist-packages"
exec "$RELEASE_DIR/.venv/bin/python" -m ambient.applet "$@"
LAUNCH
chmod 700 applet-launcher
sync -f "$stage"
ln -s "$stage" "$base/current"
fi
test "$(readlink "$base/current")" = "$stage"
test -x "$stage/launcher"
ln -sfn "$base/current/launcher" "$bin/ambient"
ln -sfn "$base/current/applet-launcher" "$bin/ambient-applet"
for part in api core; do
cat >"$stage/ambient-$part.service" <<UNIT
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
unit="$units/ambient-$part.service"
if [[ -e "$unit" || -L "$unit" ]]; then
 test ! -L "$unit" && cmp "$stage/ambient-$part.service" "$unit" || exit 1
else
 temp=$(mktemp "$units/.ambient.XXXXXXXX")
 cp "$stage/ambient-$part.service" "$temp"
 ln "$temp" "$unit"
 unlink "$temp"
fi
done
# Service applet GNOME (non activé par défaut : activation explicite utilisateur)
cat >"$stage/ambient-applet.service" <<UNIT
[Unit]
Description=Ambient applet GNOME
After=ambient-api.service
Requires=ambient-api.service
[Service]
ExecStart="$bin/ambient-applet"
Environment="XDG_DATA_HOME=$(dirname "$base")"
Environment="XDG_RUNTIME_DIR=/run/user/%U"
Environment="WAYLAND_DISPLAY=wayland-0"
Environment="DISPLAY=:0"
Restart=on-failure
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
TimeoutStopSec=15
[Install]
WantedBy=default.target
UNIT
unit="$units/ambient-applet.service"
if [[ -e "$unit" || -L "$unit" ]]; then
 test ! -L "$unit" && cmp "$stage/ambient-applet.service" "$unit" || exit 1
else
 temp=$(mktemp "$units/.ambient.XXXXXXXX")
 cp "$stage/ambient-applet.service" "$temp"
 ln "$temp" "$unit"
 unlink "$temp"
fi
if [[ ${1:-} != --no-services ]]; then
 systemctl --user daemon-reload
 systemctl --user enable --now ambient-api ambient-core
fi
sync -f "$units"
sync -f "$bin"
sync -f "$base"
unlink "$pending"
