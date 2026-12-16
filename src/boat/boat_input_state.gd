extends RefCounted
class_name BoatInputState

var throttle: float = 0.0   # -1 brake/reverse .. +1 forward
var steer: float = 0.0      # -1 left .. +1 right
var dive: bool = false       # hold: push down under water / stay down (Q)
var drift: bool = false
var boost: bool = false

func clear() -> void:
	throttle = 0.0
	steer = 0.0
	dive = false
	drift = false
	boost = false
