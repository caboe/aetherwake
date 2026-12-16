extends Control
class_name HUD
## In-race and free-ride heads-up display, including cinematic letterbox,
## intro card, countdown, toasts, warnings and context hints.

var course: CourseLayout
var boat: Boat
var race: RaceDirector
var world: World
var _built: bool = false
var _free_mode: bool = false
var _time: float = 0.0
var _gameplay: MarginContainer
var _info_panel: PanelContainer
var _minimap_panel: PanelContainer
var _bottom_panel: PanelContainer
var _lap_label: Label
var _mode_label: Label
var _timer_label: Label
var _best_header: Label
var _best_value: Label
var _next_gate_label: Label
var _speed_label: Label
var _flow_title: Label
var _flow_value: Label
var _boost_label: Label
var _hint_label: Label
var _controls_summary: Label
var _warning_label: Label
var _toast_box: VBoxContainer
var _minimap: Minimap
var _depth_gauge: DepthGauge
var _flow_bar: FlowBar
var _attitude: AttitudeIndicator
var _letterbox_top: ColorRect
var _letterbox_bottom: ColorRect
var _intro_card: VBoxContainer
var _intro_title: Label
var _intro_subtitle: Label
var _countdown_label: Label
var _countdown_sub: Label
var _countdown_tween: Tween

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE

func setup(course_layout: CourseLayout, boat_ref: Boat, race_ref: RaceDirector, world_ref: World) -> void:
	course = course_layout
	boat = boat_ref
	race = race_ref
	world = world_ref
	if not _built:
		_build()

func _build() -> void:
	if _built:
		return
	_built = true
	_build_gameplay()
	_build_overlays()
	set_gameplay_visible(true)

