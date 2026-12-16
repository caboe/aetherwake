extends Control
class_name AttitudeIndicator
## Compact pitch + dive/elevator indicator for the HUD.

var boat: Boat
var _time: float = 0.0

func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	custom_minimum_size = Vector2(300, 42)

func setup(boat_ref: Boat) -> void:
	boat = boat_ref

func _process(delta: float) -> void:
	_time += delta
	queue_redraw()

func _draw() -> void:
	if boat == null:
		return
	var box := Rect2(0, 8, 84, 26)
	draw_rect(box, Color(0.20, 0.44, 0.52, 0.55), true)
	draw_rect(Rect2(0, 21, 84, 13), Color(0.02, 0.10, 0.14, 0.72), true)
	var pitch_ratio: float = clampf(boat.pitch / 0.42, -1.0, 1.0)
	var horizon_y: float = 21.0 - pitch_ratio * 8.0
	draw_line(Vector2(5, horizon_y), Vector2(79, horizon_y), UIKit.IVORY, 1.6)
	draw_line(Vector2(42, 21), Vector2(42, 27), UIKit.GOLD, 2.0)
	draw_line(Vector2(36, 21), Vector2(48, 21), UIKit.GOLD, 2.0)
	draw_rect(box, Color(0.55, 0.82, 0.88, 0.35), false, 1.0)

	var font_title: Font = UIKit.display_font(2, 0.4)
	var font_state: Font = UIKit.display_font(2, 0.6)
	draw_string(font_title, Vector2(98, 16), "HÖHENRUDER", HORIZONTAL_ALIGNMENT_LEFT, -1, 12, UIKit.MUTED)
	var elevator: float = boat.input_state.elevator
	var state_text: String = "HÄLT"
	var state_color: Color = UIKit.MUTED
	if boat.mode == Boat.Mode.AIR:
		if elevator > 0.15:
			state_text = "▲ NASE HOCH"
			state_color = UIKit.GOLD
		elif elevator < -0.15:
			state_text = "▼ NASE RUNTER"
			state_color = UIKit.GOLD
		else:
			state_text = "● FLUGLAGE"
			state_color = UIKit.GOLD
	elif boat.mode == Boat.Mode.SUBMERGED:
		if elevator > 0.15:
			state_text = "▲ STEIGEN"
			state_color = UIKit.CYAN
		elif elevator < -0.15:
			state_text = "▼ TAUCHEN"
			state_color = UIKit.CYAN
		else:
			state_text = "● TIEFE HALTEN"
			state_color = UIKit.CYAN_SOFT
	else:
		if elevator > 0.15:
			state_text = "▲ SPRUNG / STEIGEN"
			state_color = UIKit.CYAN
		elif elevator < -0.15:
			state_text = "▼ ABTAUCHEN"
			state_color = UIKit.CYAN
		else:
			state_text = "● WAAGERECHT"
			state_color = UIKit.MUTED
	draw_string(font_state, Vector2(98, 35), state_text, HORIZONTAL_ALIGNMENT_LEFT, -1, 17, state_color)
