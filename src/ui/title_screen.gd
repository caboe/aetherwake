extends Control
class_name TitleScreen

signal start_race_requested
signal start_free_ride_requested
signal settings_requested
signal quit_requested

var start_button: Button
var free_button: Button
var settings_button: Button
var quit_button: Button
var _buttons: Array[Button] = []
var _time_label: Label
var _medal_label: Label
var _depth_label: Label
var _streak: ColorRect
var _t: float = 0.0
var _built: bool = false

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_build()

func _build() -> void:
	if _built:
		return
	_built = true
	# Cinematic gradients keep the menu legible while the live diorama stays visible.
	var left_grad := UIKit.make_gradient_rect(
		[Color(0.006, 0.025, 0.042, 0.94), Color(0.006, 0.025, 0.042, 0.72), Color(0.006, 0.025, 0.042, 0.0)],
		[0.0, 0.52, 1.0], true)
	left_grad.anchor_left = 0.0
	left_grad.anchor_top = 0.0
	left_grad.anchor_right = 0.70
	left_grad.anchor_bottom = 1.0
	left_grad.offset_left = 0.0
	left_grad.offset_top = 0.0
	left_grad.offset_right = 0.0
	left_grad.offset_bottom = 0.0
	add_child(left_grad)
	var bottom_grad := UIKit.make_gradient_rect(
		[Color(0.006, 0.025, 0.042, 0.0), Color(0.006, 0.025, 0.042, 0.86)],
		[0.0, 1.0], false)
	bottom_grad.anchor_left = 0.0
	bottom_grad.anchor_top = 0.72
	bottom_grad.anchor_right = 1.0
	bottom_grad.anchor_bottom = 1.0
	add_child(bottom_grad)

	# --- Wordmark block -----------------------------------------------------
	var brand := UIKit.make_vbox(6)
	brand.anchor_left = 0.0
	brand.anchor_top = 0.0
	brand.anchor_right = 0.0
	brand.anchor_bottom = 0.0
	brand.offset_left = 108.0
	brand.offset_top = 72.0
	brand.offset_right = 1280.0
	brand.offset_bottom = 470.0
	add_child(brand)
	var eyebrow := UIKit.make_label("HYDROJET-ZEITFAHREN  ·  LIR-ARCHIPEL", 17, UIKit.CYAN_SOFT, 4, 0.35)
	brand.add_child(eyebrow)
	brand.add_child(UIKit.make_spacer(0, 6))
	var word_row := UIKit.make_hbox(0)
	var word_left := UIKit.make_display_label("AETHER", 112, UIKit.IVORY, 8, 0.82, 5)
	var word_right := UIKit.make_display_label("WAKE", 112, UIKit.CYAN, 8, 0.82, 5)
	word_row.add_child(word_left)
	word_row.add_child(word_right)
	brand.add_child(word_row)
	var subtitle_row := UIKit.make_hbox(16)
	var sub_line := ColorRect.new()
	sub_line.color = Color(1.0, 0.82, 0.50, 0.85)
	sub_line.custom_minimum_size = Vector2(58, 2)
	sub_line.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	sub_line.mouse_filter = Control.MOUSE_FILTER_IGNORE
	subtitle_row.add_child(sub_line)
	subtitle_row.add_child(UIKit.make_label("DIE GLASTIDEN", 25, UIKit.GOLD, 7, 0.45))
	subtitle_row.add_child(UIKit.make_label("·  NACRE-7", 20, UIKit.MUTED, 3, 0.3))
	brand.add_child(subtitle_row)
	brand.add_child(UIKit.make_spacer(0, 18))
	var tagline := UIKit.make_label("Drei Runden zwischen Rosenquarz, offener See und einem Himmel mit zwei Monden.", 21, Color(0.80, 0.87, 0.89))
	brand.add_child(tagline)
	brand.add_child(UIKit.make_spacer(0, 8))
	var tagline2 := UIKit.make_label("Tauche unter die Tauchschwelle. Spring über die Riffkämme. Finde deine Linie.", 19, UIKit.MUTED)
	brand.add_child(tagline2)

	# --- Main menu ----------------------------------------------------------
	var menu := UIKit.make_vbox(12)
	menu.anchor_left = 0.0
	menu.anchor_top = 0.0
	menu.anchor_right = 0.0
	menu.anchor_bottom = 0.0
	menu.offset_left = 112.0
	menu.offset_top = 545.0
	menu.offset_right = 530.0
	menu.offset_bottom = 920.0
	add_child(menu)
	start_button = UIKit.make_button("ZEITFAHREN", true, Vector2(408, 66), 26)
	free_button = UIKit.make_button("FREIE FAHRT", false, Vector2(408, 58), 23)
	settings_button = UIKit.make_button("EINSTELLUNGEN", false, Vector2(408, 58), 23)
	quit_button = UIKit.make_button("BEENDEN", false, Vector2(408, 58), 23)
	_buttons = [start_button, free_button, settings_button, quit_button]
	menu.add_child(start_button)
	menu.add_child(free_button)
	menu.add_child(settings_button)
	menu.add_child(quit_button)
	start_button.pressed.connect(func() -> void: start_race_requested.emit())
	free_button.pressed.connect(func() -> void: start_free_ride_requested.emit())
	settings_button.pressed.connect(func() -> void: settings_requested.emit())
	quit_button.pressed.connect(func() -> void: quit_requested.emit())

	# --- Record card --------------------------------------------------------
	var card := UIKit.make_panel(Color(0.016, 0.050, 0.070, 0.80), Color(0.28, 0.92, 1.0, 0.30), 16, 24, 18, true)
	card.mouse_filter = Control.MOUSE_FILTER_IGNORE
	card.anchor_left = 1.0
	card.anchor_top = 0.0
	card.anchor_right = 1.0
	card.anchor_bottom = 0.0
	card.offset_left = -438.0
	card.offset_top = 56.0
	card.offset_right = -64.0
	card.offset_bottom = 56.0
	add_child(card)
	var card_box := UIKit.make_vbox(6)
	card.add_child(card_box)
	var card_head := UIKit.make_hbox(8, BoxContainer.ALIGNMENT_CENTER)
	card_head.add_child(UIKit.make_label("REKORD  ·  LIR-RUNDKURS", 14, UIKit.CYAN_SOFT, 3, 0.35))
	card_head.add_child(UIKit.make_spacer(0, 0, true))
	card_head.add_child(UIKit.make_label("3 RUNDEN", 13, UIKit.DIM, 2, 0.3))
	card_box.add_child(card_head)
	var time_row := UIKit.make_hbox(10)
	_time_label = UIKit.make_display_label("—:——", 40, UIKit.IVORY, 2, 0.65)
	_medal_label = UIKit.make_label("NOCH KEIN LAUF", 13, UIKit.MUTED, 2, 0.35)
	_medal_label.size_flags_vertical = Control.SIZE_SHRINK_END
	time_row.add_child(_time_label)
	time_row.add_child(_medal_label)
	card_box.add_child(time_row)
	card_box.add_child(UIKit.make_hsep(Color(0.9, 0.95, 0.95, 0.14), 1))
	var depth_row := UIKit.make_hbox(8)
	depth_row.add_child(UIKit.make_label("TIEFENREKORD", 13, UIKit.MUTED, 2, 0.3))
	depth_row.add_child(UIKit.make_spacer(0, 0, true))
	_depth_label = UIKit.make_label("0 m", 20, UIKit.GOLD, 1, 0.55)
	depth_row.add_child(_depth_label)
	card_box.add_child(depth_row)

	# --- Footer controls ----------------------------------------------------
	var footer := UIKit.make_hbox(24)
	footer.anchor_left = 0.0
	footer.anchor_top = 1.0
	footer.anchor_right = 0.0
	footer.anchor_bottom = 1.0
	footer.offset_left = 112.0
	footer.offset_top = -66.0
	footer.offset_right = 1400.0
	footer.offset_bottom = -30.0
	add_child(footer)
	var hints := [["W / S", "Gas"], ["A / D", "Lenken"], ["Q", "Tauchen"], ["E", "Steigen / Sprung"], ["LEER", "Drift"], ["SHIFT", "Boost"]]
	for h in hints:
		footer.add_child(UIKit.make_key_hint(h[0], h[1]))
	var version := UIKit.make_label("AETHERWAKE  ·  VERTIKALSCHNITT 1.0", 14, Color(0.72, 0.82, 0.86, 0.65), 2, 0.25)
	version.anchor_left = 1.0
	version.anchor_top = 1.0
	version.anchor_right = 1.0
	version.anchor_bottom = 1.0
	version.offset_left = -430.0
	version.offset_top = -54.0
	version.offset_right = -64.0
	version.offset_bottom = -30.0
	version.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	add_child(version)
	# A small animated accent strip under the menu.
	_streak = ColorRect.new()
	_streak.color = Color(0.28, 0.92, 1.0, 0.8)
	_streak.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_streak.anchor_left = 0.0
	_streak.anchor_top = 0.0
	_streak.anchor_right = 0.0
	_streak.anchor_bottom = 0.0
	_streak.offset_left = 112.0
	_streak.offset_top = 526.0
	_streak.offset_right = 292.0
	_streak.offset_bottom = 528.0
	add_child(_streak)

