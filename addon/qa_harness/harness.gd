# Godot QA harness runtime autoload (role: "runtime").
#
# M2: real WebSocketPeer client to ws://127.0.0.1:$GODOT_QA_PORT.
# - Sends Hello(role="runtime", token) once connected. Token is NEVER persisted
#   — OS.get_environment() only (plan §2 token hygiene).
# - Handles Req -> Res: scene_tree, node_props, game_state_probe, qa_capture,
#   input_sim (frame-tick queue: key/mouse_button/mouse_motion + touch_start/
#   touch_end/touch_drag), input_replay (record + deterministic replay).
# - Frame-tick pump keeps the socket alive deterministically under --fixed-fps.
#
# Input guardrail (user, 2026-12-22): NEVER Input.parse_input_event() on WS
# arrival — that runs on _process and drifts at frame boundaries. Input events
# queue into a frame-indexed map and dispatch at the top of _physics_process
# against a harness-owned tick counter that resets on tree entry, NOT
# Engine.get_physics_frames() (varies with boot/load time).
extends Node

const ENV_PORT := "GODOT_QA_PORT"
const ENV_TOKEN := "GODOT_QA_TOKEN"
const PROTOCOL_VERSION := 1
const CONNECT_TIMEOUT_S := 10.0
const MAX_BACKOFF_S := 2.0

var port: int = 0
var token_present: bool = false
var connected: bool = false
var hello_sent: bool = false

var _ws := WebSocketPeer.new()
var _connect_elapsed := 0.0
var _backoff := 0.2
var _last_error := ""

# Whitelisted runtime state exposed to game_state_probe (plan §6: no arbitrary
# code execution — only registered keys, never globals or scene internals).
var _probes: Dictionary = {}

# Generic tool-extension point (mechanism lives in MIT; plugin packages such as
# the Pro drop-in register their runtime tools here). tool -> {name, handler}.
var _extensions: Dictionary = {}

# --- Frame-tick input queue (M2) ---------------------------------------------
# Harness-owned tick counter: +1 per _physics_process, reset on tree entry.
# Queued events dispatch at the top of _physics_process (before game input
# handlers see them); recording captures what was ACTUALLY dispatched.
var tick: int = 0
var _pending_events: Dictionary = {}  # tick:int -> Array[InputEvent]
var _recording: bool = false
var _record_base := 0
var _recorded_events: Array[Dictionary] = []  # {kind, tick_offset, ...}


func _enter_tree() -> void:
	# Guardrail: tick baselines reset on tree entry so replay/record are stable
	# regardless of boot/load time (never Engine.get_physics_frames()).
	tick = 0
	_pending_events.clear()


func _exit_tree() -> void:
	tick = 0
	_pending_events.clear()
	_recording = false
	_recorded_events.clear()


func _physics_process(_delta: float) -> void:
	tick += 1
	_dispatch_tick(tick)


func _ready() -> void:
	port = _read_port()
	token_present = OS.get_environment(ENV_TOKEN) != ""
	if port <= 0 or not token_present:
		push_warning("godot-qa-mcp: QA env handoff missing (port=%d token=%s)" % [port, str(token_present)])
	else:
		print("godot-qa-mcp harness ready: port=%d" % port)
		_connect()


func _read_port() -> int:
	var raw := OS.get_environment(ENV_PORT)
	if raw.is_empty():
		return 0
	return raw.to_int()


func is_handoff_valid() -> bool:
	return port > 0 and token_present


func _connect() -> void:
	if not is_handoff_valid():
		return
	var url := "ws://127.0.0.1:%d" % port
	var err := _ws.connect_to_url(url)
	if err != OK:
		_last_error = "connect_to_url failed: %d" % err
		push_warning("godot-qa-mcp: %s" % _last_error)
	else:
		_connect_elapsed = 0.0
		print("godot-qa-mcp: connecting to %s" % url)


func _process(delta: float) -> void:
	if not is_handoff_valid():
		return
	_poll_socket(delta)


func _poll_socket(delta: float) -> void:
	var state := _ws.get_ready_state()
	match state:
		WebSocketPeer.STATE_CLOSED:
			connected = false
			hello_sent = false
			_retry_connect(delta)
		WebSocketPeer.STATE_CONNECTING:
			_connect_elapsed += delta
			if _connect_elapsed > CONNECT_TIMEOUT_S:
				_last_error = "connect timeout"
				_ws.close()
		WebSocketPeer.STATE_OPEN:
			if not connected:
				connected = true
				_backoff = 0.2
				_send_hello()
			_read_packets()
		WebSocketPeer.STATE_CLOSING:
			pass
	_ws.poll()


