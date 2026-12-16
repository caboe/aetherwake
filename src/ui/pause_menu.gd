extends Control
class_name PauseMenu

signal resume_requested
signal restart_requested
signal settings_requested
signal title_requested

var _resume_button: Button
var _restart_button: Button
var _settings_button: Button
var _controls_button: Button
var _title_button: Button
var _controls_panel: VBoxContainer
var _built: bool = false
var _controls_open: bool = false

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_STOP
	process_mode = Node.PROCESS_MODE_ALWAYS
	_build()

func _build() -> void:
	if _built:
		return
	_built = true
	var dim := ColorRect.new()
	dim.color = Color(0.004, 0.016, 0.028, 0.66)
	dim.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(dim)
	UIKit.fill_parent(dim)
	var center := CenterContainer.new()
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(center)
	UIKit.fill_parent(center)
	var panel := UIKit.make_panel(Color(0.014, 0.046, 0.066, 0.94), Color(0.28, 0.92, 1.0, 0.34), 22, 42, 34, true)
	panel.custom_minimum_size = Vector2(600, 0)
	panel.mouse_filter = Control.MOUSE_FILTER_STOP
	center.add_child(panel)
	var box := UIKit.make_vbox(7)
	panel.add_child(box)
	box.add_child(UIKit.make_label("AETHERWAKE  ·  LIR-RUNDKURS", 14, UIKit.CYAN_SOFT, 3, 0.35))
	box.add_child(UIKit.make_display_label("PAUSE", 62, UIKit.IVORY, 7, 0.78))
	box.add_child(UIKit.make_spacer(0, 6))
	box.add_child(UIKit.make_hsep(Color(0.9, 0.95, 0.95, 0.16), 1))
	box.add_child(UIKit.make_spacer(0, 8))
	_resume_button = UIKit.make_button("FORTSETZEN", true, Vector2(516, 60), 24)
	_restart_button = UIKit.make_button("NEUSTART", false, Vector2(516, 54), 22)
	_settings_button = UIKit.make_button("EINSTELLUNGEN", false, Vector2(516, 54), 22)
	_controls_button = UIKit.make_button("STEUERUNG ANZEIGEN", false, Vector2(516, 54), 22)
	_title_button = UIKit.make_button("ZURÜCK ZUM TITEL", false, Vector2(516, 54), 22)
	for b in [_resume_button, _restart_button, _settings_button, _controls_button, _title_button]:
		box.add_child(b)
	_controls_panel = UIKit.make_vbox(4)
	_controls_panel.visible = false
	box.add_child(_controls_panel)
	_controls_panel.add_child(UIKit.make_spacer(0, 4))
	_controls_panel.add_child(UIKit.make_hsep(Color(0.9, 0.95, 0.95, 0.12), 1))
	_controls_panel.add_child(UIKit.make_spacer(0, 4))
	var rows := [
		["W / S", "Gas · Bremse / Rückwärts"],
		["A / D", "Lenken"],
		["Q", "Gedrückt halten: abtauchen / unten bleiben"],
		["Q loslassen", "Auftauchen und automatisch aus dem Wasser springen"],
		["LEERTASTE", "Drift halten (lädt Flow)"],
		["SHIFT", "Boost (verbraucht Flow)"],
		["R", "Auf Kurs zurücksetzen"],
		["ESC", "Pause"],
	]
	for r in rows:
		var row := UIKit.make_hbox(12)
		var key := UIKit.make_label(r[0], 15, UIKit.CYAN, 1, 0.45)
		key.custom_minimum_size = Vector2(118, 0)
		row.add_child(key)
		row.add_child(UIKit.make_label(r[1], 16, Color(0.84, 0.90, 0.92)))
		_controls_panel.add_child(row)
	_controls_panel.add_child(UIKit.make_spacer(0, 4))
	var pad := UIKit.make_label("Gamepad: RT/LT Gas & Bremse · Linker Stick Lenken · LB gedrückt halten: Tauchen (loslassen: Auftrieb) · A Drift · X Boost · Y Reset · Start Pause", 13, UIKit.MUTED, 0, 0.0)
	pad.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_controls_panel.add_child(pad)

	_resume_button.pressed.connect(func() -> void: resume_requested.emit())
	_restart_button.pressed.connect(func() -> void: restart_requested.emit())
	_settings_button.pressed.connect(func() -> void: settings_requested.emit())
	_title_button.pressed.connect(func() -> void: title_requested.emit())
	_controls_button.pressed.connect(_toggle_controls)

func _toggle_controls() -> void:
	_controls_open = not _controls_open
	_controls_panel.visible = _controls_open
	_controls_button.text = "STEUERUNG AUSBLENDEN" if _controls_open else "STEUERUNG ANZEIGEN"

func open() -> void:
	visible = true
	_controls_open = false
	_controls_panel.visible = false
	_controls_button.text = "STEUERUNG ANZEIGEN"
	_resume_button.grab_focus.call_deferred()

func close() -> void:
	visible = false
	var owner := get_viewport().gui_get_focus_owner()
	if owner != null and is_ancestor_of(owner):
		owner.release_focus()
