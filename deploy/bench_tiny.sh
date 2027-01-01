#!/bin/bash
# Paired #227 experiment on disposable installations. Run from repository root.
set -euo pipefail
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
base=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
cp deploy/{Tiny.lock,tiny.c} "$tmp/"
sed "s/^rev=.*/rev=$base/" deploy/tiny.sh > "$tmp/tiny.sh"
XDG_DATA_HOME="$tmp/base" bash "$tmp/tiny.sh"
XDG_DATA_HOME="$tmp/head" bash deploy/tiny.sh
PYTHONPATH=. python deploy/bench_tiny.py "$tmp/base/ambient/models" "$tmp/head/ambient/models"
