# Render-tick-synced screenshot capture (M0 skeleton).
#
# Visual mode only. M2 implementation waits on RenderingServer.frame_post_draw
# before get_viewport().get_texture().get_image(), then asserts pixel variance
# > 0 (never a silent black frame). This file documents the contract only.
extends Node


var last_capture_path: String = ""
var capture_count: int = 0


func capture_ready() -> bool:
	# Visual mode requires a real rendering backend; --headless cannot capture.
	return DisplayServer.get_name() != "headless"


func note_capture(path: String) -> void:
	last_capture_path = path
	capture_count += 1