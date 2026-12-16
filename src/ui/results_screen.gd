extends Control
class_name ResultsScreen

signal retry_requested
signal free_ride_requested
signal title_requested

var _total_label: Label
var _best_lap_label: Label
var _depth_label: Label
var _medal_label: Label
var _medal_badge: MedalBadge
var _lap_labels: Array[Label] = []
var _chips_box: HBoxContainer
var _record_line: Label
var _thresholds_label: Label
var _retry_button: Button
var _free_button: Button
var _title_button: Button
var _built: bool = false

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_STOP
	_build()

func _build() -> void:
	if _built:
		return
	_built = true
	var dim := ColorRect.new()
	dim.color = Color(0.004, 0.016, 0.028, 0.52)
	dim.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(dim)
	UIKit.fill_parent(dim)
	var top_grad := UIKit.make_gradient_rect([Color(0.004, 0.016, 0.028, 0.80), Color(0.004, 0.016, 0.028, 0.0)], [0.0, 1.0], false)
	top_grad.anchor_right = 1.0
	top_grad.anchor_bottom = 0.32
	add_child(top_grad)
	var center := CenterContainer.new()
	center.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(center)
	UIKit.fill_parent(center)
	var panel := UIKit.make_panel(Color(0.014, 0.046, 0.066, 0.94), Color(0.28, 0.92, 1.0, 0.34), 22, 42, 32, true)
	panel.custom_minimum_size = Vector2(1000, 0)
	panel.mouse_filter = Control.MOUSE_FILTER_STOP
	center.add_child(panel)
	var box := UIKit.make_vbox(5)
	panel.add_child(box)
	var header := UIKit.make_hbox(18)
	var head_text := UIKit.make_vbox(2)
	head_text.add_child(UIKit.make_label("LIR-RUNDKURS  ·  ZEITFAHREN", 14, UIKit.CYAN_SOFT, 3, 0.35))
	head_text.add_child(UIKit.make_display_label("ZIEL", 64, UIKit.IVORY, 7, 0.80))
	head_text.add_child(UIKit.make_label("Drei Runden zwischen Wasser, Stille und Flug.", 17, UIKit.MUTED))
	header.add_child(head_text)
	header.add_child(UIKit.make_spacer(0, 0, true))
	var medal_box := UIKit.make_vbox(0, BoxContainer.ALIGNMENT_CENTER)
	_medal_badge = MedalBadge.new()
	medal_box.add_child(_medal_badge)
	_medal_label = UIKit.make_display_label("BRONZE", 22, UIKit.BRONZE, 3, 0.60)
	_medal_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	medal_box.add_child(_medal_label)
	header.add_child(medal_box)
	box.add_child(header)
	box.add_child(UIKit.make_spacer(0, 4))
	box.add_child(UIKit.make_hsep(Color(0.9, 0.95, 0.95, 0.18), 1))
	box.add_child(UIKit.make_spacer(0, 6))

	var time_row := UIKit.make_hbox(28)
	var total_box := UIKit.make_vbox(0)
	total_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	total_box.add_child(UIKit.make_label("GESAMTZEIT", 13, UIKit.MUTED, 3, 0.35))
	_total_label = UIKit.make_display_label("0:00,000", 66, UIKit.IVORY, 2, 0.72, 3)
	total_box.add_child(_total_label)
	time_row.add_child(total_box)
	var side_box := UIKit.make_vbox(4)
	side_box.alignment = BoxContainer.ALIGNMENT_CENTER
	var side_row_1 := UIKit.make_hbox(12)
	side_row_1.add_child(UIKit.make_label("BESTE RUNDE", 12, UIKit.MUTED, 2, 0.3))
	_best_lap_label = UIKit.make_display_label("—:——,———", 26, UIKit.IVORY, 1, 0.55)
	side_row_1.add_child(_best_lap_label)
	side_box.add_child(side_row_1)
	var side_row_2 := UIKit.make_hbox(12)
	side_row_2.add_child(UIKit.make_label("TIEFSTER PUNKT", 12, UIKit.MUTED, 2, 0.3))
	_depth_label = UIKit.make_display_label("0 m", 26, UIKit.GOLD, 1, 0.55)
	side_row_2.add_child(_depth_label)
	side_box.add_child(side_row_2)
	time_row.add_child(side_box)
	box.add_child(time_row)
	box.add_child(UIKit.make_spacer(0, 8))

	var laps_row := UIKit.make_hbox(14)
	for i in 3:
		var lap_v := UIKit.make_vbox(0)
		lap_v.custom_minimum_size = Vector2(280, 0)
		lap_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		lap_v.add_child(UIKit.make_label("RUNDE %d" % (i + 1), 13, UIKit.CYAN_SOFT, 3, 0.35))
		var lap_time := UIKit.make_display_label("—:——,———", 28, UIKit.IVORY, 1, 0.55)
		lap_v.add_child(lap_time)
		_lap_labels.append(lap_time)
		laps_row.add_child(lap_v)
	box.add_child(laps_row)
	box.add_child(UIKit.make_spacer(0, 10))
	box.add_child(UIKit.make_hsep(Color(0.9, 0.95, 0.95, 0.14), 1))
	box.add_child(UIKit.make_spacer(0, 8))
	_chips_box = UIKit.make_hbox(10, BoxContainer.ALIGNMENT_BEGIN)
	box.add_child(_chips_box)
	_record_line = UIKit.make_label("", 15, UIKit.MUTED)
	box.add_child(_record_line)
	_thresholds_label = UIKit.make_label("", 14, UIKit.DIM, 1, 0.25)
	box.add_child(_thresholds_label)
	box.add_child(UIKit.make_spacer(0, 14))
	var buttons := UIKit.make_hbox(14, BoxContainer.ALIGNMENT_CENTER)
	_retry_button = UIKit.make_small_button("NOCHMAL", Vector2(320, 58), 22, true)
	_free_button = UIKit.make_small_button("FREIE FAHRT", Vector2(290, 54), 20)
	_title_button = UIKit.make_small_button("TITEL", Vector2(220, 54), 20)
	buttons.add_child(_retry_button)
	buttons.add_child(_free_button)
	buttons.add_child(_title_button)
	box.add_child(buttons)
	_retry_button.pressed.connect(func() -> void: retry_requested.emit())
	_free_button.pressed.connect(func() -> void: free_ride_requested.emit())
	_title_button.pressed.connect(func() -> void: title_requested.emit())

