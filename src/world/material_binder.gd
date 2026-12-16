extends RefCounted
class_name MaterialBinder
## Maps canonical Blender material names to curated Godot materials and shaders.
## All materials are created once and shared between the world, boat and reflections.

const TEX_DIR := "res://assets/textures/"
const ROCK_SHADER := preload("res://src/world/rock.gdshader")
const SEABED_SHADER := preload("res://src/world/seabed.gdshader")
const GLASS_SHADER := preload("res://src/world/glass.gdshader")
const ENERGY_SHADER := preload("res://src/world/energy.gdshader")
const CORAL_SHADER := preload("res://src/world/coral_emit.gdshader")
const KELP_SHADER := preload("res://src/world/kelp.gdshader")

static var _shared: MaterialBinder = null

var materials: Dictionary = {}
var unmapped_names: Array[String] = []
var missing_textures: Array[String] = []
var _textures: Dictionary = {}

static func get_shared() -> MaterialBinder:
	if _shared == null:
		_shared = MaterialBinder.new()
	return _shared

func _init() -> void:
	_build_textures()
	_build_materials()

func reset_audit() -> void:
	unmapped_names.clear()

func _load_tex(file_name: String, fallback: Texture2D) -> Texture2D:
	if _textures.has(file_name):
		return _textures[file_name]
	var path := TEX_DIR + file_name
	if ResourceLoader.exists(path):
		var res: Resource = load(path)
		if res is Texture2D:
			_textures[file_name] = res
			return res as Texture2D
	missing_textures.append(file_name)
	_textures[file_name] = fallback
	return fallback

func _make_color_noise(size: int, seed_value: int, col_a: Color, col_b: Color, freq: float) -> ImageTexture:
	var noise := FastNoiseLite.new()
	noise.seed = seed_value
	noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	noise.frequency = freq
	noise.fractal_octaves = 4
	var img := Image.create(size, size, false, Image.FORMAT_RGB8)
	for y in size:
		for x in size:
			var n: float = noise.get_noise_2d(float(x), float(y)) * 0.5 + 0.5
			n = clampf(n * 1.25 - 0.1, 0.0, 1.0)
			img.set_pixel(x, y, col_a.lerp(col_b, n))
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)

func _make_gray_noise(size: int, seed_value: int, freq: float, lo: float, hi: float) -> ImageTexture:
	var noise := FastNoiseLite.new()
	noise.seed = seed_value
	noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	noise.frequency = freq
	noise.fractal_octaves = 3
	var img := Image.create(size, size, false, Image.FORMAT_RGB8)
	for y in size:
		for x in size:
			var n: float = noise.get_noise_2d(float(x), float(y)) * 0.5 + 0.5
			var v: float = lerpf(lo, hi, clampf(n, 0.0, 1.0))
			img.set_pixel(x, y, Color(v, v, v))
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)

func _build_textures() -> void:
	var fallback_normal: ImageTexture = WaveField.make_normal_texture(256, 777)
	var fallback_gray: ImageTexture = _make_gray_noise(128, 31, 0.06, 0.35, 0.75)
	var fallback_white: ImageTexture = _make_gray_noise(64, 5, 0.02, 0.55, 0.75)
	# Rock
	_load_tex("rock_basecolor.png", _make_color_noise(128, 101, Color(0.45, 0.27, 0.24), Color(0.86, 0.62, 0.52), 0.06))
	_load_tex("rock_normal.png", fallback_normal)
	_load_tex("rock_roughness.png", fallback_gray)
	# Sand
	_load_tex("sand_basecolor.png", _make_color_noise(128, 202, Color(0.62, 0.56, 0.46), Color(0.86, 0.80, 0.68), 0.08))
	_load_tex("sand_normal.png", fallback_normal)
	# Noise and caustics
	_load_tex("foam_noise.png", fallback_gray)
	_load_tex("caustics.png", fallback_white)
	_load_tex("panel_normal.png", fallback_normal)

func _std(mat_name: String, color: Color, metallic: float, roughness: float) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.resource_name = mat_name
	m.albedo_color = color
	m.metallic = metallic
	m.roughness = roughness
	materials[mat_name] = m
	return m

