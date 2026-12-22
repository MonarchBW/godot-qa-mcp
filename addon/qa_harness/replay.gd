# Frame-indexed record/replay primitives (M0 skeleton).
#
# Determinism contract: game runs under --fixed-fps 60; inputs are recorded as
# (frame_index, action) pairs driven from _physics_process ticks, never
# wall-clock. M2 adds the actual recorder + scene-state hashing.
extends Node


var recording: bool = false
var frame_index: int = 0


func _physics_process(_delta: float) -> void:
	frame_index += 1


func start_recording() -> void:
	recording = true
	frame_index = 0


func stop_recording() -> void:
	recording = false


func current_frame() -> int:
	return frame_index