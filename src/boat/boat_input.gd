extends RefCounted
class_name BoatInput

func sample(_boat: Boat, _delta: float) -> BoatInputState:
	return BoatInputState.new()