func _build_gameplay() -> void:
	_gameplay = MarginContainer.new()
	_gameplay.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_gameplay.add_theme_constant_override("margin_left", 48)
	_gameplay.add_theme_constant_override("margin_right", 48)
	_gameplay.add_theme_constant_override("margin_top", 34)
	_gameplay.add_theme_constant_override("margin_bottom", 30)
	add_child(_gameplay)
	UIKit.fill_parent(_gameplay)
	var root_vbox := UIKit.make_vbox(0)
	_gameplay.add_child(root_vbox)

	# --- Top row ------------------------------------------------------------
	var top_row := UIKit.make_hbox(24)
	top_row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	root_vbox.add_child(top_row)
	_info_panel = UIKit.make_panel(Color(0.012, 0.042, 0.062, 0.80), Color(0.28, 0.92, 1.0, 0.24), 18, 24, 16)
	_info_panel.custom_minimum_size = Vector2(404, 0)
	_info_panel.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	top_row.add_child(_info_panel)
	var info_box := UIKit.make_vbox(2)
	_info_panel.add_child(info_box)
	var header_row := UIKit.make_hbox(10)
	_lap_label = UIKit.make_display_label("RUNDE 1 / 3", 20, UIKit.CYAN, 2, 0.55)
	_mode_label = UIKit.make_label("ZEITFAHREN", 12, UIKit.DIM, 2, 0.3)
	header_row.add_child(_lap_label)
	header_row.add_child(UIKit.make_spacer(0, 0, true))
	header_row.add_child(_mode_label)
	info_box.add_child(header_row)
	_timer_label = UIKit.make_display_label("0:00,000", 52, UIKit.IVORY, 1, 0.68)
	_timer_label.custom_minimum_size = Vector2(0, 62)
	_timer_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	info_box.add_child(_timer_label)
	info_box.add_child(UIKit.make_spacer(0, 2))
	info_box.add_child(UIKit.make_hsep(Color(0.9, 0.95, 0.95, 0.16), 1))
	info_box.add_child(UIKit.make_spacer(0, 4))
	var best_row := UIKit.make_hbox(8)
	_best_header = UIKit.make_label("BESTE RUNDE", 12, UIKit.MUTED, 2, 0.3)
	_best_value = UIKit.make_display_label("—:——,———", 22, UIKit.IVORY, 1, 0.55)
	best_row.add_child(_best_header)
	best_row.add_child(UIKit.make_spacer(0, 0, true))
	best_row.add_child(_best_value)
	info_box.add_child(best_row)
	_next_gate_label = UIKit.make_label("TOR 02 · KNOCHENBOGEN", 15, UIKit.CYAN_SOFT, 1, 0.4)
	info_box.add_child(_next_gate_label)

	top_row.add_child(UIKit.make_spacer(0, 0, true))
	_minimap_panel = UIKit.make_panel(Color(0.012, 0.042, 0.062, 0.80), Color(0.28, 0.92, 1.0, 0.24), 18, 14, 12)
	_minimap_panel.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
	_minimap_panel.custom_minimum_size = Vector2(280, 0)
	top_row.add_child(_minimap_panel)
	var map_box := UIKit.make_vbox(6)
	_minimap_panel.add_child(map_box)
	var map_head := UIKit.make_hbox(8)
	map_head.add_child(UIKit.make_label("LIR-ARCHIPEL", 13, UIKit.CYAN_SOFT, 3, 0.35))
	map_head.add_child(UIKit.make_spacer(0, 0, true))
	map_head.add_child(UIKit.make_label("KARTE", 11, UIKit.DIM, 2, 0.25))
	map_box.add_child(map_head)
	_minimap = Minimap.new()
	map_box.add_child(_minimap)
	_minimap.setup(course, boat, race)

	var mid_spacer := Control.new()
	mid_spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	mid_spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	root_vbox.add_child(mid_spacer)

	# --- Bottom row ---------------------------------------------------------
	var bottom_row := UIKit.make_hbox(20)
	bottom_row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	root_vbox.add_child(bottom_row)
	_bottom_panel = UIKit.make_panel(Color(0.012, 0.042, 0.062, 0.82), Color(0.28, 0.92, 1.0, 0.24), 18, 18, 14)
	_bottom_panel.size_flags_vertical = Control.SIZE_SHRINK_END
	bottom_row.add_child(_bottom_panel)
	var bottom_box := UIKit.make_hbox(16)
	_bottom_panel.add_child(bottom_box)
	_depth_gauge = DepthGauge.new()
	bottom_box.add_child(_depth_gauge)
	_depth_gauge.setup(boat)
	var speed_box := UIKit.make_vbox(4)
	speed_box.custom_minimum_size = Vector2(306, 0)
	bottom_box.add_child(speed_box)
	var speed_row := UIKit.make_hbox(10)
	_speed_label = UIKit.make_display_label("0", 82, UIKit.IVORY, 1, 0.72, 4)
	_speed_label.custom_minimum_size = Vector2(188, 0)
	_speed_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_speed_label.vertical_alignment = VERTICAL_ALIGNMENT_BOTTOM
	speed_row.add_child(_speed_label)
	var unit_box := UIKit.make_vbox(0, BoxContainer.ALIGNMENT_END)
	unit_box.size_flags_vertical = Control.SIZE_SHRINK_END
	unit_box.add_child(UIKit.make_label("km/h", 22, UIKit.CYAN_SOFT, 1, 0.4))
	unit_box.add_child(UIKit.make_label("NACRE-7", 11, UIKit.DIM, 2, 0.3))
	speed_row.add_child(unit_box)
	speed_box.add_child(speed_row)
	var flow_row := UIKit.make_hbox(8)
	_flow_title = UIKit.make_label("FLOW", 13, UIKit.CYAN_SOFT, 3, 0.4)
	_flow_value = UIKit.make_label("20 / 100", 13, UIKit.MUTED, 1, 0.25)
	_boost_label = UIKit.make_display_label("BOOST BEREIT", 13, UIKit.GOLD, 2, 0.5)
	flow_row.add_child(_flow_title)
	flow_row.add_child(_flow_value)
	flow_row.add_child(UIKit.make_spacer(0, 0, true))
	flow_row.add_child(_boost_label)
	speed_box.add_child(flow_row)
	_flow_bar = FlowBar.new()
	speed_box.add_child(_flow_bar)
	_flow_bar.setup(boat)
	_attitude = AttitudeIndicator.new()
	speed_box.add_child(_attitude)
	_attitude.setup(boat)

	bottom_row.add_child(UIKit.make_spacer(0, 0, true))
	var hint_panel := UIKit.make_panel(Color(0.012, 0.042, 0.062, 0.60), Color(0.28, 0.92, 1.0, 0.16), 14, 18, 9)
	hint_panel.size_flags_vertical = Control.SIZE_SHRINK_END
	bottom_row.add_child(hint_panel)
	var hint_box := UIKit.make_vbox(6, BoxContainer.ALIGNMENT_END)
	hint_box.size_flags_vertical = Control.SIZE_SHRINK_END
	hint_box.custom_minimum_size = Vector2(628, 0)
	hint_panel.add_child(hint_box)
	_hint_label = UIKit.make_display_label("", 20, UIKit.GOLD, 2, 0.58, 4)
	_hint_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_hint_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_hint_label.custom_minimum_size = Vector2(628, 0)
	hint_box.add_child(_hint_label)
	_controls_summary = UIKit.make_label("Q TAUCHEN · E STEIGEN / SPRUNG · LEER DRIFT · SHIFT BOOST · R RESET", 14, Color(0.84, 0.91, 0.93, 0.92), 1, 0.3, 2)
	_controls_summary.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	hint_box.add_child(_controls_summary)