func _retry_connect(delta: float) -> void:
	_connect_elapsed += delta
	if _connect_elapsed < _backoff:
		return
	_connect_elapsed = 0.0
	_backoff = min(_backoff * 2.0, MAX_BACKOFF_S)
	_connect()


func _send_hello() -> void:
	var token := OS.get_environment(ENV_TOKEN)
	var msg := {
		"type": "hello",
		"role": "runtime",
		"token": token,
		"protocol_version": PROTOCOL_VERSION,
	}
	var err := _ws.send_text(JSON.stringify(msg))
	if err != OK:
		_last_error = "hello send failed: %d" % err
	else:
		hello_sent = true


func _read_packets() -> void:
	while _ws.get_available_packet_count() > 0:
		var packet := _ws.get_packet()
		if not _ws.was_string_packet():
			continue
		var text := packet.get_string_from_utf8()
		var parsed: Variant = JSON.parse_string(text)
		if typeof(parsed) != TYPE_DICTIONARY:
			_last_error = "non-dict message ignored"
			continue
		_handle_message(parsed as Dictionary)


func _handle_message(msg: Dictionary) -> void:
	var kind := String(msg.get("type", ""))
	if kind == "req":
		_handle_req(msg)
	elif kind == "goodbye":
		connected = false
		_ws.close()
	else:
		_last_error = "unexpected message type: %s" % kind


func _handle_req(msg: Dictionary) -> void:
	var id := String(msg.get("id", ""))
	var tool := String(msg.get("tool", ""))
	var args: Variant = msg.get("args", {})
	if typeof(args) != TYPE_DICTIONARY:
		args = {}
	var result: Dictionary = await _dispatch(tool, args as Dictionary)
	var ok := bool(result.get("ok", false))
	var error_msg: Variant = null
	if not ok:
		error_msg = result.get("error", "unknown error")
	var res := {
		"type": "res",
		"id": id,
		"ok": ok,
		"data": result.get("data", null),
		"error": error_msg,
	}
	var err := _ws.send_text(JSON.stringify(res))
	if err != OK:
		_last_error = "res send failed: %d" % err


func _dispatch(tool: String, args: Dictionary) -> Dictionary:
	match tool:
		"scene_tree":
			return _scene_tree(args)
		"node_props":
			return _node_props(args)
		"game_state_probe":
			return _game_state_probe(args)
		"qa_capture":
			return await _qa_capture(args)
		"input_sim":
			return _input_sim(args)
		"input_replay":
			return _input_replay(args)
		_:
			return await _dispatch_extension(tool, args)


func _dispatch_extension(tool: String, args: Dictionary) -> Dictionary:
	# Extensions return the same Dictionary shape as built-in tools:
	# {"ok": bool, "data": ..., "error": ...}. Handlers may be async.
	if not _extensions.has(tool):
		return {"ok": false, "error": "unknown tool: %s" % tool}
	var ext: Dictionary = _extensions[tool]
	var handler: Callable = ext["handler"]
	var result: Variant = await handler.call(args)
	if typeof(result) != TYPE_DICTIONARY:
		return {"ok": false, "error": "extension %s returned non-dict" % String(ext["name"])}
	return result as Dictionary


func _scene_tree(_args: Dictionary) -> Dictionary:
	var scene_root := get_tree().current_scene
	if scene_root == null:
		return {"ok": false, "error": "no current scene"}
	var nodes: Array[Dictionary] = []
	_collect_nodes(scene_root, nodes)
	return {"ok": true, "data": {"nodes": nodes, "count": nodes.size()}}


func _collect_nodes(node: Node, out: Array[Dictionary]) -> void:
	out.append({
		"path": String(node.get_path()),
		"name": node.name,
		"type": node.get_class(),
		"script": node.get_script().resource_path if node.get_script() != null else "",
	})
	for child in node.get_children():
		_collect_nodes(child, out)


func _node_props(args: Dictionary) -> Dictionary:
	var path := String(args.get("path", ""))
	var node := _find_node(path)
	if node == null:
		return {"ok": false, "error": "node not found: %s" % path}
	var props: Dictionary = {}
	for p in node.get_property_list():
		var pname := String(p["name"])
		if pname.begins_with("_") or int(p["usage"]) & PROPERTY_USAGE_EDITOR == 0:
			continue
		props[pname] = _jsonify(node.get(pname))
	return {"ok": true, "data": {"path": path, "type": node.get_class(), "props": props}}


