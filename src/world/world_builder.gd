extends RefCounted
class_name WorldBuilder
## Builds the visual world and static collisions from Blender GLB assets.
## Missing assets are replaced by simple fallbacks where gameplay depends on them,
## so the physics and race logic always remain testable.

const MODEL_ROOT := "res://assets/models/"
const TERRAIN := "terrain/"
const STRUCT := "structures/"
const CURRENT_SHADER := preload("res://src/water/currents.gdshader")

var course: CourseLayout
var binder: MaterialBinder
var visual_root: Node3D
var collision_root: Node3D
var warnings: Array[String] = []
var gate_arches: Array = []
var gate_lights: Array = []
var depth_ring_nodes: Array = []
var current_mats: Array[ShaderMaterial] = []
var marker_nodes: Array[Node3D] = []
var gate_active_mat: ShaderMaterial
var gate_inactive_mat: ShaderMaterial
var gate_idle_mat: ShaderMaterial
var gate_gold_mat: ShaderMaterial
var ring_mat: ShaderMaterial
var ring_marker_mat: ShaderMaterial
var _assets_found: Dictionary = {}

func _init(layout: CourseLayout, material_binder: MaterialBinder) -> void:
	course = layout
	binder = material_binder

func build(world: Node3D) -> void:
	visual_root = Node3D.new()
	visual_root.name = "WorldVisuals"
	world.add_child(visual_root)
	collision_root = Node3D.new()
	collision_root.name = "WorldCollision"
	world.add_child(collision_root)
	_build_gate_materials()
	_build_seabed()
	_build_islands()
	_build_city()
	_build_rib_arch()
	_build_dive_barrier()
	_build_jump_walls()
	_build_gates()
	_build_deep_eye()
	_build_rocks()
	_build_flora()
	_build_currents()
	_build_surface_marker()

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

func _asset(rel: String) -> String:
	return MODEL_ROOT + rel

func _model_available(rel: String) -> bool:
	var path := _asset(rel)
	if _assets_found.has(path):
		return bool(_assets_found[path])
	var ok: bool = ResourceLoader.exists(path)
	_assets_found[path] = ok
	if not ok:
		warnings.append(rel)
	return ok

func _spawn_model(rel: String, xform: Transform3D, layers_mask: int = Layers.WORLD_BOTH, shadows: bool = true) -> Node3D:
	var path := _asset(rel)
	if not ResourceLoader.exists(path):
		if not warnings.has(rel):
			warnings.append(rel)
		return null
	var res: Resource = load(path)
	if not (res is PackedScene):
		if not warnings.has(rel):
			warnings.append(rel)
		return null
	var node: Node = (res as PackedScene).instantiate()
	if not (node is Node3D):
		if node != null:
			node.free()
		return null
	var n3: Node3D = node as Node3D
	visual_root.add_child(n3)
	n3.transform = xform
	binder.apply_tree(n3)
	Layers.set_layers_recursive(n3, layers_mask)
	_set_shadows(n3, shadows)
	return n3

func _set_shadows(node: Node, enabled: bool) -> void:
	if node is GeometryInstance3D:
		(node as GeometryInstance3D).cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON if enabled else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	for child in node.get_children():
		_set_shadows(child, enabled)

func _collect_faces(node: Node, parent_xf: Transform3D, faces: PackedVector3Array, is_root: bool) -> void:
	var xf: Transform3D = parent_xf
	if not is_root and node is Node3D:
		xf = parent_xf * (node as Node3D).transform
	if node is MeshInstance3D:
		var mi := node as MeshInstance3D
		if mi.mesh != null:
			var src: PackedVector3Array = mi.mesh.get_faces()
			for i in range(0, src.size(), 3):
				faces.append(xf * src[i])
				faces.append(xf * src[i + 1])
				faces.append(xf * src[i + 2])
	for child in node.get_children():
		_collect_faces(child, xf, faces, false)

func _add_trimesh_collision_asset(rel: String, xform: Transform3D, col_rel: String = "") -> bool:
	var path := _asset(rel)
	var col_path := _asset(col_rel) if col_rel != "" else ""
	if col_path != "" and ResourceLoader.exists(col_path):
		path = col_path
	if not ResourceLoader.exists(path):
		return false
	var res: Resource = load(path)
	if not (res is PackedScene):
		return false
	var node: Node = (res as PackedScene).instantiate()
	var faces := PackedVector3Array()
	_collect_faces(node, xform, faces, true)
	node.free()
	if faces.is_empty():
		return false
	return _add_trimesh_body(faces, "Col_" + rel.get_file().get_basename())

func _add_trimesh_body(faces: PackedVector3Array, body_name: String) -> bool:
	if faces.is_empty():
		return false
	var body := StaticBody3D.new()
	body.name = body_name
	body.collision_layer = 1
	body.collision_mask = 0
	var shape := ConcavePolygonShape3D.new()
	shape.backface_collision = true
	shape.set_faces(faces)
	var cs := CollisionShape3D.new()
	cs.shape = shape
	body.add_child(cs)
	collision_root.add_child(body)
	return true

