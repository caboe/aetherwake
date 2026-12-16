extends RefCounted
class_name Layers
## Render layers used for the planar water reflection and the main view.

const MAIN := 1
const REFLECT := 2
const WORLD_BOTH := 3 # main + reflection
const MAIN_ONLY := 1
const REFLECT_ONLY := 2

static func set_layers_recursive(node: Node, mask: int) -> void:
	if node is VisualInstance3D:
		(node as VisualInstance3D).layers = mask
	for child in node.get_children():
		set_layers_recursive(child, mask)