func _find_node(path: String) -> Node:
	return get_tree().root.get_node_or_null(path)


func _game_state_probe(args: Dictionary) -> Dictionary:
	var keys: Array = args.get("keys", [])
	if keys.is_empty():
		return {"ok": true, "data": _probes.duplicate()}
	var out: Dictionary = {}
	for k in keys:
		var key := String(k)
		if _probes.has(key):
			out[key] = _jsonify(_probes[key])
		else:
			out[key] = null
	return {"ok": true, "data": out}


func register_extension(tool_name: String, handler: Callable, ext_name: String) -> void:
	# Plugins (e.g. the godot-qa-mcp-pro overlay autoload) register additional
	# runtime tool handlers here. First registration wins — duplicates warn and
	# are skipped so an extension can never silently shadow a built-in tool.
	if _extensions.has(tool_name):
		push_warning(
			"godot-qa-mcp: extension %s skipped; tool %s already registered" % [ext_name, tool_name]
		)
		return
	_extensions[tool_name] = {"name": ext_name, "handler": handler}


func register_probe(key: String, value: Variant) -> void:
	_probes[key] = value


# --- Frame-tick input dispatch (M2) -------------------------------------------
# Guardrail: events queue into a frame-indexed map and dispatch at the TOP of
# _physics_process against the harness-owned `tick` counter. Input.
# parse_input_event() is NEVER called on WS arrival (that runs on _process and
# drifts at frame boundaries). Recording captures what was ACTUALLY dispatched,
# so record/replay round-trips are tick-exact.

func _dispatch_tick(at: int) -> void:
	if not _pending_events.has(at):
		return
	var events: Array = _pending_events[at]
	_pending_events.erase(at)
	for ev in events:
		Input.parse_input_event(ev)
		if _recording:
			_recorded_events.append(_event_to_dict(ev, at - _record_base))


func _event_to_dict(ev: InputEvent, offset: int) -> Dictionary:
	# Records RELATIVE tick_offset (from record base), not absolute tick: replay
	# preserves inter-event spacing, so cross-run replays are tick-exact even
	# when the second run starts at a different tick.
	var out := {"tick_offset": offset}
	if ev is InputEventKey:
		out["kind"] = "key"
		out["keycode"] = int(ev.keycode)
		out["pressed"] = ev.pressed
	elif ev is InputEventMouseButton:
		out["kind"] = "mouse_button"
		out["button_index"] = int(ev.button_index)
		out["pressed"] = ev.pressed
	elif ev is InputEventMouseMotion:
		out["kind"] = "mouse_motion"
		out["position"] = [ev.position.x, ev.position.y]
	elif ev is InputEventScreenTouch:
		# Touch kinds let the mobile suite record/replay gestures tick-exactly:
		# pressed -> touch_start, released -> touch_end (inverse of _dict_to_event).
		if ev.pressed:
			out["kind"] = "touch_start"
		else:
			out["kind"] = "touch_end"
		out["index"] = int(ev.index)
		out["position"] = [ev.position.x, ev.position.y]
	elif ev is InputEventScreenDrag:
		out["kind"] = "touch_drag"
		out["index"] = int(ev.index)
		out["position"] = [ev.position.x, ev.position.y]
	return out


func _dict_to_event(d: Dictionary) -> InputEvent:
	var kind := String(d.get("kind", ""))
	match kind:
		"key":
			var ev := InputEventKey.new()
			ev.keycode = int(d.get("keycode", 0))
			ev.pressed = bool(d.get("pressed", true))
			return ev
		"mouse_button":
			var ev := InputEventMouseButton.new()
			ev.button_index = int(d.get("button_index", MOUSE_BUTTON_LEFT))
			ev.pressed = bool(d.get("pressed", true))
			return ev
		"mouse_motion":
			var ev := InputEventMouseMotion.new()
			var pos: Array = d.get("position", [0.0, 0.0])
			if pos.size() >= 2:
				ev.position = Vector2(float(pos[0]), float(pos[1]))
			return ev
		"touch_start":
			# Synthetic screen touch (mobile suite): index identifies the finger,
			# position is in viewport coordinates. Same tick-queue path as key/mouse.
			var ev := InputEventScreenTouch.new()
			ev.index = int(d.get("index", 0))
			var pos: Array = d.get("position", [0.0, 0.0])
			if pos.size() >= 2:
				ev.position = Vector2(float(pos[0]), float(pos[1]))
			ev.pressed = true
			return ev
		"touch_end":
			var ev := InputEventScreenTouch.new()
			ev.index = int(d.get("index", 0))
			var pos: Array = d.get("position", [0.0, 0.0])
			if pos.size() >= 2:
				ev.position = Vector2(float(pos[0]), float(pos[1]))
			ev.pressed = false
			return ev
		"touch_drag":
			var ev := InputEventScreenDrag.new()
			ev.index = int(d.get("index", 0))
			var pos: Array = d.get("position", [0.0, 0.0])
			if pos.size() >= 2:
				ev.position = Vector2(float(pos[0]), float(pos[1]))
			return ev
	return null


