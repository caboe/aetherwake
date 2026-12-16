extends Control
class_name FlowBar
## Live Flow meter with boost threshold marker.

var boat: Boat
var _time: float = 0.0

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	custom_minimum_size = Vector2(300, 16)

func setup(boat_ref: Boat) -> void:
	boat = boat_ref

func _process(delta: float) -> void:
	_time += delta
	queue_redraw()

func _draw() -> void:
	var w: float = size.x
	var h: float = size.y
	draw_rect(Rect2(0, 0, w, h), Color(0.015, 0.045, 0.065, 0.72), true)
	draw_rect(Rect2(0, 0, w, h), Color(0.55, 0.80, 0.85, 0.28), false, 1.0)
	if boat == null:
		return
	var maximum: float = maxf(boat.tuning.flow_max, 1.0)
	var ratio: float = clampf(boat.flow / maximum, 0.0, 1.0)
	var fill_w: float = maxf(0.0, (w - 4.0) * ratio)
	var color: Color
	if boat.boost_active:
		color = UIKit.CYAN.lerp(UIKit.GOLD, 0.5 + 0.5 * sin(_time * 14.0))
	elif boat.flow >= boat.tuning.flow_boost_min:
		color = UIKit.CYAN
	else:
		color = UIKit.CYAN_DIM
	if fill_w > 0.5:
		draw_rect(Rect2(2, 2, fill_w, h - 4), color, true)
		if boat.boost_active:
			var highlight_x: float = fposmod(_time * 210.0, maxf(fill_w, 1.0))
			draw_rect(Rect2(2 + highlight_x - 24.0, 2, 48.0, h - 4), Color(1, 1, 1, 0.18), true)
	# Flow segments (every 10 units).
	for i in range(1, 10):
		var x: float = 2.0 + (w - 4.0) * (float(i) / 10.0)
		draw_line(Vector2(x, 1.0), Vector2(x, h - 1.0), Color(0.01, 0.03, 0.045, 0.55), 1.0)
	# Boost threshold notch.
	var min_ratio: float = clampf(boat.tuning.flow_boost_min / maximum, 0.0, 1.0)
	var notch_x: float = 2.0 + (w - 4.0) * min_ratio
	draw_line(Vector2(notch_x, -3.0), Vector2(notch_x, h + 3.0), UIKit.GOLD, 2.0)