func _add_box_collision(xform: Transform3D, size: Vector3, body_name: String = "ColBox") -> StaticBody3D:
	var body := StaticBody3D.new()
	body.name = body_name
	body.collision_layer = 1
	body.collision_mask = 0
	var shape := BoxShape3D.new()
	shape.size = size
	var cs := CollisionShape3D.new()
	cs.shape = shape
	body.add_child(cs)
	body.transform = xform
	collision_root.add_child(body)
	return body

func _spawn_fallback_box(size: Vector3, xform: Transform3D, mat_name: String, layers_mask: int = Layers.WORLD_BOTH, shadows: bool = true) -> MeshInstance3D:
	var box := BoxMesh.new()
	box.size = size
	var mi := MeshInstance3D.new()
	mi.mesh = box
	mi.material_override = binder.materials.get(mat_name, binder.materials["Fallback"])
	mi.layers = layers_mask
	mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON if shadows else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	visual_root.add_child(mi)
	mi.transform = xform
	return mi

func _xf(pos: Vector3, yaw: float = 0.0, scale_value: float = 1.0) -> Transform3D:
	var basis := Basis(Vector3.UP, yaw)
	if not is_equal_approx(scale_value, 1.0):
		basis = basis * Basis.from_scale(Vector3.ONE * scale_value)
	return Transform3D(basis, pos)

func _course_xf(s: float, lateral: float = 0.0, height: float = 0.0) -> Transform3D:
	return course.transform_at(s, lateral, height)

func _path_xf(pos: Vector3, forward: Vector3) -> Transform3D:
	return Transform3D(Basis.looking_at(forward, Vector3.UP), pos)

# ---------------------------------------------------------------------------
# Materials for generated gates and rings
# ---------------------------------------------------------------------------

func _energy_mat(color: Color, energy: float, band_scale: float, band_speed: float, base_level: float, scan_speed: float = 2.2) -> ShaderMaterial:
	var m := ShaderMaterial.new()
	m.shader = MaterialBinder.ENERGY_SHADER
	m.set_shader_parameter("color", color)
	m.set_shader_parameter("energy", energy)
	m.set_shader_parameter("band_scale", band_scale)
	m.set_shader_parameter("band_speed", band_speed)
	m.set_shader_parameter("scan_speed", scan_speed)
	m.set_shader_parameter("base_level", base_level)
	m.set_shader_parameter("pulse_with_time", 1.0)
	return m

func _build_gate_materials() -> void:
	gate_active_mat = _energy_mat(Color(0.10, 0.90, 1.0), 2.9, 0.20, 2.4, 0.55, 3.2)
	gate_inactive_mat = _energy_mat(Color(0.10, 0.42, 0.52), 0.55, 0.18, 0.9, 0.24, 1.1)
	gate_idle_mat = _energy_mat(Color(0.16, 0.72, 0.82), 1.0, 0.18, 1.1, 0.32, 1.4)
	gate_gold_mat = _energy_mat(Color(1.0, 0.82, 0.42), 3.0, 0.20, 2.2, 0.52, 3.0)
	ring_mat = _energy_mat(Color(1.0, 0.76, 0.30), 2.9, 0.55, 0.9, 0.55, 1.8)
	ring_marker_mat = _energy_mat(Color(0.24, 0.92, 1.0), 1.8, 0.5, 1.2, 0.5, 1.8)

# ---------------------------------------------------------------------------
# Seabed, islands, citadel
# ---------------------------------------------------------------------------

func _build_seabed() -> void:
	var xf := Transform3D.IDENTITY
	_spawn_model(TERRAIN + "seabed.glb", xf, Layers.MAIN_ONLY, false)
	if not _add_trimesh_collision_asset(TERRAIN + "seabed.glb", xf, TERRAIN + "seabed_col.glb"):
		warnings.append("seabed collision missing")

func _build_islands() -> void:
	var defs := [
		{"id": "island_center", "pos": Vector3(0.0, 0.0, -20.0), "yaw": 0.0, "scale": 1.0},
		{"id": "island_c", "pos": Vector3(30.0, 0.0, -430.0), "yaw": 0.18, "scale": 1.0},
		{"id": "island_a", "pos": Vector3(360.0, 0.0, -345.0), "yaw": 1.05, "scale": 1.0},
		{"id": "island_a", "pos": Vector3(505.0, 0.0, -105.0), "yaw": 0.7, "scale": 1.05},
		{"id": "island_b", "pos": Vector3(-458.0, 0.0, 45.0), "yaw": 0.3, "scale": 1.05},
		{"id": "island_b", "pos": Vector3(-165.0, 0.0, 383.0), "yaw": -0.5, "scale": 1.15},
	]
	for d in defs:
		var id_str: String = str(d["id"])
		var xf := _xf(d["pos"], float(d["yaw"]), float(d["scale"]))
		var spawned: Node3D = _spawn_model(TERRAIN + id_str + ".glb", xf, Layers.WORLD_BOTH, true)
		if spawned != null:
			_add_trimesh_collision_asset(TERRAIN + id_str + ".glb", xf, TERRAIN + id_str + "_col.glb")

