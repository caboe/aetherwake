extends BoatInput
class_name PlayerInput

var _state := BoatInputState.new()

func sample(_boat: Boat, _delta: float) -> BoatInputState:
	var throttle: float = Input.get_action_strength("accelerate") - Input.get_action_strength("reverse")
	var steer: float = Input.get_action_strength("steer_right") - Input.get_action_strength("steer_left")
	var sensitivity: float = 1.0
	var loop := Engine.get_main_loop()
	if loop is SceneTree:
		var settings_node = (loop as SceneTree).root.get_node_or_null("Settings")
		if settings_node != null:
			sensitivity = float(settings_node.call("get_value", "controls", "steering_sensitivity"))
	_state.throttle = clampf(throttle, -1.0, 1.0)
	_state.steer = clampf(steer * sensitivity, -1.0, 1.0)
	_state.dive = Input.is_action_pressed("dive")
	_state.drift = Input.is_action_pressed("drift")
	_state.boost = Input.is_action_pressed("boost")
	return _state