func _emissive(mat_name: String, color: Color, energy: float, base_darken: float = 0.35) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	m.resource_name = mat_name
	m.albedo_color = Color(color.r * base_darken, color.g * base_darken, color.b * base_darken)
	m.metallic = 0.0
	m.roughness = 0.25
	m.emission_enabled = true
	m.emission = color
	m.emission_energy_multiplier = energy
	m.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	materials[mat_name] = m
	return m

func _shader_mat(mat_name: String, shader: Shader, params: Dictionary) -> ShaderMaterial:
	var m := ShaderMaterial.new()
	m.resource_name = mat_name
	m.shader = shader
	for key in params.keys():
		m.set_shader_parameter(key, params[key])
	materials[mat_name] = m
	return m

func _build_materials() -> void:
	var rock_base: Texture2D = _textures["rock_basecolor.png"]
	var rock_normal: Texture2D = _textures["rock_normal.png"]
	var rock_rough: Texture2D = _textures["rock_roughness.png"]
	var sand_base: Texture2D = _textures["sand_basecolor.png"]
	var sand_normal: Texture2D = _textures["sand_normal.png"]
	var foam_noise: Texture2D = _textures["foam_noise.png"]
	var caustics: Texture2D = _textures["caustics.png"]
	var panel_normal: Texture2D = _textures["panel_normal.png"]

	# --- Boat -------------------------------------------------------------
	var hull := _std("Boat_Hull", Color(0.82, 0.84, 0.84), 0.82, 0.23)
	if ResourceLoader.exists(TEX_DIR + "boat_panel_normal.png"):
		hull.normal_enabled = true
		hull.normal_texture = load(TEX_DIR + "boat_panel_normal.png")
		hull.normal_scale = 0.45
	if ResourceLoader.exists(TEX_DIR + "boat_roughness.png"):
		hull.roughness_texture = load(TEX_DIR + "boat_roughness.png")
		hull.roughness_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_GREEN
	_std("Boat_Dark", Color(0.045, 0.06, 0.078), 0.55, 0.30)
	_shader_mat("Boat_Glass", GLASS_SHADER, {
		"tint": Color(0.018, 0.065, 0.085),
		"sheen": Color(0.34, 0.72, 0.82),
		"base_alpha": 0.78,
		"fresnel_power": 3.0,
		"fresnel_alpha": 0.22,
		"roughness": 0.045,
		"metallic": 0.42,
		"sheen_strength": 0.55,
		"inner_glow": 0.08,
	})
	_emissive("Boat_Emit", Color(0.12, 0.86, 1.0), 4.2, 0.3)
	_std("Boat_Interior", Color(0.035, 0.05, 0.06), 0.15, 0.78)
	_std("Boat_Foil", Color(0.28, 0.33, 0.37), 0.92, 0.24)
	_std("Boat_Thruster", Color(0.13, 0.16, 0.19), 0.95, 0.30)

	# --- Terrain ----------------------------------------------------------
	_shader_mat("Rock_Strata", ROCK_SHADER, {
		"base_tex": rock_base, "normal_tex": rock_normal, "rough_tex": rock_rough,
		"glow_tex": foam_noise, "glow_strength": 0.0,
		"tint_a": Color(0.86, 0.74, 0.74), "tint_b": Color(1.0, 0.90, 0.86),
		"deep_tint": Color(0.035, 0.10, 0.13), "glow_color": Color(0.16, 0.86, 1.0),
		"triplanar_scale": 0.105, "normal_strength": 0.42, "wet_height": 1.8, "color_boost": 0.96,
	})
	_shader_mat("Rock_Glow", ROCK_SHADER, {
		"base_tex": rock_base, "normal_tex": rock_normal, "rough_tex": rock_rough,
		"glow_tex": foam_noise, "glow_strength": 0.85,
		"tint_a": Color(0.82, 0.68, 0.68), "tint_b": Color(0.98, 0.86, 0.82),
		"deep_tint": Color(0.035, 0.10, 0.13), "glow_color": Color(0.14, 0.88, 1.0),
		"triplanar_scale": 0.105, "normal_strength": 0.42, "wet_height": 1.8, "color_boost": 0.94,
	})
	_shader_mat("Seabed_Sand", SEABED_SHADER, {
		"sand_base": sand_base, "sand_normal": sand_normal, "rock_base": rock_base,
		"caustic_tex": caustics, "sand_scale": Vector2(0.085, 0.085),
		"caustic_scale": Vector2(0.030, 0.030), "deep_tint": Color(0.035, 0.10, 0.13),
		"rock_tint": Color(0.50, 0.44, 0.44),
	})
	_std("Coral_Body", Color(0.34, 0.20, 0.34), 0.0, 0.68)
	_shader_mat("Coral_Emit", CORAL_SHADER, {"energy": 1.45, "pulse_speed": 1.7})
	_shader_mat("Kelp", KELP_SHADER, {
		"tint_a": Color(0.07, 0.22, 0.17), "tint_b": Color(0.15, 0.36, 0.25),
		"tip_glow": Color(0.10, 0.58, 0.46), "sway_strength": 0.022, "sway_speed": 1.05,
	})

	# --- Built structures ------------------------------------------------
	var ceramic := _std("City_Ceramic", Color(0.86, 0.88, 0.86), 0.28, 0.30)
	ceramic.normal_enabled = true
	ceramic.normal_texture = panel_normal
	ceramic.normal_scale = 0.42
	ceramic.uv1_triplanar = true
	ceramic.uv1_world_triplanar = true
	ceramic.uv1_scale = Vector3(0.12, 0.12, 0.12)
	_shader_mat("City_Glass", GLASS_SHADER, {
		"tint": Color(0.04, 0.30, 0.34),
		"sheen": Color(0.42, 0.88, 0.92),
		"base_alpha": 0.74,
		"fresnel_power": 2.4,
		"fresnel_alpha": 0.24,
		"roughness": 0.08,
		"metallic": 0.3,
		"sheen_strength": 0.6,
		"inner_glow": 0.16,
	})
	_emissive("City_Emit", Color(0.28, 0.90, 1.0), 3.2, 0.3)
	_std("Gate_Metal", Color(0.76, 0.81, 0.83), 0.72, 0.26)
	_shader_mat("Gate_Energy", ENERGY_SHADER, {
		"color": Color(0.10, 0.86, 1.0), "energy": 2.2, "band_scale": 0.42,
		"band_speed": 1.1, "scan_speed": 2.0, "base_level": 0.45,
	})
	# Fallback so that an unknown material never renders magenta.
	_std("Fallback", Color(0.45, 0.5, 0.52), 0.1, 0.7)