func _build_city() -> void:
	var base_y: float = 10.8
	var defs := [
		{"asset": "city_tower_a", "pos": Vector3(-2.0, base_y, -32.0), "yaw": 0.15, "scale": 1.12},
		{"asset": "city_tower_b", "pos": Vector3(-22.0, base_y, -15.0), "yaw": 0.55, "scale": 1.0},
		{"asset": "city_tower_b", "pos": Vector3(21.0, base_y, -16.0), "yaw": -0.35, "scale": 0.9},
		{"asset": "city_tower_c", "pos": Vector3(8.0, base_y, 1.0), "yaw": 0.25, "scale": 1.0},
		{"asset": "city_tower_c", "pos": Vector3(-15.0, base_y, 5.0), "yaw": -0.6, "scale": 0.82},
		{"asset": "city_arch", "pos": Vector3(0.0, base_y, 17.0), "yaw": PI, "scale": 1.0},
	]
	for d in defs:
		var xf := _xf(d["pos"], float(d["yaw"]), float(d["scale"]))
		_spawn_model(STRUCT + str(d["asset"]) + ".glb", xf, Layers.WORLD_BOTH, true)
	# Low citadel wings / crystal clusters framing the central island.
	for extra in [
		{"pos": Vector3(-38.0, base_y - 1.0, 2.0), "yaw": 0.4, "scale": 0.68},
		{"pos": Vector3(35.0, base_y - 1.0, -4.0), "yaw": 1.1, "scale": 0.62},
		{"pos": Vector3(0.0, base_y - 1.0, -50.0), "yaw": -0.2, "scale": 0.75},
	]:
		var xf := _xf(extra["pos"], float(extra["yaw"]), float(extra["scale"]))
		_spawn_model(STRUCT + "city_tower_b.glb", xf, Layers.WORLD_BOTH, true)

# ---------------------------------------------------------------------------
# Rib arch, dive barrier, jump ridges
# ---------------------------------------------------------------------------

func _build_rib_arch() -> void:
	var s: float = course.wrap_s(course.gates[1].s - 7.0)
	var xf: Transform3D = course.transform_at(s)
	_spawn_model(STRUCT + "rib_arch.glb", xf, Layers.WORLD_BOTH, true)
	_add_trimesh_collision_asset(STRUCT + "rib_arch.glb", xf, STRUCT + "rib_arch_col.glb")

func _build_dive_barrier() -> void:
	var g: GateSpec = course.gates[4]
	var xf := _path_xf(Vector3(g.position.x, 0.0, g.position.z), g.forward)
	_spawn_model(STRUCT + "dive_barrier.glb", xf, Layers.WORLD_BOTH, true)
	var ok: bool = _add_trimesh_collision_asset(STRUCT + "dive_barrier.glb", xf, STRUCT + "dive_barrier_col.glb")
	if not ok:
		# Fallback collision: solid slab from y -9 to +22, open below.
		var box_xf := Transform3D(Basis.IDENTITY, Vector3(g.position.x, 6.5, g.position.z))
		box_xf.basis = Basis.looking_at(g.forward, Vector3.UP)
		box_xf.origin = Vector3(g.position.x, 6.5, g.position.z) + g.forward * 0.0
		# Center the box around the gate, aligned with the course tangent.
		var local_center := Vector3(0.0, 6.5, 0.0)
		_add_box_collision(Transform3D(xf.basis, xf.origin + xf.basis * local_center), Vector3(68.0, 31.0, 24.0), "ColDiveBarrierFallback")
		if not _model_available(STRUCT + "dive_barrier.glb"):
			_spawn_fallback_box(Vector3(66.0, 24.0, 22.0), Transform3D(xf.basis, xf.origin + xf.basis * Vector3(0.0, 9.0, 0.0)), "Rock_Strata", Layers.WORLD_BOTH, true)

func _build_jump_walls() -> void:
	for obs in course.obstacles:
		var base_xf: Transform3D = obs.center_line_transform()
		var asset_name: String = "jump_wall_a.glb" if obs.index == 0 else "jump_wall_b.glb"
		var have_asset: bool = _model_available(STRUCT + asset_name)
		for i in range(-4, 5):
			var lx: float = float(i) * obs.segment_spacing
			var seg_xf: Transform3D = Transform3D(base_xf.basis, base_xf.origin + base_xf.basis * Vector3(lx, 0.0, 0.0))
			if have_asset:
				_spawn_model(STRUCT + asset_name, seg_xf, Layers.WORLD_BOTH, true)
			else:
				_spawn_fallback_box(Vector3(obs.segment_width, obs.height + 2.0, obs.thickness), Transform3D(seg_xf.basis, seg_xf.origin + seg_xf.basis * Vector3(0.0, (obs.height - 2.0) * 0.5, 0.0)), "Rock_Strata", Layers.WORLD_BOTH, true)
			var col_xf := Transform3D(seg_xf.basis, seg_xf.origin + seg_xf.basis * Vector3(0.0, (obs.height - 2.0) * 0.5, 0.0))
			_add_box_collision(col_xf, Vector3(obs.segment_width, obs.height + 2.0, obs.thickness), "Col_%s_%d" % [obs.id, i + 4])

