extends RefCounted
class_name BoatInputState

var throttle: float = 0.0   # -1 brake/reverse .. +1 forward
var steer: float = 0.0      # -1 left .. +1 right
var elevator: float = 0.0   # -1 dive/nose down .. +1 climb/nose up
var drift: bool = false
var boost: bool = false

func clear() -> void:
	throttle = 0.0
	steer = 0.0
	elevator = 0.0
	drift = false
	boost = false
