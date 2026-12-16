extends Node3D
class_name WaterSurface
## Ocean surface: shared radial mesh with an above-water and an underside shader.
## The mesh follows the camera and stays on the world plane; waves are evaluated
## in world space, so the surface does not swim.

const TOP_SHADER := preload("res://src/water/water.gdshader")
const UNDER_SHADER := preload("res://src/water/water_underside.gdshader")
const MAX_RADIUS := 1150.0
const SNAP := 4.0

var main_camera: Camera3D = null
var reflection: PlanarReflection = null
var quality_level: int = 2
var wave_time: float = 0.0
var _top_mesh: MeshInstance3D
var _bottom_mesh: MeshInstance3D
var _top_mat: ShaderMaterial
var _bottom_mat: ShaderMaterial
var _radial_mesh: ArrayMesh
var _refl_placeholder: ImageTexture
var _normal_a_fallback: ImageTexture
var _normal_b_fallback: ImageTexture
var _foam_fallback: ImageTexture
var _caustic_fallback: ImageTexture
var _tex_normal_a: Texture2D
var _tex_normal_b: Texture2D
var _tex_foam: Texture2D
var _tex_caustic: Texture2D

func _ready() -> void:
	process_priority = 20
	# The surface follows the camera in _process by snapping to a 4 m grid.
	# Physics interpolation would smear those snap jumps; disable it for this node.
	physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	_build_fallbacks()
	_load_textures()
	_top_mat = ShaderMaterial.new()
	_top_mat.shader = TOP_SHADER
	_bottom_mat = ShaderMaterial.new()
	_bottom_mat.shader = UNDER_SHADER
	_top_mesh = MeshInstance3D.new()
	_top_mesh.name = "WaterTop"
	_top_mesh.layers = Layers.MAIN_ONLY
	_top_mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_top_mesh.extra_cull_margin = 4.0
	_top_mesh.material_override = _top_mat
	add_child(_top_mesh)
	_bottom_mesh = MeshInstance3D.new()
	_bottom_mesh.name = "WaterUnderside"
	_bottom_mesh.layers = Layers.MAIN_ONLY
	_bottom_mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_bottom_mesh.extra_cull_margin = 4.0
	_bottom_mesh.material_override = _bottom_mat
	add_child(_bottom_mesh)
	_apply_quality()
	_set_reflection_placeholder()

func _build_fallbacks() -> void:
	var img := Image.create(4, 4, false, Image.FORMAT_RGBA8)
	img.fill(Color(0.42, 0.62, 0.68, 1.0))
	_refl_placeholder = ImageTexture.create_from_image(img)
	_normal_a_fallback = WaveField.make_normal_texture(256, 4242)
	_normal_b_fallback = WaveField.make_normal_texture(256, 9191)
	_foam_fallback = _make_noise_texture(256, 1717, 0.35, 0.9, 1.0)
	_caustic_fallback = _make_noise_texture(256, 2727, 0.5, 0.8, 1.0)

func _make_noise_texture(size: int, seed_value: int, min_value: float, contrast: float, bias: float) -> ImageTexture:
	var noise := FastNoiseLite.new()
	noise.seed = seed_value
	noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	noise.frequency = 0.035
	noise.fractal_octaves = 3
	var img := Image.create(size, size, false, Image.FORMAT_RGB8)
	for y in size:
		for x in size:
			# Sample on a torus so the fallback tiles without seams.
			var u: float = float(x) / float(size) * TAU
			var v: float = float(y) / float(size) * TAU
			var nx: float = cos(u) * 1.8 + 5.0
			var nz: float = sin(u) * 1.8 + 5.0
			var val: float = noise.get_noise_3d(nx + noise.get_noise_2d(cos(v) * 2.0, sin(v) * 2.0), nz, cos(v) * 1.8 + sin(u) * 0.5)
			val = clampf(0.5 + val * contrast * 0.9, 0.0, 1.0)
			var rgb: float = clampf(min_value + val * (bias * (1.0 - min_value)), 0.0, 1.0)
			img.set_pixel(x, y, Color(rgb, rgb, rgb))
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)

func _load_tex(path: String, fallback: Texture2D) -> Texture2D:
	if ResourceLoader.exists(path):
		var res: Resource = load(path)
		if res is Texture2D:
			return res as Texture2D
	return fallback

func _load_textures() -> void:
	_tex_normal_a = _load_tex("res://assets/textures/water_normal_a.png", _normal_a_fallback)
	_tex_normal_b = _load_tex("res://assets/textures/water_normal_b.png", _normal_b_fallback)
	_tex_foam = _load_tex("res://assets/textures/foam_noise.png", _foam_fallback)
	_tex_caustic = _load_tex("res://assets/textures/caustics.png", _caustic_fallback)

func _set_reflection_placeholder() -> void:
	if _top_mat != null:
		_top_mat.set_shader_parameter("reflection_tex", _refl_placeholder)
		_top_mat.set_shader_parameter("refl_enabled", 0.0)
		_top_mat.set_shader_parameter("refl_strength", 0.0)

func bind_reflection(refl: PlanarReflection) -> void:
	reflection = refl
	if reflection != null and _top_mat != null:
		var tex: Texture2D = reflection.get_texture()
		if tex != null:
			_top_mat.set_shader_parameter("reflection_tex", tex)

func set_reflection_active(active: bool, strength: float) -> void:
	if _top_mat == null:
		return
	if active and reflection != null:
		var tex: Texture2D = reflection.get_texture()
		if tex != null:
			_top_mat.set_shader_parameter("reflection_tex", tex)
		_top_mat.set_shader_parameter("refl_enabled", 1.0)
		_top_mat.set_shader_parameter("refl_strength", clampf(strength, 0.0, 1.0))
	else:
		_top_mat.set_shader_parameter("refl_enabled", 0.0)
		_top_mat.set_shader_parameter("refl_strength", 0.0)

