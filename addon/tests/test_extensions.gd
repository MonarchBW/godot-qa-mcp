# SceneTree test: generic tool-extension dispatch in the QA harness.
# The Pro drop-in overlay registers its runtime tools via harness.register_extension;
# this test proves the mechanism with a fake extension (zero Pro code here).
# Run via scripts/run_logic_verify.sh (staged into a temp project).
extends SceneTree

const HARNESS := "res://qa_harness/harness.gd"


func _first_handler(args: Dictionary) -> Dictionary:
	return {"ok": true, "data": {"who": "first", "probe": args.get("probe", 0)}}


func _second_handler(_args: Dictionary) -> Dictionary:
	return {"ok": true, "data": {"who": "second"}}


func _initialize() -> void:
	var failures: Array[String] = []

	var harness: Node = load(HARNESS).new()
	root.add_child(harness)
	await process_frame

	# --- extension dispatch ---
	harness.register_extension("fake_ext_tool", Callable(self, "_first_handler"), "test_ext")
	var result: Dictionary = await harness._dispatch("fake_ext_tool", {"probe": 42})
	if not bool(result.get("ok", false)):
		failures.append("extension tool failed: %s" % String(result.get("error", "")))
	var data: Dictionary = result.get("data", {})
	if String(data.get("who", "")) != "first":
		failures.append("extension handler not invoked")
	if int(data.get("probe", 0)) != 42:
		failures.append("extension did not receive args")

	# --- unknown tools still error (extension path must not swallow them) ---
	var miss: Dictionary = await harness._dispatch("no_such_tool", {})
	if bool(miss.get("ok", true)):
		failures.append("unknown tool should fail")
	if not String(miss.get("error", "")).begins_with("unknown tool"):
		failures.append("unknown-tool error message changed")

	# --- duplicate registration refused: first wins ---
	harness.register_extension("fake_ext_tool", Callable(self, "_second_handler"), "dupe_ext")
	var again: Dictionary = await harness._dispatch("fake_ext_tool", {})
	var again_data: Dictionary = again.get("data", {})
	if String(again_data.get("who", "")) != "first":
		failures.append("duplicate registration shadowed the first handler")

	# --- report ---
	if failures.is_empty():
		print("test_extensions: PASS")
		quit(0)
	else:
		for f in failures:
			printerr("test_extensions FAIL: %s" % f)
		quit(1)