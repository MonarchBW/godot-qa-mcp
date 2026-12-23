# SceneTree test: touch event contract (mobile suite mechanism, MIT side).
# The harness tick queue must accept touch_start/touch_end/touch_drag kinds,
# dispatch them at the top of _physics_process, and record/replay them
# tick-exactly (recording captures what was ACTUALLY dispatched).
# Run via scripts/run_logic_verify.sh (staged into a temp project).
extends SceneTree

const HARNESS := "res://qa_harness/harness.gd"


class TouchListener extends Node:
	var seen: Array[InputEvent] = []

	func _unhandled_input(event: InputEvent) -> void:
		seen.append(event)


func _initialize() -> void:
	var failures: Array[String] = []

	var harness: Node = load(HARNESS).new()
	root.add_child(harness)
	await process_frame

	# --- dict -> event: touch kinds build the right event objects -----------
	var start: InputEvent = harness._dict_to_event({"kind": "touch_start", "index": 1, "position": [10.0, 20.0]})
	if start == null or not (start is InputEventScreenTouch):
		failures.append("touch_start did not build InputEventScreenTouch")
	else:
		var st: InputEventScreenTouch = start
		if not st.pressed:
			failures.append("touch_start must be pressed=true")
		if st.index != 1:
			failures.append("touch_start lost index")
		if st.position != Vector2(10.0, 20.0):
			failures.append("touch_start lost position")

	var end_ev: InputEvent = harness._dict_to_event({"kind": "touch_end", "position": [5.0, 6.0]})
	if end_ev == null or not (end_ev is InputEventScreenTouch):
		failures.append("touch_end did not build InputEventScreenTouch")
	else:
		var en: InputEventScreenTouch = end_ev
		if en.pressed:
			failures.append("touch_end must be pressed=false")
		if en.index != 0:
			failures.append("touch_end index must default to 0")

	var drag: InputEvent = harness._dict_to_event({"kind": "touch_drag", "index": 2, "position": [7.0, 8.0]})
	if drag == null or not (drag is InputEventScreenDrag):
		failures.append("touch_drag did not build InputEventScreenDrag")
	else:
		var dr: InputEventScreenDrag = drag
		if dr.index != 2:
			failures.append("touch_drag lost index")
		if dr.position != Vector2(7.0, 8.0):
			failures.append("touch_drag lost position")

	# Unsupported kinds must still be rejected (whitelist is explicit).
	if harness._dict_to_event({"kind": "teleport"}) != null:
		failures.append("unknown kind must return null")

	# --- event -> dict: recording maps touch events back to kinds ----------
	var rec_start: Dictionary = harness._event_to_dict(start, 3)
	if String(rec_start.get("kind", "")) != "touch_start":
		failures.append("pressed touch must record as touch_start")
	if int(rec_start.get("tick_offset", -1)) != 3:
		failures.append("recorded tick_offset must be relative")
	if int(rec_start.get("index", -1)) != 1:
		failures.append("recorded touch must carry index")

	var rec_end: Dictionary = harness._event_to_dict(end_ev, 0)
	if String(rec_end.get("kind", "")) != "touch_end":
		failures.append("released touch must record as touch_end")

	var rec_drag: Dictionary = harness._event_to_dict(drag, 1)
	if String(rec_drag.get("kind", "")) != "touch_drag":
		failures.append("drag must record as touch_drag")

	# --- round-trip: dict -> event -> dict preserves the gesture -----------
	var rt: Dictionary = harness._event_to_dict(harness._dict_to_event(rec_drag), 0)
	if String(rt.get("kind", "")) != "touch_drag" or int(rt.get("index", -1)) != 2:
		failures.append("touch round-trip lost kind/index")

	# --- tick queue: touch events dispatch on physics ticks + record -------
	# Recording captures what was ACTUALLY dispatched (guardrail contract).
	# _input_sim queues at tick+1 by default; pin an explicit base tick so the
	# record base is deterministic and offsets are exactly 0/1/2.
	var base_tick: int = harness.tick + 3
	harness._recording = true
	harness._record_base = base_tick
	var listener := TouchListener.new()
	root.add_child(listener)
	var queued: Dictionary = await harness._dispatch("input_sim", {
		"tick": base_tick,
		"events": [
			{"kind": "touch_start", "index": 0, "position": [100.0, 200.0]},
			{"kind": "touch_drag", "index": 0, "position": [110.0, 210.0], "tick_offset": 1},
			{"kind": "touch_end", "index": 0, "position": [110.0, 210.0], "tick_offset": 2},
		],
	})
	if not bool(queued.get("ok", false)):
		failures.append("input_sim rejected touch events: %s" % String(queued.get("error", "")))

	# Wait until the queue drains (3 events spread over 3 ticks + margin).
	var waited: int = 0
	while not harness._pending_events.is_empty() and waited < 60:
		await process_frame
		waited += 1
	if not harness._pending_events.is_empty():
		failures.append("touch events never dispatched (queue stuck)")

	# Delivery lags dispatch by one frame: events parsed inside _physics_process
	# reach _unhandled_input on the NEXT frame. Settle before checking delivery.
	for _settle in 3:
		await process_frame

	var recorded: Array = harness._recorded_events
	if recorded.size() != 3:
		failures.append("expected 3 recorded touch events, got %d" % recorded.size())
	else:
		var kinds: Array[String] = []
		for rec in recorded:
			kinds.append(String((rec as Dictionary).get("kind", "")))
		if kinds != ["touch_start", "touch_drag", "touch_end"]:
			failures.append("recorded touch kinds wrong: %s" % str(kinds))
		# Relative offsets preserve inter-event spacing (tick-exact replay).
		var offsets: Array[int] = []
		for rec in recorded:
			offsets.append(int((rec as Dictionary).get("tick_offset", -1)))
		if offsets != [0, 1, 2]:
			failures.append("recorded tick offsets wrong: %s" % str(offsets))

	# Delivery: parsed touch events reach _unhandled_input of nodes in the tree.
	var touch_seen: int = 0
	for ev in listener.seen:
		if ev is InputEventScreenTouch or ev is InputEventScreenDrag:
			touch_seen += 1
	if touch_seen < 3:
		failures.append("listener saw %d touch events, expected 3" % touch_seen)

	harness._recording = false
	listener.free()

	if failures.is_empty():
		print("test_touch: PASS")
		quit(0)
	else:
		for f in failures:
			printerr("test_touch FAIL: %s" % f)
		quit(1)