func _build_overlays() -> void:
	# Toast stack (top center).
	_toast_box = UIKit.make_vbox(8, BoxContainer.ALIGNMENT_BEGIN)
	_toast_box.anchor_left = 0.5
	_toast_box.anchor_right = 0.5
	_toast_box.anchor_top = 0.0
	_toast_box.anchor_bottom = 0.0
	_toast_box.offset_left = -470.0
	_toast_box.offset_right = 470.0
	_toast_box.offset_top = 92.0
	_toast_box.offset_bottom = 300.0
	add_child(_toast_box)
	# Off-course warning.
	_warning_label = UIKit.make_display_label("", 26, UIKit.AMBER, 2, 0.62, 5)
	_warning_label.anchor_left = 0.5
	_warning_label.anchor_right = 0.5
	_warning_label.anchor_top = 0.0
	_warning_label.anchor_bottom = 0.0
	_warning_label.offset_left = -520.0
	_warning_label.offset_right = 520.0
	_warning_label.offset_top = 212.0
	_warning_label.offset_bottom = 260.0
	_warning_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_warning_label.visible = false
	add_child(_warning_label)

	# Letterbox bars.
	_letterbox_top = ColorRect.new()
	_letterbox_top.color = Color(0.005, 0.02, 0.028, 0.90)
	_letterbox_top.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_letterbox_top.anchor_left = 0.0
	_letterbox_top.anchor_right = 1.0
	_letterbox_top.anchor_top = 0.0
	_letterbox_top.anchor_bottom = 0.0
	_letterbox_top.offset_bottom = 84.0
	_letterbox_top.visible = false
	add_child(_letterbox_top)
	_letterbox_bottom = ColorRect.new()
	_letterbox_bottom.color = Color(0.005, 0.02, 0.028, 0.90)
	_letterbox_bottom.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_letterbox_bottom.anchor_left = 0.0
	_letterbox_bottom.anchor_right = 1.0
	_letterbox_bottom.anchor_top = 1.0
	_letterbox_bottom.anchor_bottom = 1.0
	_letterbox_bottom.offset_top = -84.0
	_letterbox_bottom.visible = false
	add_child(_letterbox_bottom)

	# Intro card.
	_intro_card = UIKit.make_vbox(6, BoxContainer.ALIGNMENT_CENTER)
	_intro_card.anchor_left = 0.5
	_intro_card.anchor_right = 0.5
	_intro_card.anchor_top = 1.0
	_intro_card.anchor_bottom = 1.0
	_intro_card.offset_left = -650.0
	_intro_card.offset_right = 650.0
	_intro_card.offset_top = -250.0
	_intro_card.offset_bottom = -112.0
	_intro_card.visible = false
	add_child(_intro_card)
	_intro_title = UIKit.make_display_label("LIR-RUNDKURS", 52, UIKit.IVORY, 6, 0.75, 5)
	_intro_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_intro_card.add_child(_intro_title)
	_intro_subtitle = UIKit.make_label("3 RUNDEN  ·  10 TORE  ·  2 RIFFKÄMME  ·  1 TIEFENAUGE", 18, UIKit.CYAN_SOFT, 3, 0.4, 3)
	_intro_subtitle.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_intro_card.add_child(_intro_subtitle)

	# Countdown.
	_countdown_label = UIKit.make_display_label("3", 196, UIKit.IVORY, 4, 0.85, 10)
	_countdown_label.anchor_left = 0.5
	_countdown_label.anchor_right = 0.5
	_countdown_label.anchor_top = 0.5
	_countdown_label.anchor_bottom = 0.5
	_countdown_label.offset_left = -600.0
	_countdown_label.offset_right = 600.0
	_countdown_label.offset_top = -190.0
	_countdown_label.offset_bottom = 90.0
	_countdown_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_countdown_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	_countdown_label.visible = false
	add_child(_countdown_label)
	_countdown_sub = UIKit.make_label("MACH DICH BEREIT", 20, UIKit.CYAN_SOFT, 5, 0.45, 4)
	_countdown_sub.anchor_left = 0.5
	_countdown_sub.anchor_right = 0.5
	_countdown_sub.anchor_top = 0.5
	_countdown_sub.anchor_bottom = 0.5
	_countdown_sub.offset_left = -400.0
	_countdown_sub.offset_right = 400.0
	_countdown_sub.offset_top = 104.0
	_countdown_sub.offset_bottom = 148.0
	_countdown_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_countdown_sub.visible = false
	add_child(_countdown_sub)