func _make_chip(text: String, color: Color) -> PanelContainer:
	var chip := PanelContainer.new()
	chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
	chip.add_theme_stylebox_override("panel", UIKit.stylebox(Color(color.r * 0.18, color.g * 0.18, color.b * 0.18, 0.9), Color(color.r, color.g, color.b, 0.75), 1, 8, 14, 6))
	var label := UIKit.make_display_label(text, 15, color, 2, 0.55)
	chip.add_child(label)
	return chip

func open(result: Dictionary, flags: Dictionary, records: SaveData) -> void:
	if not _built:
		_build()
	var total_ms: int = int(result.get("total_ms", 0))
	var best_lap_ms: int = int(result.get("best_lap_ms", 0))
	var medal: String = str(result.get("medal", "bronze"))
	_total_label.text = CourseLayout.format_ms_short(total_ms)
	_best_lap_label.text = CourseLayout.format_ms_short(best_lap_ms)
	_depth_label.text = "%d m" % int(round(float(result.get("top_depth_m", 0.0))))
	_medal_badge.set_medal(medal)
	_medal_label.text = UIKit.medal_label(medal)
	_medal_label.add_theme_color_override("font_color", UIKit.medal_color(medal))
	_medal_badge.queue_redraw()
	var lap_times: Array = result.get("lap_times_ms", [])
	for i in 3:
		if i < lap_times.size():
			_lap_labels[i].text = CourseLayout.format_ms_short(int(lap_times[i]))
		else:
			_lap_labels[i].text = "—:——,———"
	for child in _chips_box.get_children():
		child.queue_free()
	var chips: Array = []
	if bool(flags.get("first_clear", false)):
		chips.append(["ERSTER LAUF", UIKit.CYAN])
	if bool(flags.get("new_best_total", false)):
		chips.append(["NEUE BESTZEIT", UIKit.GOLD])
	if bool(flags.get("new_best_lap", false)):
		chips.append(["NEUE BESTE RUNDE", UIKit.GOLD])
	if bool(flags.get("new_depth", false)):
		chips.append(["NEUER TIEFENREKORD", UIKit.GOLD])
	if bool(flags.get("medal_upgraded", false)):
		chips.append(["MEDAILLE VERBESSERT", UIKit.GOLD])
	for c in chips:
		_chips_box.add_child(_make_chip(str(c[0]), c[1]))
	if chips.is_empty():
		_chips_box.add_child(UIKit.make_label("KEINE NEUEN REKORDE", 14, UIKit.DIM, 2, 0.3))
	if records != null and records.has_best_time():
		_record_line.text = "BESTZEIT LIR-RUNDKURS  ·  %s  ·  %s" % [CourseLayout.format_ms_short(records.best_total_ms), UIKit.medal_label(records.best_medal)]
	else:
		_record_line.text = ""
	_thresholds_label.text = "GOLD ≤ %s   ·   SILBER ≤ %s   ·   BRONZE FÜR JEDES GÜLTIGE ZIEL" % [CourseLayout.format_ms_short(CourseLayout.MEDAL_GOLD_MS), CourseLayout.format_ms_short(CourseLayout.MEDAL_SILVER_MS)]
	visible = true
	_retry_button.grab_focus.call_deferred()

func close() -> void:
	visible = false
	var owner := get_viewport().gui_get_focus_owner()
	if owner != null and is_ancestor_of(owner):
		owner.release_focus()