# ---------------------------------------------------------------------------
# Gates, deep rings and currents
# ---------------------------------------------------------------------------

func _build_gate_arch_mesh(width: float, height: float, center_y: float) -> ArrayMesh:
	var half: float = width * 0.5
	var shoulder: float = height * 0.44
	var top_ry: float = height - shoulder
	var path_pts: Array[Vector2] = []
	# Right side upwards.
	path_pts.append(Vector2(half, 0.0))
	path_pts.append(Vector2(half, shoulder))
	# Elliptical top arc from right to left.
	for i in range(1, 28):
		var a: float = PI * float(i) / 28.0
		path_pts.append(Vector2(cos(a) * half, shoulder + sin(a) * top_ry))
	# Left side downwards.
	path_pts.append(Vector2(-half, shoulder))
	path_pts.append(Vector2(-half, 0.0))

	var pts: Array[Vector2] = []
	var normals: Array[Vector2] = []
	for i in path_pts.size():
		var prev: Vector2 = path_pts[maxi(i - 1, 0)]
		var next: Vector2 = path_pts[mini(i + 1, path_pts.size() - 1)]
		var tangent: Vector2 = (next - prev).normalized()
		if tangent.length_squared() < 0.0001:
			tangent = Vector2.UP
		var nrm := Vector2(-tangent.y, tangent.x)
		pts.append(path_pts[i])
		normals.append(nrm)
	# Rounded corners should not throw the offset off; the ribbon is thin, so a 0.16 m band is enough.
	var thickness: float = 0.34
	var verts := PackedVector3Array()
	var idx := PackedInt32Array()
	for i in pts.size():
		var p: Vector2 = pts[i] + Vector2(0.0, center_y)
		var n: Vector2 = normals[i]
		verts.append(Vector3(p.x + n.x * thickness, p.y + n.y * thickness, 0.0))
		verts.append(Vector3(p.x - n.x * thickness, p.y - n.y * thickness, 0.0))
	for i in pts.size() - 1:
		var a0: int = i * 2
		var a1: int = a0 + 1
		var b0: int = a0 + 2
		var b1: int = a0 + 3
		idx.append(a0)
		idx.append(b0)
		idx.append(a1)
		idx.append(a1)
		idx.append(b0)
		idx.append(b1)
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	arrays[Mesh.ARRAY_INDEX] = idx
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	return mesh

func _build_fallback_pylon(gate_xf: Transform3D, lateral: float, height: float = 7.0) -> void:
	var xf := Transform3D(gate_xf.basis, gate_xf.origin + gate_xf.basis * Vector3(lateral, height * 0.5, 0.0))
	_spawn_fallback_box(Vector3(0.55, height, 0.9), xf, "Gate_Metal", Layers.WORLD_BOTH, true)
	var glow_xf := Transform3D(gate_xf.basis, gate_xf.origin + gate_xf.basis * Vector3(lateral, height + 0.35, 0.0))
	var glow := _spawn_fallback_box(Vector3(0.32, 0.6, 0.32), glow_xf, "Boat_Emit", Layers.WORLD_BOTH, false)
	if glow != null:
		glow.material_override = gate_active_mat

