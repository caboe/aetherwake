extends Node3D
class_name BoatFX
## Wake ribbon, splash bursts, surface spray and underwater bubbles for NACRE-7.

const WAKE_SHADER := preload("res://src/fx/wake.gdshader")
const WAKE_LIFETIME := 2.7
const WAKE_INTERVAL := 0.038
const MAX_WAKE_POINTS := 72

var boat: Boat
var world: World
var wave_field: WaveField = WaveField.new()

var _wake_mesh: MeshInstance3D
var _wake_mat: ShaderMaterial
var _wake_points: Array = []
var _emit_timer: float = 0.0
var _fx_time: float = 0.0
var _last_emit_pos: Vector3 = Vector3.ZERO

var _splash_pool: Array[CPUParticles3D] = []
var _splash_next: int = 0
var _spray: CPUParticles3D
var _bubbles: CPUParticles3D
var _bubble_mesh_mat: StandardMaterial3D
var _quad: QuadMesh

func setup(boat_ref: Boat, world_ref: World) -> void:
	boat = boat_ref
	world = world_ref
	wave_field = boat.wave_field
	_build_wake()
	_build_particles()
	if not boat.breached.is_connected(_on_breached):
		boat.breached.connect(_on_breached)
		boat.landed.connect(_on_landed)
		boat.collided.connect(_on_collided)
		boat.respawned.connect(_on_respawned)

func _make_particle_material(color: Color, additive: bool = false) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	m.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	m.albedo_color = color
	m.billboard_mode = BaseMaterial3D.BILLBOARD_PARTICLES
	m.billboard_keep_scale = true
	m.vertex_color_use_as_albedo = true
	m.cull_mode = BaseMaterial3D.CULL_DISABLED
	m.no_depth_test = false
	return m

func _build_particles() -> void:
	_quad = QuadMesh.new()
	_quad.size = Vector2(0.22, 0.22)
	var spray_mat := _make_particle_material(Color(0.88, 0.97, 1.0, 0.62))
	_quad.material = spray_mat
	for i in 5:
		var p := CPUParticles3D.new()
		p.emitting = false
		p.one_shot = true
		p.amount = 28
		p.lifetime = 1.05
		p.explosiveness = 0.92
		p.randomness = 0.5
		p.direction = Vector3(0, 1, 0)
		p.spread = 62.0
		p.initial_velocity_min = 3.0
		p.initial_velocity_max = 10.0
		p.gravity = Vector3(0, -11.0, 0)
		p.damping_min = 0.8
		p.damping_max = 2.2
		p.scale_amount_min = 0.6
		p.scale_amount_max = 2.2
		p.mesh = _quad
		p.color = Color(0.86, 0.96, 1.0, 0.8)
		p.layers = Layers.MAIN_ONLY
		p.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		p.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
		add_child(p)
		_splash_pool.append(p)

	var spray_quad := QuadMesh.new()
	spray_quad.size = Vector2(0.18, 0.18)
	spray_quad.material = _make_particle_material(Color(0.88, 0.97, 1.0, 0.46))
	_spray = CPUParticles3D.new()
	_spray.emitting = false
	_spray.amount = 36
	_spray.lifetime = 0.62
	_spray.explosiveness = 0.0
	_spray.randomness = 0.6
	_spray.direction = Vector3(0, 1, 0)
	_spray.spread = 38.0
	_spray.initial_velocity_min = 1.6
	_spray.initial_velocity_max = 4.6
	_spray.gravity = Vector3(0, -8.5, 0)
	_spray.scale_amount_min = 0.5
	_spray.scale_amount_max = 1.9
	_spray.mesh = spray_quad
	_spray.color = Color(0.86, 0.96, 1.0, 0.6)
	_spray.layers = Layers.MAIN_ONLY
	_spray.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_spray.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	add_child(_spray)

	var bubble_quad := QuadMesh.new()
	bubble_quad.size = Vector2(0.11, 0.11)
	var bubble_mat := _make_particle_material(Color(0.62, 0.90, 1.0, 0.55))
	bubble_quad.material = bubble_mat
	_bubbles = CPUParticles3D.new()
	_bubbles.emitting = false
	_bubbles.amount = 26
	_bubbles.lifetime = 1.7
	_bubbles.explosiveness = 0.0
	_bubbles.randomness = 0.7
	_bubbles.direction = Vector3(0, 1, 0)
	_bubbles.spread = 30.0
	_bubbles.initial_velocity_min = 0.6
	_bubbles.initial_velocity_max = 1.8
	_bubbles.gravity = Vector3(0, 1.8, 0)
	_bubbles.scale_amount_min = 0.45
	_bubbles.scale_amount_max = 1.5
	_bubbles.mesh = bubble_quad
	_bubbles.color = Color(0.62, 0.90, 1.0, 0.6)
	_bubbles.layers = Layers.MAIN_ONLY
	_bubbles.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_bubbles.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	add_child(_bubbles)

