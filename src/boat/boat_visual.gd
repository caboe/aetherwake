extends Node3D
class_name BoatVisual
## Visual presentation of NACRE-7: imported Blender model, animated elevator
## foils, thruster glow, underwater floodlights and a mirror proxy for the
## planar water reflection.

const BOAT_MODEL := "res://assets/models/boat.glb"
const BOAT_MODEL_FALLBACK := "res://assets/models/boat_lod1.glb"

var boat: Boat = null
var model_root: Node3D = null
var proxy_root: Node3D = null
var _status_light: OmniLight3D
var _spot_l: SpotLight3D
var _spot_r: SpotLight3D
var _boosts: Array[Node3D] = []
var _foil_defs: Array = [] # [{node, base_rot, sign}]
var _glow_lights: Array[OmniLight3D] = []
var _using_fallback: bool = false
var _time: float = 0.0
var _lights_on: bool = false

func _ready() -> void:
	boat = get_parent() as Boat
	_build_model()
	_build_lights()

func _build_model() -> void:
	var scene: PackedScene = null
	for path in [BOAT_MODEL, BOAT_MODEL_FALLBACK]:
		if ResourceLoader.exists(path):
			var res: Resource = load(path)
			if res is PackedScene:
				scene = res as PackedScene
				break
	if scene == null:
		_using_fallback = true
		model_root = _make_fallback_model()
		model_root.name = "FallbackHull"
		add_child(model_root)
	else:
		model_root = scene.instantiate() as Node3D
		if model_root == null:
			_using_fallback = true
			model_root = _make_fallback_model()
		else:
			model_root.name = "BoatModel"
			add_child(model_root)
	_collect_foils(model_root, 1.0)
	var binder: MaterialBinder = MaterialBinder.get_shared()
	binder.apply_tree(model_root)
	Layers.set_layers_recursive(model_root, Layers.MAIN_ONLY)
	_set_shadow_casting(model_root, true)
	# Mirror proxy: same silhouette, but only visible to the reflection camera.
	var proxy_src: Node = null
	if scene != null:
		proxy_src = scene.instantiate()
	else:
		proxy_src = _make_fallback_model()
	if proxy_src != null:
		proxy_root = Node3D.new()
		proxy_root.name = "ReflectionProxy"
		add_child(proxy_root)
		proxy_root.add_child(proxy_src)
		binder.apply_tree(proxy_root)
		Layers.set_layers_recursive(proxy_root, Layers.REFLECT_ONLY)
		_set_shadow_casting(proxy_root, false)
		_collect_foils(proxy_root, -1.0)
		# Hide tiny helper nodes in the proxy if named as such.
		_remove_small_details(proxy_root)

func _make_fallback_model() -> Node3D:
	var root := Node3D.new()
	root.name = "FallbackBoat"
	var binder: MaterialBinder = MaterialBinder.get_shared()
	var hull := MeshInstance3D.new()
	hull.name = "Hull"
	var capsule := CapsuleMesh.new()
	capsule.radius = 0.85
	capsule.height = 8.2
	hull.mesh = capsule
	hull.rotation = Vector3(PI * 0.5, 0.0, 0.0)
	hull.scale = Vector3(1.25, 1.0, 0.55)
	hull.position = Vector3(0.0, 0.15, 0.0)
	hull.set_surface_override_material(0, binder.materials["Boat_Hull"])
	root.add_child(hull)
	var canopy := MeshInstance3D.new()
	canopy.name = "Canopy"
	var sphere := SphereMesh.new()
	sphere.radius = 0.72
	sphere.height = 1.0
	sphere.is_hemisphere = true
	canopy.mesh = sphere
	canopy.scale = Vector3(0.85, 1.0, 2.35)
	canopy.position = Vector3(0.0, 0.45, 0.4)
	canopy.set_surface_override_material(0, binder.materials["Boat_Glass"])
	root.add_child(canopy)
	var strip_l := MeshInstance3D.new()
	var box := BoxMesh.new()
	box.size = Vector3(0.06, 0.07, 5.6)
	strip_l.mesh = box
	strip_l.position = Vector3(-1.02, 0.32, 0.5)
	strip_l.set_surface_override_material(0, binder.materials["Boat_Emit"])
	root.add_child(strip_l)
	var strip_r := MeshInstance3D.new()
	strip_r.mesh = box
	strip_r.position = Vector3(1.02, 0.32, 0.5)
	strip_r.set_surface_override_material(0, binder.materials["Boat_Emit"])
	root.add_child(strip_r)
	return root

