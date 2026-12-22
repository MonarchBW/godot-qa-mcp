#!/usr/bin/env bash
# Build the addon bundle for distribution (zip of addon/ for Godot projects).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$REPO_ROOT/dist/godot-qa-mcp-addon.zip"

mkdir -p "$REPO_ROOT/dist"
rm -f "$OUT"
cd "$REPO_ROOT"
zip -r "$OUT" addon -x "addon/tests/*"
echo "built: $OUT"