func _canonical(raw: String) -> String:
	if raw == "":
		return ""
	var trimmed := raw.strip_edges()
	if materials.has(trimmed):
		return trimmed
	var dot := trimmed.find(".")
	if dot > 0:
		var left := trimmed.substr(0, dot)
		if materials.has(left):
			return left
	for key in materials.keys():
		if key == "Fallback":
			continue
		if trimmed.begins_with(str(key)) or trimmed.find(str(key)) >= 0:
			return str(key)
	return ""

func resolve(raw: String) -> Material:
	var canonical := _canonical(raw)
	if canonical == "":
		return null
	return materials[canonical]

func apply_tree(root_node: Node) -> int:
	var applied := 0
	applied += _apply_recursive(root_node)
	return applied

func _apply_recursive(node: Node) -> int:
	var applied := 0
	if node is MeshInstance3D:
		var mi := node as MeshInstance3D
		if mi.mesh != null:
			for i in mi.mesh.get_surface_count():
				var src: Material = mi.mesh.surface_get_material(i)
				var raw: String = str(src.resource_name) if src != null else ""
				var mat: Material = resolve(raw)
				if mat != null:
					mi.set_surface_override_material(i, mat)
					applied += 1
				else:
					if raw != "" and not unmapped_names.has(raw):
						unmapped_names.append(raw)
						push_warning("MaterialBinder: unmapped material '%s' on %s" % [raw, str(mi.get_path())])
					if raw == "":
						# Leave empty materials alone (water/UI helpers set their own).
						pass
	for child in node.get_children():
		applied += _apply_recursive(child)
	return applied

func material_names() -> Array:
	return materials.keys()
