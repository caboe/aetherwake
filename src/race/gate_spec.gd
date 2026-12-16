extends RefCounted
class_name GateSpec
## A checkpoint gate derived from the course centerline.

var index: int = 0
var id: String = ""
var display_name: String = ""
var s: float = 0.0
var width: float = 18.0
var opening_height: float = 8.0
var center_y: float = 4.0
var submerged: bool = false
var position: Vector3 = Vector3.ZERO
var forward: Vector3 = Vector3.FORWARD
var right: Vector3 = Vector3.RIGHT

func top_y() -> float:
	return center_y + opening_height * 0.5

func bottom_y() -> float:
	return center_y - opening_height * 0.5

func contains_lateral(world_pos: Vector3) -> bool:
	return absf((world_pos - position).dot(right)) <= width * 0.5

func contains_vertical(y: float) -> bool:
	return y >= bottom_y() and y <= top_y()

func signed_plane_distance(world_pos: Vector3) -> float:
	return (world_pos - position).dot(forward)
