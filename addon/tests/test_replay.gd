# SceneTree test: capture guard + replay determinism contract (M0 skeleton).
# Full determinism (identical state hashes across 2 seeded runs) lands in M2;
# M0 asserts the API contract and the visual-mode capture guard.
extends SceneTree

const CAPTURE := "res://qa_harness/capture.gd"
const REPLAY := "res://qa_harness/replay.gd"


func _initialize() -> void:
	var failures: Array[String] = []

	var capture: Node = load(CAPTURE).new()
	root.add_child(capture)

	# Under --headless the display server is "headless": capture must report
	# not-ready (the screenshot trap — never capture in logic mode).
	if DisplayServer.get_name() == "headless" and capture.capture_ready():
		failures.append("capture_ready() true under headless display server")
	if not capture.capture_ready() and DisplayServer.get_name() != "headless":
		failures.append("capture_ready() false under real display server")

	# Replay record/stop contract:
	var replay: Node = load(REPLAY).new()
	root.add_child(replay)
	replay.start_recording()
	if not replay.recording:
		failures.append("start_recording() did not set recording")
	replay.stop_recording()
	if replay.recording:
		failures.append("stop_recording() did not clear recording")

	if failures.is_empty():
		print("test_replay: PASS")
		quit(0)
	else:
		for f in failures:
			printerr("test_replay FAIL: %s" % f)
		quit(1)