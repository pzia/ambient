#!/bin/bash
set -euo pipefail
umask 077
cd "${XDG_DATA_HOME:-$HOME/.local/share}/ambient/models"
test -x crispasr
curl --proto '=https' --proto-redir '=https' -fLS https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-large-v3-turbo-q5_0.bin -o turbo.new
echo '394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2  turbo.new' | sha256sum -c
mv turbo.new turbo.bin
