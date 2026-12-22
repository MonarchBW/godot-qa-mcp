# M0 verification: logic-mode headless boot + GDScript SceneTree tests.
# Exit criteria (plan §7 M0): this script exits 0.
#
# What it does:
#   1. Stages addon/qa_harness + addon/tests into a temp project (res:// paths).
#   2. Boots the demo project headless with --fixed-fps 60 (determinism flag).
#   3. Runs each addon/tests/test_*.gd via --script; each must quit(0).
#   4. Injects GODOT_QA_PORT/GODOT_QA_TOKEN into the shell env for the tests.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GODOT="${GODOT_BIN:-$HOME/.local/bin/godot}"
DEMO="$REPO_ROOT/demo"
STAGE="$(mktemp -d /tmp/godot-qa-mcp-logic.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT

if [[ ! -x "$GODOT" ]]; then
	echo "FAIL: godot binary not found at $GODOT (set GODOT_BIN)" >&2
	exit 1
fi

export GODOT_QA_PORT="${GODOT_QA_PORT:-7420}"
export GODOT_QA_TOKEN="${GODOT_QA_TOKEN:-m0-test-token}"

# --- Stage harness + tests into a self-contained temp project ---
mkdir -p "$STAGE/qa_harness" "$STAGE/tests"
cp "$REPO_ROOT/addon/qa_harness/"*.gd "$STAGE/qa_harness/"
cp "$REPO_ROOT/addon/tests/"*.gd "$STAGE/tests/"
cat > "$STAGE/project.godot" <<'EOF'
config_version=5

[application]

config/name="qa-mcp-logic-test"
config/features=PackedStringArray("4.7")

[rendering]

renderer/rendering_method="gl_compatibility"
EOF

echo "== [1/3] demo project headless boot (logic mode, --fixed-fps 60) =="
"$GODOT" --headless --display-driver headless --audio-driver Dummy \
	--path "$DEMO" --fixed-fps 60 --quit-after 2
echo "demo boot: exit 0"

echo "== [2/3] SceneTree tests (test_extensions, test_harness, test_replay) =="
for test_file in "$STAGE"/tests/test_*.gd; do
	name="$(basename "$test_file")"
	echo "-- $name"
	"$GODOT" --headless --display-driver headless --audio-driver Dummy \
		--path "$STAGE" --fixed-fps 60 --script "res://tests/$name"
	echo "$name: exit 0"
done

echo "== [3/3] repo root headless smoke (AGENTS.md gate) =="
# The repo root is not a Godot project; smoke the demo project instead via
# the canonical flag set from AGENTS.md:
"$GODOT" --headless --display-driver headless --audio-driver Dummy \
	--path "$DEMO" --quit-after 2
echo "AGENTS.md canonical smoke: exit 0"

echo "run_logic_verify: ALL GREEN"