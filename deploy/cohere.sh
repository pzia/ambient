#!/bin/bash
set -euo pipefail
umask 077
dest=${XDG_DATA_HOME:-$HOME/.local/share}/ambient/models
mkdir -p "$dest"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
fetch(){
 curl --proto '=https' --proto-redir '=https' -fLS "$1" -o "$2"
 echo "$3  $2" | sha256sum -c
}
fetch https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.61/crispasr-linux-x86_64.tar.gz runtime.tar.gz f1ada06d9b60820d5367df9b1b4f53aca3197000c2228821a9faa93cc8de474b
tar xf runtime.tar.gz
cp -r crispasr-linux-x86_64/. "$dest/"
fetch https://huggingface.co/cstr/cohere-transcribe-2.0-nano-GGUF/resolve/e6ea048e799a67d0d41085ccb48d72f34a6aaecb/cohere-transcribe-2-nano-q4_k.gguf nano.gguf 8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6
mv nano.gguf "$dest/"
if [[ ${1:-} == --2b ]]; then
 fetch https://huggingface.co/cstr/cohere-transcribe-2.0-GGUF/resolve/22225efed010d41d55c7b6e188111088fab07be4/cohere-transcribe-2-q4_k.gguf 2b.gguf 1d20179c4e6a1025b88be8b688e0fd3889064d81e78ba035c5dc9d1e1a722960
 mv 2b.gguf "$dest/"
fi
