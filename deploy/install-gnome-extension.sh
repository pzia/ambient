#!/bin/bash
# Installe l'extension GNOME Shell Ambient
set -euo pipefail

EXT_DIR="$HOME/.local/share/gnome-shell/extensions"
EXT_NAME="ambient-applet@ambient"
SRC_DIR="$(dirname "$0")/../gnome-extension/$EXT_NAME"

mkdir -p "$EXT_DIR"

# Sauvegarder l'ancienne version si elle existe
if [[ -d "$EXT_DIR/$EXT_NAME" ]]; then
    mv "$EXT_DIR/$EXT_NAME" "$EXT_DIR/$EXT_NAME.bak.$(date +%s)"
fi

# Copier la nouvelle version
cp -r "$SRC_DIR" "$EXT_DIR/$EXT_NAME"

# Activer l'extension
gnome-extensions enable "$EXT_NAME" 2>/dev/null || true

echo "Extension $EXT_NAME installée dans $EXT_DIR/$EXT_NAME"
echo "Active avec: gnome-extensions enable $EXT_NAME"
echo "Sous Wayland, déconnecte/reconnecte ta session pour recharger GNOME Shell."
