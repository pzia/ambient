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
# #254 : copie récursive du paquet Python (sous-paquets comme ambient/routes/),
# en excluant les caches __pycache__ et les .pyc.
tar -C ambient --exclude='__pycache__' --exclude='*.pyc' -cf - . | tar -C "$stage/ambient" -xf -
cp deploy/*.sh deploy/*.py deploy/Tiny.lock deploy/tiny.c "$stage/deploy/"
cp -r gnome-extension LICENSE contracts pyproject.toml uv.lock "$stage/"
cp -r frontend/dist "$stage/frontend/"
cd "$stage"
uv sync --frozen --no-dev --no-install-project
.venv/bin/python -m ambient setup
cat > "$stage/launcher" <<'LAUNCH'
#!/bin/bash
set -eu
here="$(dirname "$(readlink -f "$0")")"
export PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}"
exec "$here/.venv/bin/python" -s -P -m ambient "$@"
LAUNCH
chmod 700 launcher
sync -f "$stage"
ln -s "$stage" "$base/current"
fi
test "$(readlink "$base/current")" = "$stage"
test -x "$stage/launcher"
ln -sfn "$base/current/launcher" "$bin/ambient"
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
# #107 : durcissement systemd fichiers / réseau / noyau (budget global #92,
# essais natifs sur poste cible #89).
ProtectSystem=full
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
RestrictNamespaces=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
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
if [[ ${1:-} != --no-services ]]; then
 systemctl --user daemon-reload
 systemctl --user enable --now ambient-api ambient-core
fi
sync -f "$units"
sync -f "$bin"
sync -f "$base"
unlink "$pending"
if ! bash "$stage/deploy/install-gnome-extension.sh"; then
 echo "Ambient installé. Extension facultative à installer séparément." >&2
fi