func _build_gates() -> void:
	for g in course.gates:
		var base_xf := _path_xf(Vector3(g.position.x, 0.0, g.position.z), g.forward)
		if g.submerged:
			# The underwater gate is a glowing gateway below the Tauchschwelle rock bridge.
			var arch_sub := MeshInstance3D.new()
			arch_sub.name = "GateArch_%d" % g.index
			arch_sub.mesh = _build_gate_arch_mesh(g.width, g.opening_height, g.center_y)
			arch_sub.material_override = gate_inactive_mat
			arch_sub.layers = Layers.MAIN_ONLY
			arch_sub.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			arch_sub.transform = base_xf
			visual_root.add_child(arch_sub)
			gate_arches.append({"index": g.index, "node": arch_sub, "submerged": true})
			var gl := OmniLight3D.new()
			gl.name = "GateGlow_%d" % g.index
			gl.position = Vector3(g.position.x, g.center_y + 2.5, g.position.z)
			gl.light_color = Color(0.18, 0.86, 1.0)
			gl.light_energy = 5.0
			gl.omni_range = 38.0
			gl.omni_attenuation = 1.1
			gl.shadow_enabled = false
			visual_root.add_child(gl)
			gate_lights.append(gl)
			continue
		# Surface gates: generator arch plus Blender pylons (or fallback pylons).
		var arch := MeshInstance3D.new()
		arch.name = "GateArch_%d" % g.index
		arch.mesh = _build_gate_arch_mesh(g.width, g.opening_height, g.center_y)
		arch.material_override = gate_inactive_mat
		arch.layers = Layers.WORLD_BOTH
		arch.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		arch.transform = base_xf
		visual_root.add_child(arch)
		gate_arches.append({"index": g.index, "node": arch, "submerged": false})
		if g.index == 0:
			# Start/finish gantry asset plus its arch.
			var start_node: Node3D = _spawn_model(STRUCT + "start_gate.glb", base_xf, Layers.WORLD_BOTH, true)
			if start_node == null:
				_build_fallback_pylon(base_xf, -g.width * 0.5 - 1.8, 8.5)
				_build_fallback_pylon(base_xf, g.width * 0.5 + 1.8, 8.5)
			var start_glow := OmniLight3D.new()
			start_glow.name = "StartGlow"
			start_glow.position = Vector3(g.position.x, 7.5, g.position.z)
			start_glow.light_color = Color(1.0, 0.86, 0.60)
			start_glow.light_energy = 1.6
			start_glow.omni_range = 26.0
			start_glow.shadow_enabled = false
			visual_root.add_child(start_glow)
			gate_lights.append(start_glow)
		else:
			var pylon_asset := _model_available(STRUCT + "gate_pylon.glb")
			for side in [-1.0, 1.0]:
				var lat: float = float(side) * (g.width * 0.5 + 1.9)
				var pxf := Transform3D(base_xf.basis, base_xf.origin + base_xf.basis * Vector3(lat, 0.0, 0.0))
				if pylon_asset:
					_spawn_model(STRUCT + "gate_pylon.glb", pxf, Layers.WORLD_BOTH, true)
				else:
					_build_fallback_pylon(base_xf, lat, 7.0)

func _build_deep_eye() -> void:
	# Three collectible rings and local lights in the Tiefenauge shaft.
	for ring in course.depth_rings:
		var torus := TorusMesh.new()
		torus.outer_radius = ring.radius
		torus.inner_radius = ring.radius - 0.32
		torus.rings = 48
		torus.ring_segments = 10
		var mi := MeshInstance3D.new()
		mi.name = "DepthRing_%d" % ring.index
		mi.mesh = torus
		mi.material_override = ring_mat
		mi.layers = Layers.MAIN_ONLY
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		mi.position = ring.position
		visual_root.add_child(mi)
		var light := OmniLight3D.new()
		light.name = "DepthRingLight_%d" % ring.index
		light.position = ring.position + Vector3(0.0, 0.8, 0.0)
		light.light_color = Color(1.0, 0.78, 0.38)
		light.light_energy = 3.2
		light.omni_range = 26.0
		light.omni_attenuation = 1.1
		light.shadow_enabled = false
		visual_root.add_child(light)
		depth_ring_nodes.append({"node": mi, "light": light, "collected": false})
	# Surface marker above the Tiefenauge (not a race gate, just a beacon).
	var marker_torus := TorusMesh.new()
	marker_torus.outer_radius = 10.0
	marker_torus.inner_radius = 9.55
	marker_torus.rings = 64
	marker_torus.ring_segments = 10
	var marker := MeshInstance3D.new()
	marker.name = "DeepEyeSurfaceMarker"
	marker.mesh = marker_torus
	marker.material_override = ring_marker_mat
	marker.layers = Layers.MAIN_ONLY
	marker.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	marker.position = Vector3(CourseLayout.DEEP_EYE_CENTER.x, 0.75, CourseLayout.DEEP_EYE_CENTER.y)
	visual_root.add_child(marker)
	# A soft vertical beacon above the marker.
	var beam_mesh := CylinderMesh.new()
	beam_mesh.top_radius = 0.10
	beam_mesh.bottom_radius = 0.55
	beam_mesh.height = 26.0
	beam_mesh.radial_segments = 12
	beam_mesh.rings = 1
	var beam := MeshInstance3D.new()
	beam.name = "DeepEyeBeacon"
	beam.mesh = beam_mesh
	var beam_mat := _energy_mat(Color(0.22, 0.92, 1.0), 1.2, 0.5, 0.6, 0.35, 1.2)
	beam.material_override = beam_mat
	beam.layers = Layers.MAIN_ONLY
	beam.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	beam.position = Vector3(CourseLayout.DEEP_EYE_CENTER.x, 13.2, CourseLayout.DEEP_EYE_CENTER.y)
	visual_root.add_child(beam)
	marker_nodes.append(marker)
	# Sunken rib at the bottom of the shaft.
	var rib_xf := _xf(Vector3(CourseLayout.DEEP_EYE_CENTER.x, CourseLayout.DEEP_EYE_FLOOR + 0.6, CourseLayout.DEEP_EYE_CENTER.y), 0.45, 0.85)
	_spawn_model(TERRAIN + "sunken_rib.glb", rib_xf, Layers.MAIN_ONLY, false)

