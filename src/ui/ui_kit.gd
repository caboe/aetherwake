extends RefCounted
class_name UIKit
## Shared visual language for all AETHERWAKE screens.

const BG_DEEP := Color(0.010, 0.032, 0.050)
const GLASS := Color(0.018, 0.055, 0.080, 0.82)
const GLASS_SOFT := Color(0.025, 0.070, 0.095, 0.62)
const GLASS_DARK := Color(0.012, 0.040, 0.060, 0.90)
const IVORY := Color(0.93, 0.95, 0.93)
const MUTED := Color(0.62, 0.74, 0.79)
const DIM := Color(0.40, 0.52, 0.58)
const CYAN := Color(0.28, 0.92, 1.0)
const CYAN_SOFT := Color(0.45, 0.82, 0.90)
const CYAN_DIM := Color(0.16, 0.48, 0.55)
const GOLD := Color(1.0, 0.82, 0.50)
const AMBER := Color(1.0, 0.68, 0.32)
const DANGER := Color(1.0, 0.42, 0.34)
const SILVER := Color(0.78, 0.84, 0.88)
const BRONZE := Color(0.84, 0.56, 0.34)
const WHITE := Color(1, 1, 1)

static var _fonts: Dictionary = {}

static func display_font(spacing: int = 4, embolden: float = 0.55) -> Font:
	var key: String = "d_%d_%.2f" % [spacing, embolden]
	if _fonts.has(key):
		return _fonts[key]
	var f := FontVariation.new()
	f.base_font = ThemeDB.fallback_font
	f.spacing_glyph = spacing
	f.spacing_space = maxi(1, int(round(float(spacing) * 0.5)))
	f.variation_embolden = embolden
	_fonts[key] = f
	return f

static func body_font(spacing: int = 0, embolden: float = 0.0) -> Font:
	var key: String = "b_%d_%.2f" % [spacing, embolden]
	if _fonts.has(key):
		return _fonts[key]
	var f := FontVariation.new()
	f.base_font = ThemeDB.fallback_font
	f.spacing_glyph = spacing
	f.spacing_space = 0
	f.variation_embolden = embolden
	_fonts[key] = f
	return f

static func make_label(text: String, size: int = 22, color: Color = IVORY, spacing: int = 0, embolden: float = 0.0, outline: int = 0) -> Label:
	var label := Label.new()
	label.text = text
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	label.add_theme_font_override("font", body_font(spacing, embolden) if spacing == 0 else display_font(spacing, embolden))
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", color)
	if outline > 0:
		label.add_theme_constant_override("outline_size", outline)
		label.add_theme_color_override("font_outline_color", Color(0.0, 0.02, 0.035, 0.8))
	return label

static func make_display_label(text: String, size: int = 48, color: Color = IVORY, spacing: int = 4, embolden: float = 0.62, outline: int = 0) -> Label:
	var label := Label.new()
	label.text = text
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	label.add_theme_font_override("font", display_font(spacing, embolden))
	label.add_theme_font_size_override("font_size", size)
	label.add_theme_color_override("font_color", color)
	if outline > 0:
		label.add_theme_constant_override("outline_size", outline)
		label.add_theme_color_override("font_outline_color", Color(0.0, 0.02, 0.035, 0.82))
	return label

static func stylebox(bg: Color, border: Color = Color.TRANSPARENT, border_width: int = 0, radius: int = 14, pad_x: int = 24, pad_y: int = 16, shadow: bool = false) -> StyleBoxFlat:
	var s := StyleBoxFlat.new()
	s.bg_color = bg
	s.border_color = border
	s.set_border_width_all(border_width)
	s.set_corner_radius_all(radius)
	s.content_margin_left = pad_x
	s.content_margin_right = pad_x
	s.content_margin_top = pad_y
	s.content_margin_bottom = pad_y
	if shadow:
		s.shadow_color = Color(0.0, 0.01, 0.02, 0.5)
		s.shadow_size = 18
		s.shadow_offset = Vector2(0, 8)
	return s

