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
#         bug_replay_verdict, stress_input, gut_runner, mobile_touch,
#         safe_area, portrait_check, render_tick_capture, timeline_probes,
#         history_diff, and frame_tick_inject, and the server's Pro adapter
#         must turn their input_schema into typed MCP tool surfaces (types,
#         defaults, required). All 11 Pro engine names are now shipped.
#   [4/5] stage a clean temp Godot project: MIT addon + Pro overlay + tests
#   [5/5] headless SceneTree test: overlay registers runtime tools into the
#         harness via register_extension; capture_burst and
#         render_tick_capture refuse headless display; mobile_display returns
#         geometry headless. Must quit(0).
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

assert "mobile_touch" in by_name, f"pro spec not discovered: {sorted(by_name)}"
mobile_spec = by_name["mobile_touch"]
assert mobile_spec.handler is not None, "mobile spec has no handler"
assert mobile_spec.input_schema is not None, "mobile spec missing input_schema"
mobile_wrapper = _make_pro_adapter(mobile_spec, mobile_spec.handler)
mobile_tool = ServerTool.from_function(
    mobile_wrapper, name=mobile_spec.name, description=mobile_spec.description
)
mschema = mobile_tool.parameters
mprops = mschema["properties"]
assert set(mschema.get("required", [])) == set(), mschema.get("required")
assert mprops["gesture"]["type"] == "string"
assert mprops["gesture"]["default"] == "tap"
assert mprops["index"]["type"] == "integer"
assert mprops["index"]["default"] == 0
assert mprops["position"]["type"] == "array"
assert mprops["position"]["default"] == [360.0, 640.0]
assert mprops["hold_ticks"]["type"] == "integer"
assert mprops["hold_ticks"]["default"] == 3
assert mprops["steps"]["type"] == "integer"
assert mprops["steps"]["default"] == 8

assert "safe_area" in by_name, f"pro spec not discovered: {sorted(by_name)}"
safe_spec = by_name["safe_area"]
assert safe_spec.handler is not None, "safe_area spec has no handler"
assert safe_spec.input_schema is not None, "safe_area spec missing input_schema"
safe_wrapper = _make_pro_adapter(safe_spec, safe_spec.handler)
safe_tool = ServerTool.from_function(
    safe_wrapper, name=safe_spec.name, description=safe_spec.description
)
assert safe_tool.parameters["properties"] == {}, safe_tool.parameters
assert set(safe_tool.parameters.get("required", [])) == set()

assert "portrait_check" in by_name, f"pro spec not discovered: {sorted(by_name)}"
portrait_spec = by_name["portrait_check"]
assert portrait_spec.handler is not None, "portrait spec has no handler"
assert portrait_spec.input_schema is not None, "portrait spec missing input_schema"
portrait_wrapper = _make_pro_adapter(portrait_spec, portrait_spec.handler)
portrait_tool = ServerTool.from_function(
    portrait_wrapper, name=portrait_spec.name, description=portrait_spec.description
)
assert portrait_tool.parameters["properties"] == {}, portrait_tool.parameters
assert set(portrait_tool.parameters.get("required", [])) == set()

assert "render_tick_capture" in by_name, f"pro spec not discovered: {sorted(by_name)}"
render_spec = by_name["render_tick_capture"]
assert render_spec.handler is not None, "render_tick spec has no handler"
assert render_spec.input_schema is not None, "render_tick spec missing input_schema"
render_wrapper = _make_pro_adapter(render_spec, render_spec.handler)
render_tool = ServerTool.from_function(
    render_wrapper, name=render_spec.name, description=render_spec.description
)
rtschema = render_tool.parameters
rtprops = rtschema["properties"]
assert set(rtschema.get("required", [])) == set(), rtschema.get("required")
assert rtprops["output"]["type"] == "string"
assert rtprops["output"]["default"] == ""

assert "timeline_probes" in by_name, f"pro spec not discovered: {sorted(by_name)}"
timeline_spec = by_name["timeline_probes"]
assert timeline_spec.handler is not None, "timeline spec has no handler"
assert timeline_spec.input_schema is not None, "timeline spec missing input_schema"
timeline_wrapper = _make_pro_adapter(timeline_spec, timeline_spec.handler)
timeline_tool = ServerTool.from_function(
    timeline_wrapper, name=timeline_spec.name, description=timeline_spec.description
)
tlschema = timeline_tool.parameters
tlprops = tlschema["properties"]
assert set(tlschema.get("required", [])) == {"node_path"}, tlschema.get("required")
assert tlprops["node_path"]["type"] == "string"
assert tlprops["properties"]["type"] == "array"
assert tlprops["properties"]["default"] == []
assert tlprops["signals"]["type"] == "array"
assert tlprops["signals"]["default"] == []
assert tlprops["frames"]["type"] == "integer"
assert tlprops["frames"]["default"] == 120
assert tlprops["stride"]["type"] == "integer"
assert tlprops["stride"]["default"] == 1

assert "history_diff" in by_name, f"pro spec not discovered: {sorted(by_name)}"
history_spec = by_name["history_diff"]
assert history_spec.handler is not None, "history_diff spec has no handler"
assert history_spec.input_schema is not None, "history_diff spec missing input_schema"
history_wrapper = _make_pro_adapter(history_spec, history_spec.handler)
history_tool = ServerTool.from_function(
    history_wrapper, name=history_spec.name, description=history_spec.description
)
hschema = history_tool.parameters
hprops = hschema["properties"]
assert set(hschema.get("required", [])) == set(), hschema.get("required")
assert hprops["project"]["type"] == "string"
assert hprops["project"]["default"] == ""
assert hprops["old_checkpoint"]["type"] == "string"
assert hprops["old_checkpoint"]["default"] == ""
assert hprops["new_checkpoint"]["type"] == "string"
assert hprops["new_checkpoint"]["default"] == ""
assert hprops["max_samples"]["type"] == "integer"
assert hprops["max_samples"]["default"] == 20
assert hprops["max_total_lines"]["type"] == "integer"
assert hprops["max_total_lines"]["default"] == 400

assert "frame_tick_inject" in by_name, f"pro spec not discovered: {sorted(by_name)}"
inject_spec = by_name["frame_tick_inject"]
assert inject_spec.handler is not None, "inject spec has no handler"
assert inject_spec.input_schema is not None, "inject spec missing input_schema"
inject_wrapper = _make_pro_adapter(inject_spec, inject_spec.handler)
inject_tool = ServerTool.from_function(
    inject_wrapper, name=inject_spec.name, description=inject_spec.description
)
ischema = inject_tool.parameters
iprops = ischema["properties"]
assert set(ischema.get("required", [])) == {"kind"}, ischema.get("required")
assert iprops["kind"]["type"] == "string"
assert iprops["tick"]["type"] == "integer"
assert iprops["tick"]["default"] == 0
assert iprops["keycode"]["type"] == "integer"
assert iprops["keycode"]["default"] == 0
assert iprops["pressed"]["type"] == "boolean"
assert iprops["pressed"]["default"] is True
assert iprops["button_index"]["type"] == "integer"
assert iprops["button_index"]["default"] == 1
assert iprops["position"]["type"] == "array"
assert iprops["position"]["default"] == []
assert iprops["index"]["type"] == "integer"
assert iprops["index"]["default"] == 0
assert iprops["settle_ticks"]["type"] == "integer"
assert iprops["settle_ticks"]["default"] == 1

assert len(by_name) == 11, f"expected 11 pro specs, got {len(by_name)}: {sorted(by_name)}"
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