# ---------------------------------------------------------------------------
# Rocks, islands decorations, flora
# ---------------------------------------------------------------------------

func _place_rock(rel_asset: String, pos: Vector3, yaw_deg: float, scale_value: float, collide: bool = true, shadows: bool = true) -> Node3D:
	var xf := _xf(pos, deg_to_rad(yaw_deg), scale_value)
	var node: Node3D = _spawn_model(TERRAIN + rel_asset + ".glb", xf, Layers.WORLD_BOTH, shadows)
	if node == null:
		return null
	if collide:
		_add_trimesh_collision_asset(TERRAIN + rel_asset + ".glb", xf)
	return node

func _build_rocks() -> void:
	# Rosenstacheln: six spires lining the drift section between gates 2 and 3.
	var slalom := [
		{"s": 366.0, "lat": -24.0, "asset": "spire_b", "yaw": 25.0, "scale": 0.95},
		{"s": 392.0, "lat": 23.0, "asset": "spire_a", "yaw": 140.0, "scale": 0.9},
		{"s": 418.0, "lat": -23.0, "asset": "spire_a", "yaw": 280.0, "scale": 1.05},
		{"s": 444.0, "lat": 24.0, "asset": "spire_b", "yaw": 70.0, "scale": 1.0},
		{"s": 470.0, "lat": -23.0, "asset": "spire_c", "yaw": 200.0, "scale": 0.82},
		{"s": 485.0, "lat": 23.0, "asset": "spire_a", "yaw": 10.0, "scale": 0.85},
	]
	for d in slalom:
		var p: Vector3 = course.point_at(float(d.s), float(d.lat))
		_place_rock(str(d.asset), Vector3(p.x, 0.0, p.z), float(d.yaw), float(d.scale), true)

	# Sturmsporn sea stacks outside the hairpin.
	_place_rock("seastack_a", Vector3(-382.0, 0.0, 82.0), 20.0, 1.55, true)
	_place_rock("spire_b", Vector3(-412.0, 0.0, 36.0), 160.0, 1.15, true)
	_place_rock("seastack_b", Vector3(-350.0, 0.0, 148.0), 80.0, 1.1, true)

	# Decorative formations around the bay. They are only placed if they stay
	# well clear of the racing line.
	var decor := [
		{"asset": "spire_d", "pos": Vector3(-70.0, 0.0, 310.0), "yaw": 30.0, "scale": 0.9},
		{"asset": "spire_a", "pos": Vector3(100.0, 0.0, 335.0), "yaw": 110.0, "scale": 0.95},
		{"asset": "spire_b", "pos": Vector3(412.0, 0.0, 168.0), "yaw": 200.0, "scale": 1.05},
		{"asset": "spire_c", "pos": Vector3(245.0, 0.0, 72.0), "yaw": 20.0, "scale": 1.0},
		{"asset": "spire_a", "pos": Vector3(-152.0, 0.0, 96.0), "yaw": 75.0, "scale": 0.85},
		{"asset": "seastack_b", "pos": Vector3(-390.0, 0.0, 262.0), "yaw": 130.0, "scale": 1.2},
		{"asset": "spire_d", "pos": Vector3(408.0, 0.0, -192.0), "yaw": 280.0, "scale": 0.85},
		{"asset": "spire_b", "pos": Vector3(165.0, 0.0, -345.0), "yaw": 40.0, "scale": 1.0},
		{"asset": "spire_a", "pos": Vector3(-255.0, 0.0, -362.0), "yaw": 190.0, "scale": 1.0},
		{"asset": "spire_c", "pos": Vector3(310.0, 0.0, 293.0), "yaw": 260.0, "scale": 0.9},
		{"asset": "seastack_a", "pos": Vector3(-38.0, 0.0, 84.0), "yaw": 0.0, "scale": 0.9},
		{"asset": "spire_b", "pos": Vector3(-286.0, 0.0, 315.0), "yaw": 220.0, "scale": 0.9},
		{"asset": "spire_a", "pos": Vector3(244.0, 0.0, -345.0), "yaw": 60.0, "scale": 0.9},
	]
	for d in decor:
		var pos: Vector3 = d["pos"]
		if course.distance_to_centerline(pos) < 44.0:
			continue
		if Vector2(pos.x, pos.z).distance_to(CourseLayout.DEEP_EYE_CENTER) < 72.0:
			continue
		_place_rock(str(d.asset), pos, float(d.yaw), float(d.scale), true)

func _collect_mesh_parts(node: Node, parent_xf: Transform3D, out: Array, is_root: bool = true) -> void:
	var xf: Transform3D = parent_xf
	if not is_root and node is Node3D:
		xf = parent_xf * (node as Node3D).transform
	if node is MeshInstance3D:
		var mi := node as MeshInstance3D
		if mi.mesh != null:
			out.append({"mesh": mi.mesh, "xform": xf})
	for child in node.get_children():
		_collect_mesh_parts(child, xf, out, false)