static func panel_style(pad_x: int = 24, pad_y: int = 18, radius: int = 16, alpha: float = 0.82, border_alpha: float = 0.28) -> StyleBoxFlat:
	return stylebox(Color(GLASS.r, GLASS.g, GLASS.b, alpha), Color(CYAN.r, CYAN.g, CYAN.b, border_alpha), 1, radius, pad_x, pad_y)

static func make_panel(bg: Color = GLASS, border: Color = Color(0.28, 0.92, 1.0, 0.25), radius: int = 16, pad_x: int = 24, pad_y: int = 18, shadow: bool = false) -> PanelContainer:
	var panel := PanelContainer.new()
	panel.add_theme_stylebox_override("panel", stylebox(bg, border, 1 if border.a > 0.001 else 0, radius, pad_x, pad_y, shadow))
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return panel

static func _button_style(bg: Color, border: Color, border_width: int, pad_left: int = 26, pad_right: int = 26, pad_top: int = 14, pad_bottom: int = 14) -> StyleBoxFlat:
	return stylebox(bg, border, border_width, 12, 0, 0) if false else _button_style_inner(bg, border, border_width, pad_left, pad_right, pad_top, pad_bottom)

static func _button_style_inner(bg: Color, border: Color, border_width: int, pad_left: int, pad_right: int, pad_top: int, pad_bottom: int) -> StyleBoxFlat:
	var s := StyleBoxFlat.new()
	s.bg_color = bg
	s.border_color = border
	s.border_width_left = border_width
	s.border_width_right = border_width
	s.border_width_top = border_width
	s.border_width_bottom = border_width
	s.set_corner_radius_all(12)
	s.content_margin_left = pad_left
	s.content_margin_right = pad_right
	s.content_margin_top = pad_top
	s.content_margin_bottom = pad_bottom
	return s

static func make_button(text: String, primary: bool = false, min_size: Vector2 = Vector2(380, 60), size: int = 24, align_left: bool = true) -> Button:
	var b := Button.new()
	b.text = text
	b.focus_mode = Control.FOCUS_ALL
	b.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	b.custom_minimum_size = min_size
	b.alignment = HORIZONTAL_ALIGNMENT_LEFT if align_left else HORIZONTAL_ALIGNMENT_CENTER
	b.add_theme_font_override("font", display_font(4, 0.55))
	b.add_theme_font_size_override("font_size", size)
	if primary:
		b.add_theme_stylebox_override("normal", _button_style_inner(Color(0.06, 0.22, 0.27, 0.92), Color(0.28, 0.92, 1.0, 0.7), 1, 30, 26, 15, 15))
		b.add_theme_stylebox_override("hover", _button_style_inner(Color(0.09, 0.32, 0.38, 0.97), Color(0.50, 0.97, 1.0, 0.95), 2, 30, 26, 15, 15))
		b.add_theme_stylebox_override("pressed", _button_style_inner(Color(0.12, 0.42, 0.47, 1.0), Color(0.65, 0.98, 1.0, 1.0), 2, 30, 26, 15, 15))
		b.add_theme_stylebox_override("focus", _button_style_inner(Color(0.10, 0.36, 0.42, 0.35), Color(0.75, 0.98, 1.0, 1.0), 2, 30, 26, 15, 15))
		b.add_theme_color_override("font_color", IVORY)
		b.add_theme_color_override("font_hover_color", WHITE)
		b.add_theme_color_override("font_pressed_color", WHITE)
		b.add_theme_color_override("font_focus_color", WHITE)
	else:
		b.add_theme_stylebox_override("normal", _button_style_inner(Color(0.02, 0.06, 0.085, 0.66), Color(0.28, 0.92, 1.0, 0.18), 1, 28, 26, 13, 13))
		b.add_theme_stylebox_override("hover", _button_style_inner(Color(0.04, 0.12, 0.155, 0.88), Color(0.28, 0.92, 1.0, 0.65), 1, 28, 26, 13, 13))
		b.add_theme_stylebox_override("pressed", _button_style_inner(Color(0.07, 0.21, 0.255, 0.96), Color(0.50, 0.97, 1.0, 0.9), 1, 28, 26, 13, 13))
		b.add_theme_stylebox_override("focus", _button_style_inner(Color(0.04, 0.14, 0.18, 0.35), Color(0.55, 0.96, 1.0, 1.0), 2, 28, 26, 13, 13))
		b.add_theme_color_override("font_color", Color(0.85, 0.91, 0.92))
		b.add_theme_color_override("font_hover_color", WHITE)
		b.add_theme_color_override("font_pressed_color", WHITE)
		b.add_theme_color_override("font_focus_color", WHITE)
	b.add_theme_color_override("font_disabled_color", DIM)
	b.add_theme_constant_override("outline_size", 0)
	wire_button_sfx(b)
	return b

