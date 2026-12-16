extends Node
## Global settings and input-map setup for AETHERWAKE.

signal changed
signal quality_changed(quality_key: String)

const DEFAULT_CONFIG_PATH := "user://settings.cfg"
const QUALITY_ORDER := ["low", "medium", "high"]
const QUALITY := Quality.PRESETS
const DEFAULTS := {
	"audio": {"master": 0.85, "music": 0.7, "sfx": 0.8},
	"video": {"quality": "high", "fullscreen": false},
	"controls": {"shake": true, "steering_sensitivity": 1.0, "invert_elevator": false},
}

var config_path: String = DEFAULT_CONFIG_PATH
var values: Dictionary = {}

func _enter_tree() -> void:
	_setup_input_map()
	_load_initial_values()

func _ready() -> void:
	_apply_video()
	apply_audio()

func _setup_input_map() -> void:
	# Gameplay actions. Keyboard uses physical key codes, so QWERTZ/QWERTY layouts behave identically.
	_action("accelerate", [KEY_W], [], [KEY_UP])
	_action("reverse", [KEY_S], [], [KEY_DOWN])
	_action("steer_left", [KEY_A], [], [KEY_LEFT])
	_action("steer_right", [KEY_D], [], [KEY_RIGHT])
	_action("elevator_down", [KEY_Q], [JOY_BUTTON_LEFT_SHOULDER])
	_action("elevator_up", [KEY_E], [JOY_BUTTON_RIGHT_SHOULDER])
	_action("drift", [KEY_SPACE], [JOY_BUTTON_A])
	_action("boost", [KEY_SHIFT], [JOY_BUTTON_X])
	_action("reset_course", [KEY_R], [JOY_BUTTON_Y])
	_action("pause", [KEY_ESCAPE], [JOY_BUTTON_START])
	_joy_axis("accelerate", JOY_AXIS_TRIGGER_RIGHT, 1.0)
	_joy_axis("reverse", JOY_AXIS_TRIGGER_LEFT, 1.0)
	_joy_axis("steer_left", JOY_AXIS_LEFT_X, -1.0)
	_joy_axis("steer_right", JOY_AXIS_LEFT_X, 1.0)

func _ensure_action(action: StringName) -> void:
	if not InputMap.has_action(action):
		InputMap.add_action(action, 0.18)

func _action(action: StringName, keys: Array, buttons: Array = [], alt_keys: Array = []) -> void:
	_ensure_action(action)
	for key in keys:
		var ev := InputEventKey.new()
		ev.physical_keycode = key
		InputMap.action_add_event(action, ev)
	for key in alt_keys:
		var ev := InputEventKey.new()
		ev.physical_keycode = key
		InputMap.action_add_event(action, ev)
	for button in buttons:
		var ev := InputEventJoypadButton.new()
		ev.button_index = button
		InputMap.action_add_event(action, ev)

func _joy_axis(action: StringName, axis: int, value: float) -> void:
	_ensure_action(action)
	var ev := InputEventJoypadMotion.new()
	ev.axis = axis
	ev.axis_value = value
	InputMap.action_add_event(action, ev)

func _load_initial_values() -> void:
	values = _defaults_copy()
	var cfg := ConfigFile.new()
	if cfg.load(config_path) == OK:
		for section in DEFAULTS.keys():
			for key in DEFAULTS[section].keys():
				var fallback = DEFAULTS[section][key]
				var raw = cfg.get_value(section, key, fallback)
				if typeof(raw) == typeof(fallback) or (typeof(fallback) == TYPE_FLOAT and (typeof(raw) == TYPE_INT or typeof(raw) == TYPE_FLOAT)):
					values[section][key] = raw
	_sanitize_values()

func _defaults_copy() -> Dictionary:
	var out := {}
	for section in DEFAULTS.keys():
		out[section] = DEFAULTS[section].duplicate()
	return out

func _sanitize_values() -> void:
	for section in DEFAULTS.keys():
		if not values.has(section) or typeof(values[section]) != TYPE_DICTIONARY:
			values[section] = DEFAULTS[section].duplicate()
		for key in DEFAULTS[section].keys():
			if not values[section].has(key):
				values[section][key] = DEFAULTS[section][key]
	for key in ["master", "music", "sfx"]:
		values.audio[key] = clampf(float(values.audio[key]), 0.0, 1.0)
	if not QUALITY.has(values.video.quality):
		values.video.quality = "high"
	values.video.fullscreen = bool(values.video.fullscreen)
	values.controls.shake = bool(values.controls.shake)
	values.controls.steering_sensitivity = clampf(float(values.controls.steering_sensitivity), 0.5, 1.5)
	values.controls.invert_elevator = bool(values.controls.invert_elevator)

func get_value(section: String, key: String):
	return values[section][key]

func set_value(section: String, key: String, value, save_now: bool = true) -> void:
	if not values.has(section) or not values[section].has(key):
		push_warning("Unknown setting %s/%s" % [section, key])
		return
	values[section][key] = value
	_sanitize_values()
	var quality_changed_now := section == "video" and key == "quality"
	if section == "audio":
		apply_audio()
	elif section == "video":
		_apply_video()
	if quality_changed_now:
		quality_changed.emit(values.video.quality)
	changed.emit()
	if save_now:
		save_settings()

func quality_key() -> String:
	return str(values.video.quality)

func quality() -> Dictionary:
	return QUALITY[quality_key()]

func quality_label(key: String) -> String:
	return str(QUALITY[key].label)

func save_settings() -> void:
	var cfg := ConfigFile.new()
	for section in values.keys():
		for key in values[section].keys():
			cfg.set_value(section, key, values[section][key])
	var err := cfg.save(config_path)
	if err != OK:
		push_warning("Could not save settings to %s (error %d)" % [config_path, err])

func reload_from_disk() -> void:
	_load_initial_values()
	_apply_video()
	apply_audio()
	quality_changed.emit(quality_key())
	changed.emit()

func reset_to_defaults() -> void:
	values = _defaults_copy()
	_sanitize_values()
	_apply_video()
	apply_audio()
	quality_changed.emit(quality_key())
	changed.emit()
	save_settings()

func apply_audio() -> void:
	var audio := get_node_or_null("/root/AudioDirector")
	if audio != null and audio.has_method("apply_volumes"):
		audio.apply_volumes()

func _apply_video() -> void:
	if not is_inside_tree():
		return
	var vp := get_viewport()
	var q := quality()
	vp.scaling_3d_scale = float(q.render_scale)
	vp.msaa_3d = int(q.msaa)
	vp.screen_space_aa = Viewport.SCREEN_SPACE_AA_FXAA if bool(q.fxaa) else Viewport.SCREEN_SPACE_AA_DISABLED
	if DisplayServer.get_name() != "headless":
		var want_fullscreen: bool = bool(values.video.fullscreen)
		var mode := DisplayServer.window_get_mode()
		if want_fullscreen and mode != DisplayServer.WINDOW_MODE_FULLSCREEN:
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)
		elif not want_fullscreen and mode == DisplayServer.WINDOW_MODE_FULLSCREEN:
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