func set_quality(level: int) -> void:
	quality_level = clampi(level, 0, 2)
	if _top_mat != null:
		_apply_quality()

func _apply_quality() -> void:
	_radial_mesh = _build_radial_mesh(quality_level)
	_top_mesh.mesh = _radial_mesh
	_bottom_mesh.mesh = _radial_mesh
	_top_mesh.custom_aabb = AABB(Vector3(-MAX_RADIUS, -2.0, -MAX_RADIUS), Vector3(MAX_RADIUS * 2.0, 4.0, MAX_RADIUS * 2.0))
	_bottom_mesh.custom_aabb = _top_mesh.custom_aabb

	var detail: float = [0.55, 0.82, 1.0][quality_level]
	_top_mat.set_shader_parameter("wave_time", wave_time)
	_top_mat.set_shader_parameter("shallow_color", Color(0.22, 0.86, 0.79))
	_top_mat.set_shader_parameter("deep_color", Color(0.018, 0.19, 0.235))
	_top_mat.set_shader_parameter("sky_tint", Color(0.48, 0.74, 0.84))
	_top_mat.set_shader_parameter("foam_color", Color(0.90, 0.98, 0.98))
	_top_mat.set_shader_parameter("normal_a", _tex_normal_a)
	_top_mat.set_shader_parameter("normal_b", _tex_normal_b)
	_top_mat.set_shader_parameter("foam_noise", _tex_foam)
	_top_mat.set_shader_parameter("detail_strength", detail)
	_top_mat.set_shader_parameter("foam_amount", 1.0)
	_top_mat.set_shader_parameter("scroll_speed", 1.0)

	_bottom_mat.set_shader_parameter("wave_time", wave_time)
	_bottom_mat.set_shader_parameter("window_zenith", Color(0.30, 0.68, 0.82))
	_bottom_mat.set_shader_parameter("window_horizon", Color(0.86, 0.90, 0.82))
	_bottom_mat.set_shader_parameter("tir_color", Color(0.025, 0.21, 0.25))
	_bottom_mat.set_shader_parameter("tir_glow", Color(0.09, 0.46, 0.48))
	_bottom_mat.set_shader_parameter("normal_a", _tex_normal_a)
	_bottom_mat.set_shader_parameter("normal_b", _tex_normal_b)
	_bottom_mat.set_shader_parameter("caustic_tex", _tex_caustic)
	_bottom_mat.set_shader_parameter("detail_strength", detail)

func _build_radial_mesh(level: int) -> ArrayMesh:
	var segments: int = [72, 104, 144][level]
	var radii: Array = []
	if level == 2:
		radii = [1.0, 2.0, 3.5, 5.0, 7.0, 9.0, 11.5, 14.0, 17.0, 20.0, 24.0, 28.0, 33.0, 39.0, 46.0, 54.0, 64.0, 76.0, 90.0, 108.0, 130.0, 158.0, 195.0, 245.0, 310.0, 400.0, 520.0, 680.0, 880.0, 1120.0]
	elif level == 1:
		radii = [1.0, 2.5, 4.5, 7.0, 10.0, 14.0, 19.0, 25.0, 32.0, 41.0, 52.0, 66.0, 84.0, 108.0, 140.0, 185.0, 245.0, 330.0, 450.0, 620.0, 880.0, 1140.0]
	else:
		radii = [1.5, 3.5, 6.5, 10.0, 15.0, 22.0, 31.0, 44.0, 62.0, 88.0, 125.0, 180.0, 260.0, 380.0, 560.0, 820.0, 1140.0]
	var verts := PackedVector3Array()
	var normals := PackedVector3Array()
	var indices := PackedInt32Array()
	verts.append(Vector3.ZERO)
	normals.append(Vector3.UP)
	var ring_count := radii.size()
	for ri in ring_count:
		var r: float = float(radii[ri])
		for s in segments:
			var a: float = TAU * float(s) / float(segments)
			verts.append(Vector3(cos(a) * r, 0.0, sin(a) * r))
			normals.append(Vector3.UP)
	# Center fan.
	for s in segments:
		var a_idx := 1 + s
		var b_idx := 1 + ((s + 1) % segments)
		indices.append(0)
		indices.append(a_idx)
		indices.append(b_idx)
	# Ring quads.
	for ri in ring_count - 1:
		var base_inner: int = 1 + ri * segments
		var base_outer: int = 1 + (ri + 1) * segments
		for s in segments:
			var s2: int = (s + 1) % segments
			var i0: int = base_inner + s
			var i1: int = base_inner + s2
			var i2: int = base_outer + s
			var i3: int = base_outer + s2
			indices.append(i0)
			indices.append(i2)
			indices.append(i1)
			indices.append(i1)
			indices.append(i2)
			indices.append(i3)
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = verts
	arrays[Mesh.ARRAY_NORMAL] = normals
	arrays[Mesh.ARRAY_INDEX] = indices
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
	return mesh

func _process(delta: float) -> void:
	wave_time += delta
	if _top_mat != null:
		_top_mat.set_shader_parameter("wave_time", wave_time)
		_bottom_mat.set_shader_parameter("wave_time", wave_time)
	if main_camera != null and is_instance_valid(main_camera):
		var p: Vector3 = main_camera.global_position
		global_position = Vector3(snappedf(p.x, SNAP), 0.0, snappedf(p.z, SNAP))
