extends CanvasLayer
class_name FadeLayer

var _rect: ColorRect
var _tween: Tween

func _ready() -> void:
	layer = 60
	process_mode = Node.PROCESS_MODE_ALWAYS
	_rect = ColorRect.new()
	_rect.name = "Fade"
	_rect.color = Color(0.004, 0.014, 0.022, 1.0)
	_rect.mouse_filter = Control.MOUSE_FILTER_STOP
	add_child(_rect)
	UIKit.fill_parent(_rect)

func snap(alpha: float) -> void:
	var a: float = clampf(alpha, 0.0, 1.0)
	if _tween != null and _tween.is_valid():
		_tween.kill()
	_rect.color.a = a
	_rect.visible = a > 0.002
	_rect.mouse_filter = Control.MOUSE_FILTER_STOP if a > 0.002 else Control.MOUSE_FILTER_IGNORE

func fade_to(alpha: float, duration: float) -> void:
	var target: float = clampf(alpha, 0.0, 1.0)
	if _tween != null and _tween.is_valid():
		_tween.kill()
	_rect.visible = true
	_rect.mouse_filter = Control.MOUSE_FILTER_STOP
	if duration <= 0.001:
		_rect.color.a = target
		_rect.mouse_filter = Control.MOUSE_FILTER_STOP if target > 0.002 else Control.MOUSE_FILTER_IGNORE
		return
	_tween = create_tween()
	_tween.set_pause_mode(Tween.TWEEN_PAUSE_PROCESS)
	_tween.tween_property(_rect, "color:a", target, duration).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_IN_OUT)
	await _tween.finished
	if is_instance_valid(_rect):
		_rect.mouse_filter = Control.MOUSE_FILTER_STOP if target > 0.002 else Control.MOUSE_FILTER_IGNORE
		_rect.visible = target > 0.002

func fade_out(duration: float = 0.3) -> void:
	await fade_to(1.0, duration)

func fade_in(duration: float = 0.45) -> void:
	await fade_to(0.0, duration)
