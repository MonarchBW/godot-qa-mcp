#!/usr/bin/env bash
# Package the Pro drop-in (M3) + dual smoke gate.
#
# The MIT repo never contains Pro files — this script only assembles what
# already exists in the Pro workspace, then proves the drop-in installs cleanly:
#
#   [1/5] build the MIT wheel from the local repo
#   [2/5] build the Pro wheel from the private Pro repo
#   [3/5] isolated venv smoke: install both wheels; real importlib.metadata
#         entry-point discovery must find screenshot_diff_engine,
#         bug_replay_verdict, stress_input, and gut_runner, and the server's
#         Pro adapter must turn their input_schema into typed MCP tool
#         surfaces (types, defaults, required). qa-full is NOT built here —
#         it enumerates all 11 Pro engine names, which land in later drops.
#   [4/5] stage a clean temp Godot project: MIT addon + Pro overlay + tests
#   [5/5] headless SceneTree test: overlay registers runtime tools into the
#         harness via register_extension; capture_burst refuses headless
#         display. Must quit(0).
#
# Deliverables in dist/pro/: the Pro wheel + the addon overlay zip (itch.io).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PRO_REPO="${GODOT_QA_PRO_REPO:-$HOME/godot-qa-mcp-pro}"
OUT_DIR="$REPO_ROOT/dist/pro"
GODOT="${GODOT_BIN:-$HOME/.local/bin/godot}"

if [[ ! -d "$PRO_REPO" ]]; then
	echo "FAIL: Pro repo not found at $PRO_REPO (set GODOT_QA_PRO_REPO)" >&2
	exit 1
fi
if [[ ! -x "$GODOT" ]]; then
	echo "FAIL: godot binary not found at $GODOT (set GODOT_BIN)" >&2
	exit 1
fi

mkdir -p "$OUT_DIR"
SMOKE_VENV="$(mktemp -d /tmp/godot-qa-pro-venv.XXXXXX)"
STAGE="$(mktemp -d /tmp/godot-qa-pro-stage.XXXXXX)"
ZIP_STAGE="$(mktemp -d /tmp/godot-qa-pro-zip.XXXXXX)"
trap 'rm -rf "$SMOKE_VENV" "$STAGE" "$ZIP_STAGE"' EXIT

echo "== [1/5] building MIT wheel =="
( cd "$REPO_ROOT" && uv build --wheel -o dist/ >/dev/null )

echo "== [2/5] building Pro wheel =="
( cd "$PRO_REPO" && uv build --wheel -o "$OUT_DIR" >/dev/null )

echo "== [3/5] isolated venv: entry-point discovery + typed tool surface =="
uv venv "$SMOKE_VENV" >/dev/null 2>&1
uv pip install --python "$SMOKE_VENV/bin/python" \
	"$REPO_ROOT"/dist/godot_qa_mcp-*.whl "$OUT_DIR"/godot_qa_mcp_pro-*.whl >/dev/null
"$SMOKE_VENV/bin/python" - <<'PYEOF'
"""Smoke: Pro wheel installs -> core discovers it -> typed MCP tool surface."""

from mcp.server.mcpserver.tools.base import Tool as ServerTool

from godot_qa_mcp.plugins import discover_plugins
from godot_qa_mcp.server import _make_pro_adapter

specs = discover_plugins()
by_name = {s.name: s for s in specs}
assert "screenshot_diff_engine" in by_name, f"pro spec not discovered: {sorted(by_name)}"
spec = by_name["screenshot_diff_engine"]
assert spec.handler is not None, "pro spec has no handler"
assert spec.input_schema is not None, "pro spec missing input_schema"

# The server's generic Pro adapter must produce a real typed tool.
# (Internal SDK Tool stores the JSON schema in .parameters; list_tools()
# exposes it as input_schema on the public mcp.types.Tool.)
wrapper = _make_pro_adapter(spec, spec.handler)
tool = ServerTool.from_function(wrapper, name=spec.name, description=spec.description)
schema = tool.parameters
props = schema["properties"]
assert set(schema.get("required", [])) == {"baseline", "current"}, schema.get("required")
assert props["baseline"]["type"] == "string"
assert props["current"]["type"] == "string"
assert props["threshold"]["type"] == "integer"
assert props["threshold"]["default"] == 8
assert props["diff_output"]["type"] == "string"
assert props["diff_output"]["default"] == ""

assert "bug_replay_verdict" in by_name, f"pro spec not discovered: {sorted(by_name)}"
verdict_spec = by_name["bug_replay_verdict"]
assert verdict_spec.handler is not None, "verdict spec has no handler"
assert verdict_spec.input_schema is not None, "verdict spec missing input_schema"
verdict_wrapper = _make_pro_adapter(verdict_spec, verdict_spec.handler)
verdict_tool = ServerTool.from_function(
    verdict_wrapper, name=verdict_spec.name, description=verdict_spec.description
)
vschema = verdict_tool.parameters
vprops = vschema["properties"]
assert set(vschema.get("required", [])) == {"bug_signature", "actual"}, vschema.get("required")
assert vprops["screenshot_threshold"]["type"] == "integer"
assert vprops["screenshot_threshold"]["default"] == 8