func _scatter_asset(rel_asset: String, transforms: Array, layers_mask: int = Layers.MAIN_ONLY, shadows: bool = false) -> void:
	var path := _asset(rel_asset)
	if transforms.is_empty() or not ResourceLoader.exists(path):
		if not ResourceLoader.exists(path) and not warnings.has(rel_asset):
			warnings.append(rel_asset)
		return
	var res: Resource = load(path)
	if not (res is PackedScene):
		return
	var inst: Node = (res as PackedScene).instantiate()
	var parts: Array = []
	_collect_mesh_parts(inst, Transform3D.IDENTITY, parts, true)
	for part in parts:
		var mesh: Mesh = part["mesh"]
		var local_xf: Transform3D = part["xform"]
		for surf in mesh.get_surface_count():
			var arrays: Array = mesh.surface_get_arrays(surf)
			if arrays.is_empty():
				continue
			var single := ArrayMesh.new()
			single.add_surface_from_arrays(mesh.surface_get_primitive_type(surf), arrays)
			var raw: String = ""
			var src_mat: Material = mesh.surface_get_material(surf)
			if src_mat != null:
				raw = src_mat.resource_name
			var mat: Material = binder.resolve(raw)
			if mat == null:
				mat = binder.materials["Coral_Body"]
			var mm := MultiMesh.new()
			mm.transform_format = MultiMesh.TRANSFORM_3D
			mm.mesh = single
			mm.instance_count = transforms.size()
			for i in transforms.size():
				var base: Transform3D = transforms[i]
				mm.set_instance_transform(i, base * local_xf)
			var mmi := MultiMeshInstance3D.new()
			mmi.name = "Scatter_" + rel_asset.get_file().get_basename()
			mmi.multimesh = mm
			mmi.material_override = mat
			mmi.layers = layers_mask
			mmi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON if shadows else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
			visual_root.add_child(mmi)
	inst.free()

func _build_flora() -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = 90210
	var assets := ["coral_fan_a", "coral_fan_b", "coral_tube_a", "coral_tube_b", "coral_rock_a", "coral_rock_b"]
	var batches := {}
	for a in assets:
		batches[a] = []
	# Shallow coral garden around the Glasrinne (seabed around -7 m there).
	var center := Vector2(95.0, -215.0)
	var placed := 0
	var attempts := 0
	while placed < 52 and attempts < 600:
		attempts += 1
		var r: float = sqrt(rng.randf()) * 56.0
		var ang: float = rng.randf() * TAU
		var pos := Vector3(center.x + cos(ang) * r, -7.1, center.y + sin(ang) * r)
		if Vector2(pos.x, pos.z).distance_to(CourseLayout.DEEP_EYE_CENTER) < 44.0:
			continue
		if course.distance_to_centerline(pos) < 13.0:
			continue
		var asset: String = assets[rng.randi_range(0, assets.size() - 1)]
		if not _model_available(TERRAIN + asset + ".glb"):
			continue
		var xf := _xf(pos, rng.randf() * TAU, rng.randf_range(0.7, 1.35))
		batches[asset].append(xf)
		placed += 1
	# A few small kelp clusters inside the coral zone, kept low.
	var kelp_transforms: Array = []
	attempts = 0
	while kelp_transforms.size() < 10 and attempts < 120:
		attempts += 1
		var r2: float = sqrt(rng.randf()) * 40.0
		var ang2: float = rng.randf() * TAU
		var p2 := Vector3(center.x + cos(ang2) * r2, -7.0, center.y + sin(ang2) * r2)
		if course.distance_to_centerline(p2) < 16.0:
			continue
		if not _model_available(TERRAIN + "kelp_a.glb"):
			continue
		kelp_transforms.append(_xf(p2, rng.randf() * TAU, rng.randf_range(0.34, 0.52)))
	for a in assets:
		_scatter_asset(TERRAIN + a + ".glb", batches[a], Layers.MAIN_ONLY, false)
	_scatter_asset(TERRAIN + "kelp_a.glb", kelp_transforms, Layers.MAIN_ONLY, false)

	# Deep garden at the bottom of the Tiefenauge shaft.
	var deep_center := CourseLayout.DEEP_EYE_CENTER
	var deep_batches := {}
	for a in assets:
		deep_batches[a] = []
	for i in 46:
		var r3: float = sqrt(rng.randf()) * 22.0
		var ang3: float = rng.randf() * TAU
		var p3 := Vector3(deep_center.x + cos(ang3) * r3, CourseLayout.DEEP_EYE_FLOOR + 0.8, deep_center.y + sin(ang3) * r3)
		# Keep the very centre clear for the sunken rib.
		if Vector2(p3.x, p3.z).distance_to(deep_center) < 4.5:
			continue
		var asset3: String = assets[rng.randi_range(0, assets.size() - 1)]
		if not _model_available(TERRAIN + asset3 + ".glb"):
			continue
		deep_batches[asset3].append(_xf(p3, rng.randf() * TAU, rng.randf_range(0.9, 1.7)))
	for a in assets:
		_scatter_asset(TERRAIN + a + ".glb", deep_batches[a], Layers.MAIN_ONLY, false)
	var deep_kelp: Array = []
	for i in 30:
		var r4: float = rng.randf_range(6.0, 25.0)
		var ang4: float = rng.randf() * TAU
		var p4 := Vector3(deep_center.x + cos(ang4) * r4, CourseLayout.DEEP_EYE_FLOOR + 0.8, deep_center.y + sin(ang4) * r4)
		var kelp_asset: String = "kelp_b" if i % 2 == 0 else "kelp_a"
		if not _model_available(TERRAIN + kelp_asset + ".glb"):
			continue
		deep_kelp.append({"asset": kelp_asset, "xf": _xf(p4, rng.randf() * TAU, rng.randf_range(0.9, 1.7))})
	var kelp_a_xf: Array = []
	var kelp_b_xf: Array = []
	for item in deep_kelp:
		if str(item["asset"]) == "kelp_a":
			kelp_a_xf.append(item["xf"])
		else:
			kelp_b_xf.append(item["xf"])
	_scatter_asset(TERRAIN + "kelp_a.glb", kelp_a_xf, Layers.MAIN_ONLY, false)
	_scatter_asset(TERRAIN + "kelp_b.glb", kelp_b_xf, Layers.MAIN_ONLY, false)

