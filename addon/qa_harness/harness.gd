# Godot QA harness runtime autoload (role: "runtime").
#
# M0 skeleton: reads QA handoff env vars, validates presence, no-op connect.
# M1 wires the WebSocket client (ws://127.0.0.1:$GODOT_QA_PORT) and frame-tick
# input injection. Token is NEVER persisted — OS.get_environment() only.
extends Node


const ENV_PORT := "GODOT_QA_PORT"
const ENV_TOKEN := "GODOT_QA_TOKEN"

var port: int = 0
var token_present: bool = false
var connected: bool = false


func _ready() -> void:
	port = _read_port()
	token_present = OS.get_environment(ENV_TOKEN) != ""
	if port <= 0 or not token_present:
		push_warning("godot-qa-mcp: QA env handoff missing (port=%d token=%s)" % [port, str(token_present)])
	else:
		print("godot-qa-mcp harness ready: port=%d (WS connect lands in M1)" % port)


func _read_port() -> int:
	var raw := OS.get_environment(ENV_PORT)
	if raw.is_empty():
		return 0
	var parsed := raw.to_int()
	return parsed


func is_handoff_valid() -> bool:
	return port > 0 and token_present