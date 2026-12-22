extends Node2D
# Demo main scene: boots in logic mode (no rendering) and visual mode
# (renders the white ColorRect for the pixel-variance capture gate).


func _ready() -> void:
	print("demo main scene ready (display=%s)" % DisplayServer.get_name())