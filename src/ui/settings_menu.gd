extends Control
class_name SettingsMenu

signal closed

var _built: bool = false
var _syncing: bool = false
var _audio_sliders: Dictionary = {}
var _audio_values: Dictionary = {}
var _quality_buttons: Dictionary = {}
var _toggles: Dictionary = {}
var _sensitivity_slider: HSlider
var _sensitivity_value: Label
var _back_button: Button
var _reset_button: Button
var _first_focus: Control

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_STOP
	process_mode = Node.PROCESS_MODE_ALWAYS
	_build()

func _settings_node() -> Node:
	return get_node_or_null("/root/Settings")

func _read(section: String, key: String, fallback):
	var s := _settings_node()
	if s != null:
		return s.call("get_value", section, key)
	return fallback

func _write(section: String, key: String, value) -> void:
	var s := _settings_node()
	if s != null:
		s.call("set_value", section, key, value)

func _build() -> void:
	if _built:
		return
	_built = true
	var dim := ColorRect.new()
	dim.color = Color(0.004, 0.016, 0.028, 0.80)
	dim.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(dim)
	UIKit.fill_parent(dim)
	var center := CenterContainer.new()
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(center)
	UIKit.fill_parent(center)
	var panel := UIKit.make_panel(Color(0.014, 0.046, 0.066, 0.97), Color(0.28, 0.92, 1.0, 0.34), 22, 42, 30, true)
	panel.custom_minimum_size = Vector2(940, 0)
	panel.mouse_filter = Control.MOUSE_FILTER_STOP
	center.add_child(panel)
	var box := UIKit.make_vbox(5)
	panel.add_child(box)
	box.add_child(UIKit.make_label("AETHERWAKE  ·  KONFIGURATION", 14, UIKit.CYAN_SOFT, 3, 0.35))
	box.add_child(UIKit.make_display_label("EINSTELLUNGEN", 48, UIKit.IVORY, 5, 0.74))
	box.add_child(UIKit.make_label("Änderungen werden sofort übernommen und gespeichert.", 16, UIKit.MUTED))
	box.add_child(UIKit.make_spacer(0, 8))

	# --- Sound --------------------------------------------------------------
	box.add_child(_section_header("KLANG"))
	_add_audio_row(box, "Master-Lautstärke", "audio", "master")
	_add_audio_row(box, "Musik", "audio", "music")
	_add_audio_row(box, "Effekte & Ambiente", "audio", "sfx")
	box.add_child(UIKit.make_spacer(0, 6))

	# --- Video --------------------------------------------------------------
	box.add_child(_section_header("BILD & QUALITÄT"))
	var quality_row := UIKit.make_hbox(14)
	var q_label := UIKit.make_label("Qualität", 20, UIKit.IVORY)
	q_label.custom_minimum_size = Vector2(330, 0)
	quality_row.add_child(q_label)
	quality_row.add_child(UIKit.make_spacer(0, 0, true))
	var group := ButtonGroup.new()
	for q in [["low", "NIEDRIG"], ["medium", "MITTEL"], ["high", "HOCH"]]:
		var qb := UIKit.make_toggle(false, 132)
		qb.text = q[1]
		qb.add_theme_font_size_override("font_size", 17)
		qb.button_group = group
		qb.pressed.connect(_on_quality_pressed.bind(q[0]))
		quality_row.add_child(qb)
		_quality_buttons[q[0]] = qb
	box.add_child(quality_row)
	box.add_child(_make_toggle_row("Vollbild", "video", "fullscreen", "fullscreen"))
	box.add_child(UIKit.make_spacer(0, 6))

	# --- Controls -----------------------------------------------------------
	box.add_child(_section_header("STEUERUNG"))
	box.add_child(_make_toggle_row("Kamera-Wackeln", "controls", "shake", "shake"))
	var sens_row := UIKit.make_hbox(14)
	var sens_label := UIKit.make_label("Lenk-Empfindlichkeit", 20, UIKit.IVORY)
	sens_label.custom_minimum_size = Vector2(330, 0)
	sens_row.add_child(sens_label)
	_sensitivity_slider = UIKit.make_slider(50, 150, 5, 100)
	_sensitivity_slider.custom_minimum_size = Vector2(340, 34)
	_sensitivity_slider.value_changed.connect(_on_sensitivity_changed)
	sens_row.add_child(UIKit.make_spacer(0, 0, true))
	sens_row.add_child(_sensitivity_slider)
	_sensitivity_value = UIKit.make_display_label("1,00 ×", 20, UIKit.IVORY, 1, 0.5)
	_sensitivity_value.custom_minimum_size = Vector2(88, 0)
	_sensitivity_value.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	sens_row.add_child(_sensitivity_value)
	box.add_child(sens_row)
	box.add_child(_make_toggle_row("Höhenruder invertieren (Q/E)", "controls", "invert_elevator", "invert"))
	box.add_child(UIKit.make_spacer(0, 4))
	var note := UIKit.make_label("Hinweis: Die Umkehr wirkt nur auf Tastatur Q/E und Gamepad LB/RB, nicht auf den Autopiloten.", 13, UIKit.DIM)
	box.add_child(note)
	box.add_child(UIKit.make_spacer(0, 10))
	box.add_child(UIKit.make_hsep(Color(0.9, 0.95, 0.95, 0.16), 1))
	box.add_child(UIKit.make_spacer(0, 10))
	var footer := UIKit.make_hbox(18)
	_reset_button = UIKit.make_small_button("STANDARDWERTE", Vector2(300, 52), 18)
	_reset_button.pressed.connect(_on_reset_pressed)
	footer.add_child(_reset_button)
	footer.add_child(UIKit.make_spacer(0, 0, true))
	_back_button = UIKit.make_small_button("ZURÜCK", Vector2(260, 52), 20, true)
	_back_button.pressed.connect(_request_close)
	footer.add_child(_back_button)
	box.add_child(footer)