func _process(delta: float) -> void:
	_t += delta
	if _streak != null and is_visible_in_tree():
		var alpha: float = 0.55 + 0.35 * sin(_t * 2.1)
		_streak.color = Color(0.28, 0.92, 1.0, alpha)
		_streak.offset_right = 292.0 + 42.0 * (0.5 + 0.5 * sin(_t * 1.3))

func set_records(records: SaveData) -> void:
	if records == null:
		return
	if records.has_best_time():
		_time_label.text = CourseLayout.format_ms_short(records.best_total_ms)
		_time_label.add_theme_color_override("font_color", UIKit.IVORY)
		_medal_label.text = UIKit.medal_label(records.best_medal)
		_medal_label.add_theme_color_override("font_color", UIKit.medal_color(records.best_medal))
	else:
		_time_label.text = "—:——"
		_time_label.add_theme_color_override("font_color", UIKit.MUTED)
		_medal_label.text = "NOCH KEIN LAUF"
		_medal_label.add_theme_color_override("font_color", UIKit.MUTED)
	if records.best_depth_m > 0.5:
		_depth_label.text = "%d m" % int(round(records.best_depth_m))
	else:
		_depth_label.text = "0 m"

func focus_first() -> void:
	if start_button != null:
		start_button.grab_focus()

func set_interactive(enabled: bool) -> void:
	for b in _buttons:
		if b != null:
			b.disabled = not enabled
	if enabled:
		focus_first()
	else:
		var owner := get_viewport().gui_get_focus_owner()
		if owner != null:
			owner.release_focus()