func _collect_foils(root: Node, sign_dir: float) -> void:
	for child in root.get_children():
		var nm := str(child.name)
		if child is Node3D and (nm == "Foil_Front_L" or nm == "Foil_Front_R" or nm == "Foil_Rear" or nm.begins_with("Foil_")):
			var n3 := child as Node3D
			# Foil deflection is animated in _process from input state; keep it
			# immediate instead of letting 3D interpolation lag the control input.
			n3.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
			_foil_defs.append({"node": n3, "base_rot": n3.rotation, "sign": sign_dir, "name": nm})
		_collect_foils(child, sign_dir)

func _remove_small_details(root: Node) -> void:
	var to_remove: Array[Node] = []
	for child in root.get_children():
		var nm := str(child.name).to_lower()
		if nm.contains("bolt") or nm.contains("screw") or nm.contains("interior_detail"):
			to_remove.append(child)
		else:
			_remove_small_details(child)
	for n in to_remove:
		n.get_parent().remove_child(n)
		n.queue_free()

func _set_shadow_casting(root: Node, enabled: bool) -> void:
	if root is GeometryInstance3D:
		(root as GeometryInstance3D).cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON if enabled else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	for child in root.get_children():
		_set_shadow_casting(child, enabled)

func _build_lights() -> void:
	var binder: MaterialBinder = MaterialBinder.get_shared()
	_status_light = OmniLight3D.new()
	_status_light.name = "SternGlow"
	_status_light.position = Vector3(0.0, 0.35, 4.05)
	_status_light.light_color = Color(0.12, 0.82, 1.0)
	_status_light.omni_range = 6.5
	_status_light.omni_attenuation = 1.4
	_status_light.light_energy = 0.7
	_status_light.shadow_enabled = false
	add_child(_status_light)

	# Thruster glow markers are added at the stern; the model's emissive material carries the look.
	_spot_l = SpotLight3D.new()
	_spot_l.name = "FloodLightL"
	_spot_l.position = Vector3(-0.62, 0.18, -3.35)
	_spot_l.rotation = Vector3(-0.11, 0.0, 0.0)
	_spot_l.light_color = Color(0.68, 0.94, 1.0)
	_spot_l.light_energy = 14.0
	_spot_l.spot_range = 70.0
	_spot_l.spot_angle = 30.0
	_spot_l.spot_attenuation = 0.85
	_spot_l.shadow_enabled = false
	_spot_l.visible = false
	add_child(_spot_l)
	_spot_r = _spot_l.duplicate() as SpotLight3D
	_spot_r.name = "FloodLightR"
	_spot_r.position = Vector3(0.62, 0.18, -3.35)
	add_child(_spot_r)

func _process(delta: float) -> void:
	if boat == null:
		return
	_time += delta
	var elevator: float = boat.input_state.elevator
	var mode_factor: float = 1.0
	if boat.mode == Boat.Mode.AIR:
		mode_factor = 1.35
	elif boat.mode == Boat.Mode.SUBMERGED:
		mode_factor = 0.9
	for fd in _foil_defs:
		var node: Node3D = fd.node
		if not is_instance_valid(node):
			continue
		var base_rot: Vector3 = fd.base_rot
		# A visible elevator deflection: positive elevator raises the trailing edge.
		var deflect: float = -elevator * 0.30 * mode_factor + boat.pitch * 0.25
		node.rotation.x = base_rot.x + deflect * float(fd.sign)
	# Underwater floodlights on/off.
	var lights_wanted: bool = boat.mode == Boat.Mode.SUBMERGED
	if lights_wanted != _lights_on:
		_lights_on = lights_wanted
		_spot_l.visible = _lights_on
		_spot_r.visible = _lights_on
	if _status_light != null:
		var flash: float = 0.0
		if boat.boost_active:
			flash = 1.4 + 0.35 * sin(_time * 26.0)
		_status_light.light_energy = 0.55 + flash + clampf(boat.forward_speed / 34.0, 0.0, 1.0) * 0.25
		var boost_mix: float = 1.0 if boat.boost_active else 0.2
		_status_light.light_color = Color(0.12, 0.82, 1.0).lerp(Color(0.45, 0.86, 1.0), boost_mix)
