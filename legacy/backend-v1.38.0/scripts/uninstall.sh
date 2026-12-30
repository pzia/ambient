#!/usr/bin/env bash
set -euo pipefail
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
if command -v systemctl >/dev/null; then
  systemctl --user disable --now ambient-transcriber.service 2>/dev/null || true
  systemctl --user disable --now ambient-transcriber-api.service 2>/dev/null || true
  rm -f "$SYSTEMD_DIR/ambient-transcriber.service" "$SYSTEMD_DIR/ambient-transcriber-api.service"
  systemctl --user daemon-reload 2>/dev/null || true
fi
rm -f "$HOME/.local/bin/ambient-transcriber"
echo "Binaire et unités supprimés. Configuration et données conservées."