func _build_currents() -> void:
	var noise_tex: Texture2D = binder._load_tex("foam_noise.png", null) if binder != null else null
	for cur in course.currents:
		var verts := PackedVector3Array()
		var uvs := PackedVector2Array()
		var norms := PackedVector3Array()
		var indices := PackedInt32Array()
		var step: float = 2.5
		var run_len: float = cur.s_end - cur.s_start
		var count: int = int(ceil(run_len / step))
		for i in count + 1:
			var s: float = cur.s_start + float(i) * step
			s = minf(s, cur.s_end)
			var left: Vector3 = course.point_at(s, cur.lateral_offset - cur.half_width, 0.14)
			var right: Vector3 = course.point_at(s, cur.lateral_offset + cur.half_width, 0.14)
			verts.append(left)
			verts.append(right)
			norms.append(Vector3.UP)
			norms.append(Vector3.UP)
			var v_coord: float = (s - cur.s_start) / 18.0
			uvs.append(Vector2(0.0, v_coord))
			uvs.append(Vector2(1.0, v_coord))
		for i in count:
			var b: int = i * 2
			indices.append(b)
			indices.append(b + 2)
			indices.append(b + 1)
			indices.append(b + 1)
			indices.append(b + 2)
			indices.append(b + 3)
		var arrays := []
		arrays.resize(Mesh.ARRAY_MAX)
		arrays[Mesh.ARRAY_VERTEX] = verts
		arrays[Mesh.ARRAY_NORMAL] = norms
		arrays[Mesh.ARRAY_TEX_UV] = uvs
		arrays[Mesh.ARRAY_INDEX] = indices
		var mesh := ArrayMesh.new()
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
		var mi := MeshInstance3D.new()
		mi.name = "Current_" + cur.id
		mi.mesh = mesh
		var mat := ShaderMaterial.new()
		mat.shader = CURRENT_SHADER
		mat.set_shader_parameter("color", Color(0.18, 0.94, 0.84))
		mat.set_shader_parameter("opacity", 0.62)
		mat.set_shader_parameter("wave_time", 0.0)
		mi.material_override = mat
		mi.layers = Layers.MAIN_ONLY
		mi.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		visual_root.add_child(mi)
		current_mats.append(mat)

func _build_surface_marker() -> void:
	# Subtle floating markers at the current lanes help readability from the surface.
	pass

# ---------------------------------------------------------------------------
# Runtime state updates
# ---------------------------------------------------------------------------

func set_gate_states(next_gate: int, highlight: bool, free_ride: bool, finished: bool) -> void:
	for entry in gate_arches:
		var gi: int = int(entry["index"])
		var mat: ShaderMaterial = gate_idle_mat if free_ride else gate_inactive_mat
		if highlight and not finished and gi == next_gate:
			mat = gate_gold_mat if gi == 0 else gate_active_mat
		var node: MeshInstance3D = entry["node"]
		if is_instance_valid(node):
			node.material_override = mat

func set_ring_collected(index: int, collected: bool) -> void:
	if index < 0 or index >= depth_ring_nodes.size():
		return
	var entry: Dictionary = depth_ring_nodes[index]
	var node: MeshInstance3D = entry["node"]
	var light: OmniLight3D = entry["light"]
	if is_instance_valid(node):
		node.visible = not collected
	if is_instance_valid(light):
		light.visible = not collected

func set_depth_fx_level(level: int) -> void:
	# Reserved for quality-dependent underwater decoration toggles.
	for node in marker_nodes:
		if is_instance_valid(node):
			node.visible = level >= 0
