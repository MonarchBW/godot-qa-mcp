extends SceneTree
# One-shot visual capture used by run_visual_verify.sh.
#
# Contract (plan §6): wait for RenderingServer.frame_post_draw before grabbing
# the viewport texture, so we never capture a half-drawn/black frame.
# Args: -- <output.png>
#
# NOTE: this runs with the real display server (x11 under xvfb), never headless.

const WAIT_FRAMES := 5


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	var out_path := "/tmp/godot-qa-mcp-visual.png"
	if args.size() > 0:
		out_path = args[0]

	if DisplayServer.get_name() == "headless":
		printerr("capture_once: refusing headless display server (screenshot trap)")
		quit(1)
		return

	# --script replaces the main loop, so the project's main scene is NOT
	# auto-loaded. Instantiate it explicitly, then let it render.
	var scene: Node = load("res://scenes/main.tscn").instantiate()
	root.add_child(scene)

	# Let the scene render a few frames; await rendered frames before grabbing
	# (render-tick sync; M2 tightens this to RenderingServer.frame_post_draw).
	for _i in range(WAIT_FRAMES):
		await process_frame

	var image := root.get_viewport().get_texture().get_image()
	if image == null:
		printerr("capture_once: get_image() returned null")
		quit(1)
		return

	var err := image.save_png(out_path)
	if err != OK:
		printerr("capture_once: save_png failed (%s)" % error_string(err))
		quit(1)
		return

	print("capture_once: saved %s (%dx%d)" % [out_path, image.get_width(), image.get_height()])
	quit(0)