func _build_wake() -> void:
	_wake_mesh = MeshInstance3D.new()
	_wake_mesh.name = "WakeRibbon"
	_wake_mesh.layers = Layers.MAIN_ONLY
	_wake_mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_wake_mesh.material_override = _make_wake_material()
	_wake_mat = _wake_mesh.material_override as ShaderMaterial
	add_child(_wake_mesh)

func _make_wake_material() -> ShaderMaterial:
	var mat := ShaderMaterial.new()
	mat.shader = WAKE_SHADER
	var binder: MaterialBinder = MaterialBinder.get_shared()
	var foam: Texture2D = binder._textures.get("foam_noise.png", null)
	if foam != null:
		mat.set_shader_parameter("foam_tex", foam)
	mat.set_shader_parameter("opacity", 0.88)
	mat.set_shader_parameter("fx_time", 0.0)
	return mat

func clear() -> void:
	_wake_points.clear()
	if _wake_mesh != null:
		_wake_mesh.mesh = null
	if _spray != null:
		_spray.emitting = false
	if _bubbles != null:
		_bubbles.emitting = false

func _on_respawned(_new_mode: int) -> void:
	clear()

func _on_breached(pos: Vector3, vertical_speed: float) -> void:
	var strength: float = clampf(vertical_speed / 11.0, 0.7, 1.6)
	spawn_splash(pos, strength)
	_add_wake_burst(pos, strength)

func _on_landed(pos: Vector3, clean: bool, quality: float, went_under: bool, big: bool) -> void:
	var strength: float = clampf(0.7 + (1.0 - quality) * 0.9 + (0.3 if big else 0.0), 0.6, 1.7)
	spawn_splash(pos, strength)
	_add_wake_burst(pos, strength)

func _on_collided(pos: Vector3, strength: float) -> void:
	spawn_splash(pos, clampf(strength / 22.0, 0.4, 1.2))

func spawn_splash(pos: Vector3, strength: float = 1.0) -> void:
	if _splash_pool.is_empty():
		return
	var p: CPUParticles3D = _splash_pool[_splash_next % _splash_pool.size()]
	_splash_next += 1
	var wh: float = wave_field.height(pos.x, pos.z, boat.water_time if boat != null else 0.0)
	p.global_position = Vector3(pos.x, maxf(pos.y, wh) + 0.15, pos.z)
	p.initial_velocity_min = 2.4 * strength
	p.initial_velocity_max = 8.5 * strength
	p.amount = int(clampf(20.0 + 18.0 * strength, 18.0, 44.0))
	p.lifetime = clampf(0.8 + 0.3 * strength, 0.7, 1.3)
	p.restart()
	p.emitting = true

func _add_wake_burst(pos: Vector3, strength: float) -> void:
	var wh: float = wave_field.height(pos.x, pos.z, boat.water_time if boat != null else 0.0)
	_wake_points.append({"pos": Vector3(pos.x, wh, pos.z), "age": 0.0, "width": 1.0 + 0.8 * strength, "strength": 1.5 * strength})

