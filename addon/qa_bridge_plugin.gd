# Editor plugin (role: "editor") — OPTIONAL live editor inspection.
#
# M0 skeleton: no-op editor plugin. M1 adds the WebSocket client connecting to
# ws://127.0.0.1:$GODOT_QA_PORT with role "editor" for scene inspection.
# The runtime QA path does NOT depend on this plugin (decoupled per plan §3).
@tool
extends EditorPlugin


func _enter_tree() -> void:
	pass


func _exit_tree() -> void:
	pass