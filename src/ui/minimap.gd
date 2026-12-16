extends Control
class_name Minimap
## Schematic top-down map of the Lir circuit with gates, jump ridges, the
## Tiefenauge, currents and the boat marker.

const WORLD_MIN := Vector2(-385.0, -325.0)
const WORLD_MAX := Vector2(405.0, 305.0)
const WORLD_SIZE := Vector2(790.0, 630.0)

var course: CourseLayout
var boat: Boat
var race: RaceDirector
var _time: float = 0.0

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	custom_minimum_size = Vector2(248, 214)

func setup(course_layout: CourseLayout, boat_ref: Boat, race_ref: RaceDirector) -> void:
	course = course_layout
	boat = boat_ref
	race = race_ref

func _process(delta: float) -> void:
	_time += delta
	queue_redraw()

func _map_point(world_x: float, world_z: float) -> Vector2:
	var pad: float = 6.0
	var avail := Vector2(maxf(size.x - pad * 2.0, 1.0), maxf(size.y - pad * 2.0 - 10.0, 1.0))
	var scale_value: float = minf(avail.x / WORLD_SIZE.x, avail.y / WORLD_SIZE.y)
	var used := WORLD_SIZE * scale_value
	var offset := Vector2((size.x - used.x) * 0.5, pad + 6.0 + (avail.y - used.y) * 0.5)
	var norm := (Vector2(world_x, world_z) - WORLD_MIN) / WORLD_SIZE
	return offset + norm * used