static func make_small_button(text: String, min_size: Vector2 = Vector2(260, 48), size: int = 20, primary: bool = false) -> Button:
	return make_button(text, primary, min_size, size, false)

static func _ui_sound(sfx_name: String) -> void:
	var loop := Engine.get_main_loop()
	if loop is SceneTree:
		var audio = (loop as SceneTree).root.get_node_or_null("AudioDirector")
		if audio != null:
			audio.call("play_sfx", sfx_name, -12.0, 1.0, true)

static func wire_button_sfx(button: BaseButton, click_sound: String = "ui_click") -> void:
	button.focus_entered.connect(func() -> void: _ui_sound("ui_hover"))
	button.mouse_entered.connect(func() -> void:
		if not button.disabled:
			_ui_sound("ui_hover")
	)
	button.pressed.connect(func() -> void: _ui_sound(click_sound))

static func make_hsep(color: Color = Color(0.93, 0.95, 0.93, 0.16), height: int = 1) -> ColorRect:
	var rect := ColorRect.new()
	rect.color = color
	rect.custom_minimum_size = Vector2(0, height)
	rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return rect

static func make_spacer(width: int = 0, height: int = 0, expand: bool = false) -> Control:
	var c := Control.new()
	c.custom_minimum_size = Vector2(width, height)
	c.mouse_filter = Control.MOUSE_FILTER_IGNORE
	if expand:
		c.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		c.size_flags_vertical = Control.SIZE_EXPAND_FILL
	return c

static func make_hbox(separation: int = 12, alignment: int = BoxContainer.ALIGNMENT_BEGIN) -> HBoxContainer:
	var box := HBoxContainer.new()
	box.add_theme_constant_override("separation", separation)
	box.alignment = alignment
	box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return box

static func make_vbox(separation: int = 10, alignment: int = BoxContainer.ALIGNMENT_BEGIN) -> VBoxContainer:
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", separation)
	box.alignment = alignment
	box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return box

static func make_margins(control: Control, left: int, top: int, right: int, bottom: int) -> MarginContainer:
	var m := MarginContainer.new()
	m.add_theme_constant_override("margin_left", left)
	m.add_theme_constant_override("margin_top", top)
	m.add_theme_constant_override("margin_right", right)
	m.add_theme_constant_override("margin_bottom", bottom)
	m.mouse_filter = Control.MOUSE_FILTER_IGNORE
	m.add_child(control)
	return m

static func fill_parent(control: Control) -> void:
	control.set_anchors_preset(Control.PRESET_FULL_RECT)
	control.offset_left = 0.0
	control.offset_top = 0.0
	control.offset_right = 0.0
	control.offset_bottom = 0.0

static func make_gradient_rect(colors: Array, offsets: Array = [], horizontal: bool = true, full_rect: bool = true) -> TextureRect:
	var gradient := Gradient.new()
	var cols := PackedColorArray()
	for c in colors:
		cols.append(c)
	gradient.colors = cols
	if offsets.size() == colors.size():
		gradient.offsets = PackedFloat32Array(offsets)
	gradient.interpolation_mode = Gradient.GRADIENT_INTERPOLATE_CUBIC
	var gt := GradientTexture2D.new()
	gt.gradient = gradient
	gt.width = 512
	gt.height = 128 if horizontal else 512
	gt.fill = GradientTexture2D.FILL_LINEAR
	gt.fill_from = Vector2(0, 0.5) if horizontal else Vector2(0.5, 0)
	gt.fill_to = Vector2(1, 0.5) if horizontal else Vector2(0.5, 1)
	var rect := TextureRect.new()
	rect.texture = gt
	rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	rect.stretch_mode = TextureRect.STRETCH_SCALE
	rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return rect

