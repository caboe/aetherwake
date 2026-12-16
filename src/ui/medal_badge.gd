extends Control
class_name MedalBadge

var medal: String = "bronze"
var _time: float = 0.0

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	custom_minimum_size = Vector2(124, 124)

func set_medal(value: String) -> void:
	medal = value
	queue_redraw()

func _process(delta: float) -> void:
	_time += delta
	if is_visible_in_tree():
		queue_redraw()

func _draw() -> void:
	var base: Color = UIKit.medal_color(medal)
	var light: Color = base.lightened(0.42)
	var dark: Color = base.darkened(0.45)
	var center := Vector2(size.x * 0.5, size.y * 0.42)
	var radius: float = minf(size.x, size.y) * 0.29
	# Ribbons.
	draw_colored_polygon(PackedVector2Array([
		center + Vector2(-radius * 0.72, radius * 0.45),
		center + Vector2(-radius * 0.28, radius * 0.4),
		center + Vector2(-radius * 0.62, radius * 1.55),
		center + Vector2(-radius * 1.12, radius * 1.28),
	]), dark)
	draw_colored_polygon(PackedVector2Array([
		center + Vector2(radius * 0.72, radius * 0.45),
		center + Vector2(radius * 0.28, radius * 0.4),
		center + Vector2(radius * 0.62, radius * 1.55),
		center + Vector2(radius * 1.12, radius * 1.28),
	]), dark.darkened(0.15))
	# Glow.
	var glow: float = 0.16 + 0.08 * sin(_time * 2.0)
	draw_circle(center, radius * 1.18, Color(base.r, base.g, base.b, glow), true, -1.0, true)
	# Disc.
	draw_circle(center, radius, dark, true, -1.0, true)
	draw_circle(center, radius * 0.94, base, true, -1.0, true)
	draw_circle(center, radius * 0.84, base.darkened(0.08), true, -1.0, true)
	draw_arc(center, radius * 0.88, 0.0, TAU, 48, light, 2.4, true)
	draw_arc(center, radius * 0.70, 0.0, TAU, 48, Color(light.r, light.g, light.b, 0.45), 1.4, true)
	# Star.
	var star := PackedVector2Array()
	var outer: float = radius * 0.48
	var inner: float = radius * 0.21
	for i in 10:
		var angle: float = -PI * 0.5 + float(i) * PI / 5.0
		var r: float = outer if i % 2 == 0 else inner
		star.append(center + Vector2(cos(angle), sin(angle)) * r)
	draw_colored_polygon(star, light)
	var hi: float = 0.25 + 0.15 * sin(_time * 2.0 + 0.6)
	draw_arc(center, radius * 0.96, -2.6, -1.2, 20, Color(1, 1, 1, hi), 3.0, true)
