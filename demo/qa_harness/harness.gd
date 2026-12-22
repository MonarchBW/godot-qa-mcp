# Godot QA harness runtime autoload (role: "runtime").
#
# M1: real WebSocketPeer client to ws://127.0.0.1:$GODOT_QA_PORT.
# - Sends Hello(role="runtime", token) once connected. Token is NEVER persisted
#   — OS.get_environment() only (plan §2 token hygiene).
# - Handles Req -> Res: scene_tree, node_props, game_state_probe, qa_capture.
# - Frame-tick pump keeps the socket alive deterministically under --fixed-fps.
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
		_:
			return {"ok": false, "error": "unknown tool: %s" % tool}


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


func register_probe(key: String, value: Variant) -> void:
	_probes[key] = value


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