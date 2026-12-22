# SceneTree test: QA harness env handoff + frame counter.
# Run via scripts/run_logic_verify.sh (staged into a temp project).
extends SceneTree

const HARNESS := "res://qa_harness/harness.gd"
const REPLAY := "res://qa_harness/replay.gd"


func _initialize() -> void:
	var failures: Array[String] = []

	# --- harness handoff ---
	var harness: Node = load(HARNESS).new()
	root.add_child(harness)
	# In --script mode, _ready() fires once the main loop iterates, not during
	# _initialize(). Yield a frame so the harness reads its env handoff first.
	await process_frame

	# Env vars are injected by the verify script's shell environment.
	var port_env: int = OS.get_environment("GODOT_QA_PORT").to_int()
	var token_ok: bool = OS.get_environment("GODOT_QA_TOKEN") != ""

	if not harness.is_handoff_valid():
		failures.append("harness handoff invalid (port=%d)" % harness.port)
	if harness.port != port_env:
		failures.append("harness port %d != env %d" % [harness.port, port_env])
	if not token_ok:
		failures.append("GODOT_QA_TOKEN missing from environment")

	# --- replay frame counter advances on physics ticks ---
	var replay: Node = load(REPLAY).new()
	root.add_child(replay)
	replay.start_recording()
	var before: int = replay.current_frame()
	# Two physics ticks at fixed-fps 60:
	for _i in range(2):
		await process_frame
	# _physics_process ticks with fixed fps; process_frame awaits draw frames.
	# Give physics a couple of ticks explicitly:
	var waited: int = 0
	while replay.current_frame() == before and waited < 10:
		await process_frame
		waited += 1
	if replay.current_frame() <= before:
		failures.append("frame counter did not advance (stuck at %d)" % before)

	# --- report ---
	if failures.is_empty():
		print("test_harness: PASS")
		quit(0)
	else:
		for f in failures:
			printerr("test_harness FAIL: %s" % f)
		quit(1)