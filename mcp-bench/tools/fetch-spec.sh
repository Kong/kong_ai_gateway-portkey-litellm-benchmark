#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
pin="$root/spec-source.json"
out="$root/specs/stripe-openapi.json"

field() { python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$pin" "$1"; }

repo="$(field repo)"
path="$(field path)"
commit="$(field commit)"
want="$(field sha256)"

mkdir -p "$root/specs"
if [ -f "$out" ] && [ "$(shasum -a 256 "$out" | cut -d' ' -f1)" = "$want" ]; then
  echo "spec already present: $out"
  exit 0
fi

curl -fsSL "https://raw.githubusercontent.com/$repo/$commit/$path" -o "$out.tmp"
got="$(shasum -a 256 "$out.tmp" | cut -d' ' -f1)"
if [ "$got" != "$want" ]; then
  rm -f "$out.tmp"
  echo "checksum mismatch: expected $want, got $got" >&2
  exit 1
fi
mv "$out.tmp" "$out"
echo "fetched $out"
