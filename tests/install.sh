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