# ---------------------------------------------------------------------------
# Public controls
# ---------------------------------------------------------------------------

func set_gameplay_visible(value: bool) -> void:
	if _gameplay != null:
		_gameplay.visible = value
	if not value:
		if _warning_label != null:
			_warning_label.visible = false

func set_free_mode(value: bool) -> void:
	_free_mode = value

func show_intro_card(title: String = "LIR-RUNDKURS", subtitle: String = "3 RUNDEN  ·  10 TORE  ·  2 RIFFKÄMME  ·  1 TIEFENAUGE") -> void:
	if _intro_card == null:
		return
	_intro_title.text = title
	_intro_subtitle.text = subtitle
	_letterbox_top.visible = true
	_letterbox_bottom.visible = true
	_intro_card.visible = true
	_countdown_label.visible = false
	_countdown_sub.visible = false
	set_gameplay_visible(false)

func set_countdown_phase() -> void:
	if _letterbox_top == null:
		return
	_letterbox_top.visible = true
	_letterbox_bottom.visible = true
	_intro_card.visible = false
	_countdown_label.visible = false
	_countdown_sub.visible = true
	_countdown_sub.text = "MACH DICH BEREIT"
	set_gameplay_visible(true)

func show_countdown(text: String, color: Color = UIKit.IVORY, sub_text: String = "MACH DICH BEREIT") -> void:
	if _countdown_label == null:
		return
	_countdown_label.text = text
	_countdown_label.add_theme_color_override("font_color", color)
	_countdown_label.add_theme_font_size_override("font_size", 152 if text.length() > 1 else 196)
	_countdown_label.visible = true
	_countdown_sub.text = sub_text
	_countdown_sub.visible = true
	_countdown_label.modulate.a = 0.0
	_countdown_label.scale = Vector2(1.12, 1.12)
	_countdown_label.pivot_offset = Vector2(600, 140)
	if _countdown_tween != null and _countdown_tween.is_valid():
		_countdown_tween.kill()
	_countdown_tween = create_tween().set_parallel(true)
	_countdown_tween.tween_property(_countdown_label, "modulate:a", 1.0, 0.14)
	_countdown_tween.tween_property(_countdown_label, "scale", Vector2.ONE, 0.22).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)

func hide_cinematic() -> void:
	if _letterbox_top == null:
		return
	_letterbox_top.visible = false
	_letterbox_bottom.visible = false
	_intro_card.visible = false
	_countdown_label.visible = false
	_countdown_sub.visible = false
	if _countdown_tween != null and _countdown_tween.is_valid():
		_countdown_tween.kill()

func add_toast(text: String, color: Color = UIKit.IVORY, duration: float = 2.2) -> void:
	if _toast_box == null:
		return
	while _toast_box.get_child_count() >= 3:
		var oldest := _toast_box.get_child(0)
		_toast_box.remove_child(oldest)
		oldest.queue_free()
	var panel := PanelContainer.new()
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	panel.add_theme_stylebox_override("panel", UIKit.stylebox(Color(0.012, 0.045, 0.062, 0.88), Color(color.r, color.g, color.b, 0.72), 1, 10, 22, 8))
	var label := UIKit.make_display_label(text, 20, color, 2, 0.52, 0)
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	panel.add_child(label)
	_toast_box.add_child(panel)
	panel.modulate.a = 0.0
	var tw := panel.create_tween()
	tw.tween_property(panel, "modulate:a", 1.0, 0.16)
	tw.tween_interval(duration)
	tw.tween_property(panel, "modulate:a", 0.0, 0.38)
	tw.tween_callback(func() -> void:
		if is_instance_valid(panel):
			panel.queue_free()
	)

func clear_toasts() -> void:
	if _toast_box == null:
		return
	for child in _toast_box.get_children():
		child.queue_free()

# ---------------------------------------------------------------------------
# Per-frame updates
# ---------------------------------------------------------------------------

func _process(delta: float) -> void:
	_time += delta
	if not _built or not visible or boat == null or race == null or course == null:
		return
	if not _gameplay.visible:
		return
	_update_info()
	_update_bottom()
	_update_warning()
	_update_hint()

