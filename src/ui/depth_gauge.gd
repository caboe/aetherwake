extends Control
class_name DepthGauge
## Vertical depth/altitude scale with a live marker (0 m at the waterline, down to -100 m).

var boat: Boat
var _time: float = 0.0

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	custom_minimum_size = Vector2(112, 226)

func setup(boat_ref: Boat) -> void:
	boat = boat_ref

func _process(delta: float) -> void:
	_time += delta
	queue_redraw()

func _draw() -> void:
	var title_font: Font = UIKit.display_font(2, 0.4)
	var value_font: Font = UIKit.display_font(1, 0.6)
	var tick_font: Font = UIKit.body_font(0, 0.0)
	var w: float = size.x
	var bar_x: float = w - 20.0
	var top: float = 70.0
	var bottom: float = size.y - 12.0
	var depth_limit: float = 100.0
	var warning_depth: float = 85.0
	if boat != null:
		depth_limit = boat.tuning.depth_limit
		warning_depth = boat.tuning.depth_warning
	draw_string(title_font, Vector2(0, 14), "TIEFE", HORIZONTAL_ALIGNMENT_LEFT, -1, 12, UIKit.MUTED)
	var depth: float = boat.depth_m if boat != null else 0.0
	var altitude: float = boat.altitude_m if boat != null else 0.0
	var below: bool = depth > 0.05
	var value_text: String = "0 m"
	var value_color: Color = UIKit.IVORY
	if below:
		value_text = "−%d m" % int(round(depth))
		if depth >= warning_depth:
			var pulse: float = 0.65 + 0.35 * sin(_time * 7.0)
			value_color = UIKit.AMBER.lerp(UIKit.DANGER, clampf((depth - warning_depth) / 15.0, 0.0, 1.0)) * pulse
		elif depth > 1.0:
			value_color = UIKit.CYAN
	elif altitude > 0.1:
		value_text = "+%d m" % int(round(altitude))
		value_color = UIKit.GOLD
	draw_string(value_font, Vector2(0, 42), value_text, HORIZONTAL_ALIGNMENT_LEFT, w, 25, value_color)

	# Scale.
	draw_line(Vector2(bar_x, top), Vector2(bar_x, bottom), Color(0.55, 0.80, 0.85, 0.30), 3.0)
	var max_depth: float = depth_limit
	for d in [0, 25, 50, 75, 100]:
		if float(d) > max_depth + 0.1:
			continue
		var y: float = top + (bottom - top) * clampf(float(d) / max_depth, 0.0, 1.0)
		var col: Color = Color(0.68, 0.82, 0.86, 0.75)
		if float(d) >= warning_depth:
			col = Color(1.0, 0.66, 0.34, 0.9)
		draw_line(Vector2(bar_x - 5, y), Vector2(bar_x + 5, y), col, 1.4)
		var label: String = "0" if d == 0 else "−%d" % d
		draw_string(tick_font, Vector2(0, y + 4.0), label, HORIZONTAL_ALIGNMENT_RIGHT, bar_x - 10.0, 12, UIKit.DIM if float(d) < warning_depth else Color(0.9, 0.62, 0.38, 0.85))

	if boat == null:
		return
	var marker_y: float = top
	var marker_col: Color = UIKit.CYAN
	if below:
		marker_y = top + (bottom - top) * clampf(depth / max_depth, 0.0, 1.0)
		draw_line(Vector2(bar_x, top), Vector2(bar_x, marker_y), UIKit.CYAN_SOFT if depth < warning_depth else UIKit.AMBER, 4.0)
		if depth >= warning_depth:
			marker_col = UIKit.AMBER.lerp(UIKit.DANGER, 0.7)
	elif altitude > 0.1:
		marker_y = top - clampf(altitude / 24.0, 0.0, 1.0) * 24.0
		marker_col = UIKit.GOLD
		draw_line(Vector2(bar_x, marker_y), Vector2(bar_x, top), UIKit.GOLD, 2.0)
	draw_circle(Vector2(bar_x, marker_y), 5.0, marker_col, true, -1.0, true)
	draw_circle(Vector2(bar_x, marker_y), 2.0, Color(0.02, 0.06, 0.08, 1.0), true, -1.0, true)
	if depth >= warning_depth and below:
		draw_arc(Vector2(bar_x, marker_y), 10.0 + 2.0 * sin(_time * 7.0), 0.0, TAU, 24, Color(1.0, 0.48, 0.32, 0.6), 1.5, true)
	# Underwater style accent.
	if below:
		draw_string(tick_font, Vector2(0, size.y - 2), "UNTERWASSER", HORIZONTAL_ALIGNMENT_LEFT, w, 10, Color(0.45, 0.82, 0.90, 0.8))