func _draw() -> void:
	if course == null:
		return
	var font_small: Font = UIKit.display_font(2, 0.45)
	var bg_rect := Rect2(0, 0, size.x, size.y)
	draw_rect(bg_rect, Color(0.008, 0.035, 0.052, 0.55), true)
	# Subtle grid.
	for i in range(1, 6):
		var gx: float = size.x * float(i) / 6.0
		draw_line(Vector2(gx, 0), Vector2(gx, size.y), Color(0.5, 0.8, 0.85, 0.055), 1.0)
	for i in range(1, 4):
		var gy: float = size.y * float(i) / 4.0
		draw_line(Vector2(0, gy), Vector2(size.x, gy), Color(0.5, 0.8, 0.85, 0.055), 1.0)
	draw_string(font_small, Vector2(size.x - 20, 16), "N", HORIZONTAL_ALIGNMENT_LEFT, -1, 13, Color(0.85, 0.92, 0.94, 0.7))
	# Notch line for north.
	draw_line(Vector2(size.x - 14, 21), Vector2(size.x - 14, 30), Color(0.85, 0.92, 0.94, 0.45), 1.5)

	# Tiefenauge marker.
	var deep_c: Vector2 = _map_point(CourseLayout.DEEP_EYE_CENTER.x, CourseLayout.DEEP_EYE_CENTER.y)
	draw_arc(deep_c, 7.5, 0.0, TAU, 28, Color(0.35, 0.86, 0.95, 0.75), 1.8, true)
	draw_circle(deep_c, 2.2, Color(1.0, 0.80, 0.40, 0.95), true, -1.0, true)

	# Current lanes.
	for cur in course.currents:
		var pts := PackedVector2Array()
		var s: float = cur.s_start
		while s <= cur.s_end:
			var p: Vector3 = course.point_at(s, cur.lateral_offset)
			pts.append(_map_point(p.x, p.z))
			s += 24.0
		if pts.size() >= 2:
			draw_polyline(pts, Color(0.20, 0.86, 0.84, 0.35), 3.6, true)

	# Course line.
	var route := PackedVector2Array()
	var step: float = 7.0
	var s_line: float = 0.0
	while s_line < course.total_length:
		var rp: Vector3 = course.point_at(s_line)
		route.append(_map_point(rp.x, rp.z))
		s_line += step
	route.append(route[0])
	draw_polyline(route, Color(0.0, 0.02, 0.035, 0.65), 6.0, true)
	draw_polyline(route, Color(0.86, 0.93, 0.94, 0.72), 2.6, true)

	# Jump ridges (short bars across the circuit).
	for obs in course.obstacles:
		var c: Vector3 = obs.position
		var r: Vector3 = obs.right
		var a: Vector2 = _map_point(c.x - r.x * 26.0, c.z - r.z * 26.0)
		var b: Vector2 = _map_point(c.x + r.x * 26.0, c.z + r.z * 26.0)
		draw_line(a, b, Color(1.0, 0.70, 0.52, 0.95), 3.4, true)

	# Gates.
	var next_idx: int = -1
	var free_ride: bool = race != null and race.mode == RaceDirector.MODE_FREE
	if race != null and race.mode == RaceDirector.MODE_RACE:
		next_idx = race.next_gate_index
	for g in course.gates:
		var gp: Vector3 = g.position
		var pt: Vector2 = _map_point(gp.x, gp.z)
		var is_next: bool = g.index == next_idx and next_idx >= 0
		var base_col: Color = Color(1.0, 0.82, 0.45, 0.95) if g.index == 0 else (Color(0.28, 0.64, 0.85, 0.9) if g.submerged else Color(0.60, 0.80, 0.84, 0.7))
		if g.index == 0:
			# Start/finish diamond.
			var d: float = 4.6
			var pts := PackedVector2Array([pt + Vector2(0, -d), pt + Vector2(d, 0), pt + Vector2(0, d), pt + Vector2(-d, 0)])
			draw_colored_polygon(pts, base_col if not is_next else UIKit.GOLD)
		else:
			if g.submerged:
				draw_arc(pt, 4.2, 0.0, TAU, 16, Color(0.45, 0.72, 0.95, 0.95), 1.7, true)
			else:
				draw_circle(pt, 2.8, base_col, true, -1.0, true)
		if is_next:
			var pulse: float = 0.75 + 0.25 * sin(_time * 5.0)
			var ring_col: Color = UIKit.GOLD if g.index == 0 else UIKit.CYAN
			draw_arc(pt, 8.0 + 1.5 * pulse, 0.0, TAU, 24, Color(ring_col.r, ring_col.g, ring_col.b, 0.55 + 0.4 * pulse), 2.2, true)
			draw_circle(pt, 3.0, ring_col, true, -1.0, true)
		if free_ride and g.index == 4:
			draw_arc(pt, 6.0, 0.0, TAU, 20, Color(0.5, 0.8, 1.0, 0.35), 1.0, true)

	# Boat marker.
	if boat != null:
		var render_pos: Vector3 = boat.render_position()
		var bp: Vector2 = _map_point(render_pos.x, render_pos.z)
		var render_fwd: Vector3 = boat.render_forward()
		var fx: float = render_fwd.x
		var fz: float = render_fwd.z
		# Convert world direction into map direction.
		var scale_x: float = 1.0
		var d_map := Vector2(fx * scale_x, fz).normalized()
		var side := Vector2(-d_map.y, d_map.x)
		var tip: Vector2 = bp + d_map * 9.0
		var rear_l: Vector2 = bp - d_map * 5.0 + side * 4.6
		var rear_r: Vector2 = bp - d_map * 5.0 - side * 4.6
		var tri := PackedVector2Array([tip, rear_l, rear_r])
		var marker_col: Color = UIKit.IVORY
		if boat.mode == Boat.Mode.SUBMERGED:
			marker_col = UIKit.CYAN
		elif boat.mode == Boat.Mode.AIR:
			marker_col = UIKit.GOLD
		draw_colored_polygon(tri, marker_col)
		draw_polyline(PackedVector2Array([tip, rear_l, rear_r, tip]), Color(0.02, 0.05, 0.07, 0.95), 1.4, true)
		if boat.boost_active:
			draw_arc(bp, 12.0 + 1.5 * sin(_time * 12.0), 0.0, TAU, 24, Color(0.35, 0.92, 1.0, 0.6), 1.6, true)
	# Frame.
	draw_rect(bg_rect, Color(0.45, 0.78, 0.85, 0.22), false, 1.0)