func _process(delta: float) -> void:
	_fx_time += delta
	if boat == null:
		return
	if _wake_mat != null:
		_wake_mat.set_shader_parameter("fx_time", _fx_time)
	# Age wake samples.
	for s in _wake_points:
		s["age"] = float(s["age"]) + delta
	while not _wake_points.is_empty() and float(_wake_points[0]["age"]) > WAKE_LIFETIME:
		_wake_points.pop_front()
	var speed_ratio: float = clampf(boat.speed_ms / 34.0, 0.0, 1.4)
	var surface_moving: bool = boat.mode == Boat.Mode.SURFACE and boat.speed_ms > 4.0
	_emit_timer -= delta
	if surface_moving and _emit_timer <= 0.0:
		_emit_timer = WAKE_INTERVAL
		var fwd: Vector3 = boat.render_forward()
		var stern: Vector3 = boat.render_position() - fwd * 3.2
		if _last_emit_pos != Vector3.ZERO and stern.distance_to(_last_emit_pos) > 28.0:
			_wake_points.clear()
		_last_emit_pos = stern
		var wh: float = wave_field.height(stern.x, stern.z, boat.water_time)
		_wake_points.append({
			"pos": Vector3(stern.x, wh, stern.z),
			"age": 0.0,
			"width": 0.34 + 0.55 * speed_ratio + (0.35 if boat.boost_active else 0.0),
			"strength": clampf(0.45 + speed_ratio * 0.65 + (0.2 if boat.boost_active else 0.0), 0.0, 1.3),
		})
		if _wake_points.size() > MAX_WAKE_POINTS:
			_wake_points.pop_front()
	_rebuild_wake()
	# Continuous surface spray at the stern.
	if _spray != null:
		var want_spray: bool = surface_moving and speed_ratio > 0.18
		_spray.emitting = want_spray
		if want_spray:
			var fwd2: Vector3 = boat.render_forward()
			var p: Vector3 = boat.render_position() - fwd2 * 3.6 + Vector3.UP * 0.15
			var wh2: float = wave_field.height(p.x, p.z, boat.water_time)
			_spray.global_position = Vector3(p.x, wh2 + 0.1, p.z)
	# Bubbles while submerged.
	if _bubbles != null:
		var want_bubbles: bool = boat.mode == Boat.Mode.SUBMERGED and not boat.is_frozen
		_bubbles.emitting = want_bubbles
		if want_bubbles:
			var fwd3: Vector3 = boat.render_forward()
			_bubbles.global_position = boat.render_position() - fwd3 * 3.4 + Vector3.UP * 0.2

func _rebuild_wake() -> void:
	if _wake_mesh == null:
		return
	var count: int = _wake_points.size()
	if count < 2:
		_wake_mesh.mesh = null
		return
	var verts := PackedVector3Array()
	var normals := PackedVector3Array()
	var uvs := PackedVector2Array()
	var indices := PackedInt32Array()
	# Newest first so triangles build smoothly from stern to older points.
	for i in count:
		var s: Dictionary = _wake_points[count - 1 - i]
		var age_ratio: float = clampf(float(s["age"]) / WAKE_LIFETIME, 0.0, 1.0)
		var pos: Vector3 = s["pos"]
		var base_width: float = float(s["width"])
		# The ribbon expands as it ages like a foam wake fan.
		var half_width: float = 0.28 + base_width * (0.65 + age_ratio * 2.8)
		var prev_pos: Vector3 = _wake_points[maxi(count - 2 - i, 0)]["pos"]
		var next_pos: Vector3 = _wake_points[mini(count - 1 - i + 1, count - 1)]["pos"]
		var tangent: Vector3 = next_pos - prev_pos
		if i == 0:
			tangent = pos - _wake_points[count - 2]["pos"]
		elif i == count - 1:
			tangent = _wake_points[0]["pos"] - _wake_points[1]["pos"]
		var fwd_delta := Vector3(tangent.x, 0.0, tangent.z)
		if fwd_delta.length_squared() < 0.0001:
			fwd_delta = Vector3(0, 0, -1)
		fwd_delta = fwd_delta.normalized()
		var side := Vector3(-fwd_delta.z, 0.0, fwd_delta.x)
		var strength: float = clampf(float(s["strength"]), 0.0, 1.2)
		var y_new: float = wave_field.height(pos.x, pos.z, _wave_time_ref()) + 0.075
		if i > 0 and strength > 1.1:
			# Unusually strong wake samples (breaches, landings) sit slightly higher and wider.
			half_width += 0.35
		var center_now := Vector3(pos.x, y_new, pos.z)
		verts.append(center_now - side * half_width)
		verts.append(center_now + side * half_width)
		normals.append(Vector3.UP)
		normals.append(Vector3.UP)
		uvs.append(Vector2(0.0, age_ratio))
		uvs.append(Vector2(1.0, age_ratio))
	for i in count - 1:
		var a: int = i * 2
		indices.append(a)
		indices.append(a + 1)
		indices.append(a + 2)
		indices.append(a + 1)
		indices.append(a + 3)
		indices.append(a + 2)
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	arrays[Mesh.ARRAY_NORMAL] = normals
	arrays[Mesh.ARRAY_TEX_UV] = uvs
	arrays[Mesh.ARRAY_INDEX] = indices
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	_wake_mesh.mesh = mesh

func _wave_time_ref() -> float:
	if boat != null:
		return boat.water_time
	return 0.0