assert "stress_input" in by_name, f"pro spec not discovered: {sorted(by_name)}"
stress_spec = by_name["stress_input"]
assert stress_spec.handler is not None, "stress spec has no handler"
assert stress_spec.input_schema is not None, "stress spec missing input_schema"
stress_wrapper = _make_pro_adapter(stress_spec, stress_spec.handler)
stress_tool = ServerTool.from_function(
    stress_wrapper, name=stress_spec.name, description=stress_spec.description
)
sschema = stress_tool.parameters
sprops = sschema["properties"]
assert set(sschema.get("required", [])) == {"seed", "max_ticks", "actions"}, sschema.get("required")
assert sprops["seed"]["type"] == "integer"
assert sprops["max_ticks"]["type"] == "integer"
assert sprops["actions"]["type"] == "object"
assert sprops["events_per_tick"]["type"] == "integer"
assert sprops["events_per_tick"]["default"] == 1
assert sprops["keys"]["type"] == "array"
assert sprops["buttons"]["type"] == "array"
assert sprops["viewport"]["type"] == "array"

assert "gut_runner" in by_name, f"pro spec not discovered: {sorted(by_name)}"
gut_spec = by_name["gut_runner"]
assert gut_spec.handler is not None, "gut spec has no handler"
assert gut_spec.input_schema is not None, "gut spec missing input_schema"
gut_wrapper = _make_pro_adapter(gut_spec, gut_spec.handler)
gut_tool = ServerTool.from_function(
    gut_wrapper, name=gut_spec.name, description=gut_spec.description
)
gschema = gut_tool.parameters
gprops = gschema["properties"]
assert set(gschema.get("required", [])) == set(), gschema.get("required")
assert gprops["project"]["type"] == "string"
assert gprops["project"]["default"] == ""
assert gprops["include_subdirs"]["type"] == "boolean"
assert gprops["include_subdirs"]["default"] is False
assert gprops["config"]["type"] == "string"
assert gprops["config"]["default"] == ""
assert gprops["log_level"]["type"] == "integer"
assert gprops["log_level"]["default"] == 1
assert gprops["timeout_s"]["type"] == "integer"
assert gprops["timeout_s"]["default"] == 180
print("python smoke: entry-point discovery + typed surface OK")
PYEOF

echo "== [4/5] staging clean temp Godot project (MIT addon + Pro overlay) =="
mkdir -p "$STAGE/qa_harness/pro" "$STAGE/tests"
cp "$REPO_ROOT/addon/qa_harness/"*.gd "$STAGE/qa_harness/"
cp -r "$PRO_REPO/addon/qa_harness/pro/." "$STAGE/qa_harness/pro/"
cp "$REPO_ROOT/addon/tests/"*.gd "$STAGE/tests/"
cp "$PRO_REPO/tests/gd/test_pro_overlay.gd" "$STAGE/tests/"
cat > "$STAGE/project.godot" <<'EOF'
config_version=5

[application]

config/name="qa-mcp-pro-overlay-test"
config/features=PackedStringArray("4.7")

[rendering]

renderer/rendering_method="gl_compatibility"
EOF

echo "== [5/5] headless overlay SceneTree tests =="
# Same env handoff as run_logic_verify.sh: the harness _ready warns (and
# test_harness asserts) unless port/token are present.
export GODOT_QA_PORT="${GODOT_QA_PORT:-7420}"
export GODOT_QA_TOKEN="${GODOT_QA_TOKEN:-pro-smoke-token}"
for test_file in "$STAGE"/tests/test_*.gd; do
	name="$(basename "$test_file")"
	echo "-- $name"
	"$GODOT" --headless --display-driver headless --audio-driver Dummy \
		--path "$STAGE" --fixed-fps 60 --script "res://tests/$name"
	echo "$name: exit 0"
done

echo "== assembling itch.io addon zip =="
mkdir -p "$ZIP_STAGE/addon/qa_harness/pro"
cp "$REPO_ROOT/addon/qa_harness/"*.gd "$ZIP_STAGE/addon/qa_harness/"
cp -r "$PRO_REPO/addon/qa_harness/pro/." "$ZIP_STAGE/addon/qa_harness/pro/"
( cd "$ZIP_STAGE" && zip -qr "$OUT_DIR/godot-qa-mcp-pro-addon.zip" addon )

echo "package_pro: ALL GREEN"
echo "Pro bundle ready in $OUT_DIR:"
ls -la "$OUT_DIR"