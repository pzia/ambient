#!/bin/bash
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
dest=${XDG_DATA_HOME:-$HOME/.local/share}/ambient/models
mkdir -p "$dest"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
rev=82df8aaa266baacd80f54f80459028dd24e55b31
if [[ $# == 0 ]]; then
 git clone --filter=blob:none --no-checkout https://github.com/dkaraush/tinyasr "$work"
 git -C "$work" checkout "$rev" -- Cargo.toml src include models/fr-de.tzf.gz models/silero_vad.onnx.gz LICENSE
 cd "$work"
else
 cd "$1"
 test "$(git rev-parse HEAD)" = "$rev"
 git diff --quiet HEAD
fi
# Revision with no external crates. A new dependency must update the lock.
cp "$here/Tiny.lock" Cargo.lock
cargo build --frozen --release --features c-api
cc -Iinclude "$here/tiny.c" target/release/libtinyasr.a -lm -ldl -pthread -o "$dest/tiny.new"
for file in fr-de.tzf silero_vad.onnx; do
 gzip -dc "models/$file.gz" >"$dest/$file.new"
done
(
 cd "$dest"
 sha256sum --check <<'HASHES'
18d414e8063fc51930fde88790432d1072043f8a23962c494371471d3cdbb4dc  fr-de.tzf.new
f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31  silero_vad.onnx.new
HASHES
)
for file in fr-de.tzf silero_vad.onnx; do
 mv "$dest/$file.new" "$dest/$file"
done
cp LICENSE "$dest/LICENSE.tiny"
mv "$dest/tiny.new" "$dest/tiny"
cd "$dest"
sha256sum tiny > tiny.sha256.new
mv tiny.sha256.new tiny.sha256
sha256sum tiny fr-de.tzf silero_vad.onnx