func _section_header(text: String) -> Control:
	var group := UIKit.make_vbox(2)
	group.add_child(UIKit.make_spacer(0, 4))
	group.add_child(UIKit.make_display_label(text, 16, UIKit.CYAN, 4, 0.55))
	group.add_child(UIKit.make_hsep(Color(0.28, 0.92, 1.0, 0.20), 1))
	return group

func _add_audio_row(parent: VBoxContainer, title: String, section: String, key: String) -> void:
	var row := UIKit.make_hbox(14)
	var label := UIKit.make_label(title, 20, UIKit.IVORY)
	label.custom_minimum_size = Vector2(330, 0)
	row.add_child(label)
	var slider := UIKit.make_slider(0, 100, 1, 100)
	slider.value_changed.connect(_on_audio_changed.bind(section, key))
	row.add_child(UIKit.make_spacer(0, 0, true))
	row.add_child(slider)
	var value_label := UIKit.make_display_label("100 %", 20, UIKit.IVORY, 1, 0.5)
	value_label.custom_minimum_size = Vector2(88, 0)
	value_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	row.add_child(value_label)
	parent.add_child(row)
	_audio_sliders[key] = slider
	_audio_values[key] = value_label
	if _first_focus == null:
		_first_focus = slider

func _make_toggle_row(title: String, section: String, key: String, toggle_id: String) -> HBoxContainer:
	var row := UIKit.make_hbox(14)
	var label := UIKit.make_label(title, 20, UIKit.IVORY)
	label.custom_minimum_size = Vector2(330, 0)
	row.add_child(label)
	row.add_child(UIKit.make_spacer(0, 0, true))
	var toggle := UIKit.make_toggle(false, 128)
	toggle.toggled.connect(_on_toggle_changed.bind(section, key, toggle_id))
	row.add_child(toggle)
	_toggles[toggle_id] = toggle
	return row

func _on_audio_changed(value: float, section: String, key: String) -> void:
	if _syncing:
		return
	_write(section, key, value / 100.0)
	if _audio_values.has(key):
		var label: Label = _audio_values[key]
		label.text = "%d %%" % int(round(value))

func _on_sensitivity_changed(value: float) -> void:
	if _syncing:
		return
	_write("controls", "steering_sensitivity", value / 100.0)
	_update_sensitivity_label(value)

func _update_sensitivity_label(value: float) -> void:
	var text: String = ("%.2f" % (value / 100.0)).replace(".", ",")
	_sensitivity_value.text = text + " ×"

func _on_toggle_changed(pressed: bool, section: String, key: String, toggle_id: String) -> void:
	if _syncing:
		return
	var toggle: Button = _toggles.get(toggle_id)
	if toggle != null:
		toggle.text = "AN" if pressed else "AUS"
	_write(section, key, pressed)

func _on_quality_pressed(key: String) -> void:
	if _syncing:
		return
	_write("video", "quality", key)

func _on_reset_pressed() -> void:
	var s := _settings_node()
	if s != null and s.has_method("reset_to_defaults"):
		s.call("reset_to_defaults")
	_refresh()

func _refresh() -> void:
	_syncing = true
	for key in _audio_sliders.keys():
		var value: float = float(_read("audio", key, 0.8)) * 100.0
		var slider: HSlider = _audio_sliders[key]
		slider.value = value
		var label: Label = _audio_values[key]
		label.text = "%d %%" % int(round(value))
	var quality: String = str(_read("video", "quality", "high"))
	for key in _quality_buttons.keys():
		var qb: Button = _quality_buttons[key]
		qb.button_pressed = key == quality
	var fullscreen_toggle: Button = _toggles.get("fullscreen")
	if fullscreen_toggle != null:
		var fs: bool = bool(_read("video", "fullscreen", false))
		fullscreen_toggle.button_pressed = fs
		fullscreen_toggle.text = "AN" if fs else "AUS"
	var shake_toggle: Button = _toggles.get("shake")
	if shake_toggle != null:
		var v: bool = bool(_read("controls", "shake", true))
		shake_toggle.button_pressed = v
		shake_toggle.text = "AN" if v else "AUS"
	var invert_toggle: Button = _toggles.get("invert")
	if invert_toggle != null:
		var v2: bool = bool(_read("controls", "invert_elevator", false))
		invert_toggle.button_pressed = v2
		invert_toggle.text = "AN" if v2 else "AUS"
	var sens: float = float(_read("controls", "steering_sensitivity", 1.0)) * 100.0
	if _sensitivity_slider != null:
		_sensitivity_slider.value = sens
		_update_sensitivity_label(sens)
	_syncing = false

func open() -> void:
	_refresh()
	visible = true
	var focus_target: Control = _first_focus if _first_focus != null else _back_button
	if focus_target != null:
		focus_target.grab_focus.call_deferred()

func close() -> void:
	visible = false
	var owner := get_viewport().gui_get_focus_owner()
	if owner != null and is_ancestor_of(owner):
		owner.release_focus()

func _request_close() -> void:
	close()
	closed.emit()

func _input(event: InputEvent) -> void:
	if not visible:
		return
	if event.is_action_pressed("ui_cancel") or event.is_action_pressed("pause"):
		get_viewport().set_input_as_handled()
		_request_close()