static func make_key_hint(key: String, text: String) -> HBoxContainer:
	var box := make_hbox(8)
	box.add_child(make_label(key, 16, CYAN, 1, 0.4))
	box.add_child(make_label(text, 16, MUTED))
	return box

static func make_slider(min_value: float, max_value: float, step: float, value: float) -> HSlider:
	var slider := HSlider.new()
	slider.min_value = min_value
	slider.max_value = max_value
	slider.step = step
	slider.value = value
	slider.custom_minimum_size = Vector2(320, 34)
	slider.focus_mode = Control.FOCUS_ALL
	var track := stylebox(Color(0.5, 0.75, 0.8, 0.18), Color.TRANSPARENT, 0, 6, 0, 5)
	slider.add_theme_stylebox_override("slider", track)
	var fill := stylebox(Color(0.25, 0.88, 0.96, 0.9), Color.TRANSPARENT, 0, 6, 0, 5)
	slider.add_theme_stylebox_override("grabber_area", fill)
	slider.add_theme_stylebox_override("grabber_area_highlight", stylebox(Color(0.5, 0.96, 1.0, 1.0), Color.TRANSPARENT, 0, 6, 0, 5))
	return slider

static func make_toggle(active: bool, min_width: int = 128) -> Button:
	var b := Button.new()
	b.toggle_mode = true
	b.button_pressed = active
	b.text = "AN" if active else "AUS"
	b.custom_minimum_size = Vector2(min_width, 44)
	b.focus_mode = Control.FOCUS_ALL
	b.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	b.alignment = HORIZONTAL_ALIGNMENT_CENTER
	b.add_theme_font_override("font", display_font(2, 0.5))
	b.add_theme_font_size_override("font_size", 18)
	b.add_theme_stylebox_override("normal", _button_style_inner(Color(0.03, 0.09, 0.12, 0.8), Color(0.5, 0.75, 0.8, 0.25), 1, 16, 16, 8, 8))
	b.add_theme_stylebox_override("hover", _button_style_inner(Color(0.05, 0.14, 0.18, 0.9), Color(0.28, 0.92, 1.0, 0.6), 1, 16, 16, 8, 8))
	b.add_theme_stylebox_override("pressed", _button_style_inner(Color(0.08, 0.30, 0.35, 0.96), Color(0.40, 0.96, 1.0, 0.85), 1, 16, 16, 8, 8))
	b.add_theme_stylebox_override("hover_pressed", _button_style_inner(Color(0.10, 0.36, 0.42, 0.98), Color(0.55, 0.98, 1.0, 0.95), 1, 16, 16, 8, 8))
	b.add_theme_stylebox_override("focus", _button_style_inner(Color(0.06, 0.18, 0.22, 0.3), Color(0.65, 0.97, 1.0, 1.0), 2, 16, 16, 8, 8))
	b.add_theme_color_override("font_color", MUTED)
	b.add_theme_color_override("font_pressed_color", IVORY)
	b.add_theme_color_override("font_hover_color", IVORY)
	b.add_theme_color_override("font_hover_pressed_color", WHITE)
	b.add_theme_color_override("font_focus_color", WHITE)
	wire_button_sfx(b)
	return b

static func format_pct(value: float) -> String:
	return "%d %%" % int(round(value * 100.0))

static func medal_color(medal: String) -> Color:
	match medal:
		"gold": return GOLD
		"silver": return SILVER
		"bronze": return BRONZE
		_: return MUTED

static func medal_label(medal: String) -> String:
	match medal:
		"gold": return "GOLD"
		"silver": return "SILBER"
		"bronze": return "BRONZE"
		_: return "—"