func _queue_event(entry: Dictionary, at: int) -> Dictionary:
	var ev := _dict_to_event(entry)
	if ev == null:
		return {"ok": false, "error": "unsupported event kind: %s" % String(entry.get("kind", ""))}
	if not _pending_events.has(at):
		_pending_events[at] = []
	var bucket: Array = _pending_events[at]
	bucket.append(ev)
	return {"ok": true}


func _input_sim(args: Dictionary) -> Dictionary:
	var events: Array = args.get("events", [])
	if events.is_empty():
		return {"ok": false, "error": "input_sim requires a non-empty 'events' list"}
	var base := int(args.get("tick", tick + 1))
	for i in events.size():
		var entry: Variant = events[i]
		if typeof(entry) != TYPE_DICTIONARY:
			return {"ok": false, "error": "event at index %d is not an object" % i}
		var offset := int((entry as Dictionary).get("tick_offset", i))
		var queued := _queue_event(entry as Dictionary, base + offset)
		if not queued.get("ok", false):
			return {"ok": false, "error": String(queued.get("error", "queue failed"))}
	return {"ok": true, "data": {"queued": events.size(), "base_tick": base, "next_tick": tick}}


func _input_replay(args: Dictionary) -> Dictionary:
	var op := String(args.get("op", ""))
	match op:
		"start":
			_recording = true
			_record_base = tick
			_recorded_events.clear()
			return {"ok": true, "data": {"recording": true, "tick": tick, "record_base": tick}}
		"stop":
			_recording = false
			return {"ok": true, "data": {"recording": false, "events": _recorded_events.duplicate(true), "count": _recorded_events.size()}}
		"replay":
			var script: Array = args.get("script", [])
			if script.is_empty():
				return {"ok": false, "error": "replay requires a non-empty 'script'"}
			var base := int(args.get("tick", tick + 1))
			for i in script.size():
				var entry: Variant = script[i]
				if typeof(entry) != TYPE_DICTIONARY:
					return {"ok": false, "error": "script entry at index %d is not an object" % i}
				var offset := int((entry as Dictionary).get("tick_offset", i))
				var queued := _queue_event(entry as Dictionary, base + offset)
				if not queued.get("ok", false):
					return {"ok": false, "error": String(queued.get("error", "queue failed"))}
			return {"ok": true, "data": {"queued": script.size(), "base_tick": base, "next_tick": tick}}
		_:
			return {"ok": false, "error": "unknown replay op: %s (start|stop|replay)" % op}


func _qa_capture(args: Dictionary) -> Dictionary:
	if DisplayServer.get_name() == "headless":
		return {"ok": false, "error": "capture refused: headless display (screenshot trap)"}
	var out_path := String(args.get("output", ""))
	if out_path.is_empty():
		out_path = "user://qa_capture_%03d.png" % (_capture_count() + 1)
	# Render-tick sync: wait for frame_post_draw before grabbing (plan §6).
	await RenderingServer.frame_post_draw
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	if img == null:
		return {"ok": false, "error": "viewport image null"}
	var err := img.save_png(out_path)
	if err != OK:
		return {"ok": false, "error": "save_png failed: %d" % err}
	return {"ok": true, "data": {"path": out_path, "width": img.get_width(), "height": img.get_height()}}


var _captures := 0


func _capture_count() -> int:
	_captures += 1
	return _captures


func _jsonify(value: Variant) -> Variant:
	match typeof(value):
		TYPE_VECTOR2, TYPE_VECTOR2I, TYPE_VECTOR3, TYPE_VECTOR3I, TYPE_VECTOR4, TYPE_VECTOR4I:
			return str(value)
		TYPE_COLOR:
			return str(value)
		TYPE_ARRAY, TYPE_DICTIONARY:
			return JSON.stringify(value)
		_:
			return value