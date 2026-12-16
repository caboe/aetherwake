extends RefCounted
class_name ObstacleSpec
## A Riffkamm: a jumpable ridge that spans the whole racing corridor.

var index: int = 0
var id: String = ""
var display_name: String = ""
var s: float = 0.0
var position: Vector3 = Vector3.ZERO
var forward: Vector3 = Vector3.FORWARD
var right: Vector3 = Vector3.RIGHT
var height: float = 5.0
var segment_count: int = 9
var segment_spacing: float = 25.0
var segment_width: float = 26.0
var thickness: float = 11.0

func total_width() -> float:
	return (segment_count - 1) * segment_spacing + segment_width

func center_line_transform() -> Transform3D:
	return Transform3D(Basis.looking_at(forward, Vector3.UP), position)
