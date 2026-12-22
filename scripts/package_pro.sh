#!/usr/bin/env bash
# Package the Pro drop-in (M3). Builds the godot-qa-mcp-pro wheel from the
# separate private repo and overlays addon/qa_harness/pro/ into a zip for
# itch.io delivery. The MIT repo never contains Pro files — this script only
# assembles what already exists in the Pro workspace.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PRO_REPO="${GODOT_QA_PRO_REPO:-$HOME/godot-qa-mcp-pro}"
OUT_DIR="$REPO_ROOT/dist/pro"

if [[ ! -d "$PRO_REPO" ]]; then
	echo "FAIL: Pro repo not found at $PRO_REPO (set GODOT_QA_PRO_REPO)" >&2
	exit 1
fi

mkdir -p "$OUT_DIR"

echo "== building Pro wheel =="
( cd "$PRO_REPO" && uv build --wheel -o "$OUT_DIR" )

echo "== overlaying Pro addon files =="
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/addon/qa_harness/pro"
cp -r "$PRO_REPO/addon/qa_harness/pro/." "$STAGE/addon/qa_harness/pro/"
( cd "$STAGE" && zip -r "$OUT_DIR/godot-qa-mcp-pro-addon.zip" addon )

echo "Pro bundle ready in $OUT_DIR:"
ls -la "$OUT_DIR"