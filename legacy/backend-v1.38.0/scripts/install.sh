#!/usr/bin/env bash
set -euo pipefail

ENABLE_SERVICE=0
ENABLE_API=0
INSTALL_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/ambient-transcriber"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --enable-service) ENABLE_SERVICE=1 ;;
    --enable-api) ENABLE_API=1 ;;
    --install-root) INSTALL_ROOT="$2"; shift ;;
    -h|--help)
      cat <<HELP
Usage: $0 [--enable-service] [--enable-api] [--install-root PATH]

Installe la release dans l'espace utilisateur. Les unités systemd ont des noms
stables: ambient-transcriber.service et ambient-transcriber-api.service.
HELP
      exit 0 ;;
    *) echo "Option inconnue: $1" >&2; exit 2 ;;
  esac
  shift
done

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(tr -d '[:space:]' < "$PROJECT_ROOT/VERSION")"
RELEASES="$INSTALL_ROOT/releases"
RELEASE_DIR="$RELEASES/$VERSION"
STAGING="$RELEASES/.$VERSION.staging-$$"
BIN_DIR="$HOME/.local/bin"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/ambient-transcriber"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

for cmd in python3 ffmpeg ffprobe pactl pw-dump; do
  command -v "$cmd" >/dev/null || { echo "$cmd est requis" >&2; exit 1; }
done
python3 - <<'PY'
import sys
if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 minimum requis")
PY

mkdir -p "$RELEASES" "$BIN_DIR" "$CONFIG_DIR" "$SYSTEMD_DIR" "$INSTALL_ROOT/data"
VENV_DIR="$INSTALL_ROOT/venv"
VENV_PY="$VENV_DIR/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  if ! python3 -m venv "$VENV_DIR"; then
    echo "Impossible de créer le venv Ambient. Sous Ubuntu/Debian: sudo apt install python3-venv" >&2
    exit 1
  fi
fi
"$VENV_PY" -m pip --version >/dev/null || { echo "pip indisponible dans $VENV_DIR" >&2; exit 1; }
rm -rf "$STAGING"
cp -a "$PROJECT_ROOT" "$STAGING"
find "$STAGING" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
python3 -m compileall -q "$STAGING/src"
PYTHONPATH="$STAGING/src" python3 -m ambient_transcriber --version >/dev/null
PYTHONPATH="$STAGING/src" python3 -m unittest discover -s "$STAGING/tests" -q

rm -rf "$RELEASE_DIR"
mv "$STAGING" "$RELEASE_DIR"

if [[ -f "$CONFIG_DIR/config.toml" ]] && ! grep -Eq '^\[providers\.' "$CONFIG_DIR/config.toml"; then
  BACKUP="$CONFIG_DIR/config.legacy.toml"
  cp -a "$CONFIG_DIR/config.toml" "$BACKUP"
  echo "Ancienne configuration sauvegardée dans $BACKUP"
  install -m 600 "$RELEASE_DIR/config/config.example.toml" "$CONFIG_DIR/config.toml"
elif [[ ! -f "$CONFIG_DIR/config.toml" ]]; then
  install -m 600 "$RELEASE_DIR/config/config.example.toml" "$CONFIG_DIR/config.toml"
fi
# Nettoyer d'anciennes unités versionnées si une pré-release en avait posé.
find "$SYSTEMD_DIR" -maxdepth 1 -type f -name 'ambient-transcriber-v*.service' -delete 2>/dev/null || true
install -m 644 "$RELEASE_DIR/systemd/ambient-transcriber.service" "$SYSTEMD_DIR/ambient-transcriber.service"
install -m 644 "$RELEASE_DIR/systemd/ambient-transcriber-api.service" "$SYSTEMD_DIR/ambient-transcriber-api.service"

cat > "$BIN_DIR/ambient-transcriber.new" <<WRAP
#!/usr/bin/env bash
set -euo pipefail
ROOT='$INSTALL_ROOT'
export PYTHONPATH="\$ROOT/current/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec '$INSTALL_ROOT/venv/bin/python' -m ambient_transcriber "\$@"
WRAP
chmod 755 "$BIN_DIR/ambient-transcriber.new"
mv -f "$BIN_DIR/ambient-transcriber.new" "$BIN_DIR/ambient-transcriber"

ln -sfn "releases/$VERSION" "$INSTALL_ROOT/.current.new"
mv -Tf "$INSTALL_ROOT/.current.new" "$INSTALL_ROOT/current"
"$BIN_DIR/ambient-transcriber" db-init >/dev/null
"$BIN_DIR/ambient-transcriber" --version

PROFILE="$HOME/.profile"
PATH_LINE='export PATH="$HOME/.local/bin:$PATH"'
if ! grep -Fq '.local/bin' "$PROFILE" 2>/dev/null; then
  printf '\n# Ambient Transcriber\n%s\n' "$PATH_LINE" >> "$PROFILE"
fi

if command -v systemctl >/dev/null; then
  systemctl --user daemon-reload 2>/dev/null || true
  [[ "$ENABLE_SERVICE" == 1 ]] && systemctl --user enable --now ambient-transcriber.service
  [[ "$ENABLE_API" == 1 ]] && systemctl --user enable --now ambient-transcriber-api.service
fi

cat <<DONE
Installation Ambient Transcriber $VERSION terminée.

Commande      : $BIN_DIR/ambient-transcriber
Configuration : $CONFIG_DIR/config.toml
Secrets       : $CONFIG_DIR/secrets.env
Données       : $INSTALL_ROOT/data
Service       : ambient-transcriber.service

Le daemon n'est pas activé par défaut.
Étapes recommandées :
  1. éditer $CONFIG_DIR/config.toml (base_url + modèle STT)
  2. ambient-transcriber configure-key
  3. ambient-transcriber provider-status
  4. ambient-transcriber enable
  5. ambient-transcriber status

Dans ce shell, si nécessaire :
  export PATH="\$HOME/.local/bin:\$PATH"
DONE