func _update_info() -> void:
	var elapsed: int = race.elapsed_ms()
	if _free_mode:
		_lap_label.text = "FREIE FAHRT"
		_mode_label.text = "OHNE ZEIT"
		_timer_label.text = "—:——,———"
		_timer_label.add_theme_color_override("font_color", UIKit.MUTED)
		_best_header.text = "TIEFENRINGE"
		var collected: int = 0
		for c in race.rings_collected:
			if c:
				collected += 1
		_best_value.text = "%d / %d" % [collected, course.depth_rings.size()]
		_next_gate_label.text = "TIEFENAUGE · RINGE −35 / −65 / −96 m"
	else:
		_lap_label.text = "RUNDE %d / %d" % [mini(race.lap, race.total_laps), race.total_laps]
		_mode_label.text = "ZEITFAHREN"
		_timer_label.text = CourseLayout.format_ms_short(elapsed)
		_timer_label.add_theme_color_override("font_color", UIKit.IVORY)
		_best_header.text = "BESTE RUNDE"
		_best_value.text = CourseLayout.format_ms_short(race.best_lap_ms) if race.best_lap_ms > 0 else "—:——,———"
		var gate: GateSpec = race.next_gate()
		if race.finished:
			_next_gate_label.text = "ZIEL ERREICHT"
		elif gate != null:
			var suffix: String = " · UNTERWASSER" if gate.submerged else ""
			_next_gate_label.text = "TOR %02d · %s%s" % [gate.index + 1, gate.display_name.to_upper(), suffix]
		else:
			_next_gate_label.text = ""

func _update_bottom() -> void:
	_speed_label.text = "%d" % int(round(boat.speed_ms * 3.6))
	var maximum: float = maxf(boat.tuning.flow_max, 1.0)
	_flow_value.text = "%d / %d" % [int(round(boat.flow)), int(round(maximum))]
	if boat.boost_active:
		_boost_label.text = "BOOST AKTIV"
		_boost_label.add_theme_color_override("font_color", UIKit.CYAN)
	elif boat.flow >= boat.tuning.flow_boost_min:
		_boost_label.text = "BOOST BEREIT"
		_boost_label.add_theme_color_override("font_color", UIKit.GOLD)
	else:
		_boost_label.text = "BOOST LÄDT"
		_boost_label.add_theme_color_override("font_color", UIKit.DIM)
	_flow_title.add_theme_color_override("font_color", UIKit.CYAN if boat.drifting else UIKit.CYAN_SOFT)

func _update_warning() -> void:
	if _warning_label == null:
		return
	var show_warning: bool = (not _free_mode) and race.mode == RaceDirector.MODE_RACE and not race.finished and race.off_course_time >= CourseLayout.OFF_COURSE_WARN_TIME
	if show_warning:
		var seconds_left: float = race.off_course_seconds_left()
		_warning_label.text = "KURS VERLASSEN  ·  RÜCKKEHR IN %.1f s" % seconds_left
		var urgency: float = clampf(1.0 - seconds_left / 2.2, 0.0, 1.0)
		var col: Color = UIKit.AMBER.lerp(UIKit.DANGER, urgency)
		col.a = 0.78 + 0.22 * sin(_time * (6.0 + urgency * 6.0))
		_warning_label.add_theme_color_override("font_color", col)
		_warning_label.visible = true
	else:
		_warning_label.visible = false

func _update_hint() -> void:
	if _hint_label == null:
		return
	var text: String = ""
	var color: Color = UIKit.GOLD
	if boat.mode == Boat.Mode.SUBMERGED and boat.depth_m >= boat.tuning.depth_warning - 2.0:
		text = "TIEFENGRENZE 100 m"
		color = UIKit.AMBER
	elif boat.drifting:
		text = "DRIFT  ·  FLOW +"
		color = UIKit.CYAN
	elif not _free_mode and race.next_gate() != null and not race.finished:
		var s: float = course.nearest_s(boat.render_position())
		var gate4: GateSpec = course.gates[4]
		var d_gate: float = course.delta_s(s, gate4.s)
		if race.next_gate_index == 4 and d_gate > 4.0 and d_gate < 140.0 and boat.mode == Boat.Mode.SURFACE:
			text = "Q: ABTAUCHEN  ·  UNTER DER TAUCHSCHWELLE HINDURCH"
			color = UIKit.GOLD
		else:
			for obs in course.obstacles:
				var d_wall: float = course.delta_s(s, obs.s)
				if d_wall > 4.0 and d_wall < 122.0 and boat.mode == Boat.Mode.SURFACE:
					text = "Q: KURZ ABTAUCHEN  ·  E: ZIEHEN & SPRINGEN"
					color = UIKit.GOLD
					break
	elif _free_mode and boat.mode == Boat.Mode.SUBMERGED:
		text = "E: AUFTAUCHEN  ·  R: ZURÜCKSETZEN"
		color = UIKit.CYAN_SOFT
	_hint_label.text = text
	_hint_label.add_theme_color_override("font_color", color)
	_hint_label.visible = text != ""
