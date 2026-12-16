extends Node3D
class_name World
## Runtime world: sky, lighting, ocean, reflections, environment blending and all
## placed Blender assets. Owns the WorldBuilder and exposes state hooks for race logic.

const SKY_CONFIG_PATH := "res://assets/sky/sky_config.json"
const SKY_HDR_PATH := "res://assets/sky/lir_sky.hdr"
const OVERLAY_SHADER := preload("res://src/world/underwater_overlay.gdshader")
const DEFAULT_SUN_DIR := Vector3(-0.58, 0.30, 0.42)

var course: CourseLayout
var wave_field: WaveField
var binder: MaterialBinder
var builder: WorldBuilder
var water: WaterSurface
var reflection: PlanarReflection
var env_node: WorldEnvironment
var environment: Environment
var sun: DirectionalLight3D
var camera_rig: CameraRig = null
var overlay_layer: CanvasLayer
var overlay_rect: ColorRect
var overlay_mat: ShaderMaterial
var underwater_factor: float = 0.0
var depth_factor: float = 0.0
var env_time: float = 0.0
var sun_dir: Vector3 = DEFAULT_SUN_DIR.normalized()
var sky_loaded_from_blender: bool = false
var _reflection_scale: float = 0.5
var _quality_key: String = "high"
var _quality_level: int = 2
var _above_ambient := Color(0.52, 0.68, 0.82)
var _above_ambient_energy: float = 0.48
var _above_sun_energy: float = 1.8
var _above_fog_color := Color(0.80, 0.85, 0.84)
var _above_fog_density: float = 0.00034
var _overlay_time: float = 0.0

func _ready() -> void:
	process_priority = 40
	wave_field = WaveField.new()
	course = CourseLayout.new()
	binder = MaterialBinder.get_shared()
	_read_sky_config()
	_build_environment()
	_build_water()
	builder = WorldBuilder.new(course, binder)
	builder.build(self)
	var settings_node = get_node_or_null("/root/Settings")
	if settings_node != null:
		if not settings_node.is_connected("quality_changed", Callable(self, "_apply_quality")):
			settings_node.connect("quality_changed", Callable(self, "_apply_quality"))
		_apply_quality(str(settings_node.call("quality_key")))
	else:
		_apply_quality("high")

# ---------------------------------------------------------------------------
# Environment and sky
# ---------------------------------------------------------------------------

func _read_sky_config() -> void:
	if not FileAccess.file_exists(SKY_CONFIG_PATH):
		return
	var text: String = FileAccess.get_file_as_string(SKY_CONFIG_PATH)
	var parsed = JSON.parse_string(text)
	if parsed is Dictionary:
		var dir_data = parsed.get("sun_dir_godot", null)
		if dir_data is Array and dir_data.size() >= 3:
			var v := Vector3(float(dir_data[0]), float(dir_data[1]), float(dir_data[2]))
			if v.length_squared() > 0.0001:
				sun_dir = v.normalized()

func _build_environment() -> void:
	environment = Environment.new()
	environment.background_mode = Environment.BG_SKY
	var sky := Sky.new()
	if ResourceLoader.exists(SKY_HDR_PATH):
		var tex_res: Resource = load(SKY_HDR_PATH)
		if tex_res is Texture2D:
			var pano := PanoramaSkyMaterial.new()
			pano.panorama = tex_res as Texture2D
			sky.sky_material = pano
			sky_loaded_from_blender = true
	if not sky_loaded_from_blender:
		var proc := ProceduralSkyMaterial.new()
		proc.sky_top_color = Color(0.20, 0.43, 0.60)
		proc.sky_horizon_color = Color(0.93, 0.82, 0.68)
		proc.sky_curve = 0.12
		proc.ground_bottom_color = Color(0.05, 0.16, 0.21)
		proc.ground_horizon_color = Color(0.58, 0.72, 0.76)
		proc.ground_curve = 0.08
		proc.sun_angle_max = 18.0
		proc.sun_curve = 0.1
		sky.sky_material = proc
	environment.sky = sky
	environment.background_energy_multiplier = 0.72
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = _above_ambient
	environment.ambient_light_energy = _above_ambient_energy
	environment.ambient_light_sky_contribution = 0.0
	environment.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	environment.tonemap_mode = Environment.TONE_MAPPER_ACES
	environment.tonemap_exposure = 0.88
	environment.tonemap_white = 1.0
	environment.adjustment_enabled = true
	environment.adjustment_brightness = 1.0
	environment.adjustment_contrast = 1.06
	environment.adjustment_saturation = 1.10
	environment.glow_enabled = true
	environment.glow_intensity = 0.55
	environment.glow_strength = 0.95
	environment.glow_bloom = 0.015
	environment.glow_blend_mode = Environment.GLOW_BLEND_MODE_ADDITIVE
	environment.glow_hdr_threshold = 2.1
	environment.glow_hdr_scale = 0.6
	environment.set("glow_levels/1", 0.0)
	environment.set("glow_levels/2", 0.25)
	environment.set("glow_levels/3", 0.62)
	environment.set("glow_levels/4", 0.42)
	environment.set("glow_levels/5", 0.22)
	environment.set("glow_levels/6", 0.09)
	environment.set("glow_levels/7", 0.0)
	environment.fog_enabled = true
	environment.fog_mode = Environment.FOG_MODE_EXPONENTIAL
	environment.fog_light_color = _above_fog_color
	environment.fog_light_energy = 0.65
	environment.fog_sun_scatter = 0.25
	environment.fog_density = _above_fog_density
	environment.fog_aerial_perspective = 0.35
	environment.fog_sky_affect = 0.10
	environment.fog_height = 25.0
	environment.fog_height_density = 0.0
	environment.ssao_enabled = true
	environment.ssao_radius = 1.4
	environment.ssao_intensity = 2.0
	environment.ssao_power = 1.4
	environment.ssil_enabled = false
	environment.sdfgi_enabled = false
	environment.volumetric_fog_enabled = true
	environment.volumetric_fog_density = 0.008
	environment.volumetric_fog_albedo = Color(0.80, 0.88, 0.92)
	environment.volumetric_fog_anisotropy = 0.35
	environment.volumetric_fog_length = 96.0
	environment.volumetric_fog_detail_spread = 1.5
	environment.volumetric_fog_gi_inject = 0.2
	environment.volumetric_fog_ambient_inject = 0.15
	environment.volumetric_fog_sky_affect = 0.0

	env_node = WorldEnvironment.new()
	env_node.name = "WorldEnvironment"
	env_node.environment = environment
	add_child(env_node)

	sun = DirectionalLight3D.new()
	sun.name = "Sun"
	sun.light_color = Color(1.0, 0.86, 0.70)
	sun.light_energy = _above_sun_energy
	sun.shadow_enabled = true
	sun.directional_shadow_mode = DirectionalLight3D.SHADOW_PARALLEL_4_SPLITS
	sun.directional_shadow_max_distance = 200.0
	sun.directional_shadow_fade_start = 0.85
	sun.directional_shadow_blend_splits = true
	sun.shadow_bias = 0.035
	sun.shadow_normal_bias = 1.5
	sun.light_angular_distance = 0.6
	add_child(sun)
	sun.look_at_from_position(sun_dir * 100.0, Vector3.ZERO, Vector3.UP)

	overlay_layer = CanvasLayer.new()
	overlay_layer.name = "UnderwaterOverlayLayer"
	overlay_layer.layer = 1
	add_child(overlay_layer)
	overlay_rect = ColorRect.new()
	overlay_rect.name = "UnderwaterOverlay"
	overlay_rect.anchor_right = 1.0
	overlay_rect.anchor_bottom = 1.0
	overlay_rect.offset_left = 0.0
	overlay_rect.offset_top = 0.0
	overlay_rect.offset_right = 0.0
	overlay_rect.offset_bottom = 0.0
	overlay_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	overlay_rect.color = Color.WHITE
	overlay_mat = ShaderMaterial.new()
	overlay_mat.shader = OVERLAY_SHADER
	overlay_mat.set_shader_parameter("strength", 0.0)
	overlay_mat.set_shader_parameter("depth_factor", 0.0)
	overlay_rect.material = overlay_mat
	overlay_rect.visible = false
	overlay_layer.add_child(overlay_rect)

func _build_water() -> void:
	reflection = PlanarReflection.new()
	reflection.name = "PlanarReflection"
	add_child(reflection)
	water = WaterSurface.new()
	water.name = "Water"
	add_child(water)
	water.bind_reflection(reflection)
	reflection.set_enabled(true, 0.5)

func bind_camera(rig: CameraRig) -> void:
	camera_rig = rig
	if rig != null:
		water.main_camera = rig.camera
		reflection.main_camera = rig.camera
	_update_environment(0.0, true)

func bind_boat(_boat: Boat) -> void:
	pass

# ---------------------------------------------------------------------------
# Quality and runtime state hooks
# ---------------------------------------------------------------------------

func _apply_quality(quality_key: String) -> void:
	_quality_key = quality_key
	_quality_level = Quality.level(quality_key)
	var q: Dictionary = Quality.preset(quality_key)
	var settings_node = get_node_or_null("/root/Settings")
	if settings_node != null:
		var live_q = settings_node.call("quality")
		if live_q is Dictionary:
			q = live_q
	if water != null:
		water.set_quality(_quality_level)
	_reflection_scale = float(q.reflection_scale)
	if reflection != null:
		reflection.set_enabled(_reflection_scale > 0.01, _reflection_scale)
	if environment != null:
		environment.ssao_enabled = bool(q.ssao)
		environment.volumetric_fog_enabled = bool(q.volumetric)
	if sun != null:
		sun.directional_shadow_mode = DirectionalLight3D.SHADOW_PARALLEL_4_SPLITS if int(q.shadow_splits) >= 4 else DirectionalLight3D.SHADOW_PARALLEL_2_SPLITS
		sun.directional_shadow_max_distance = [100.0, 150.0, 210.0][_quality_level]
		RenderingServer.directional_shadow_atlas_set_size(int(q.shadow_size), true)
	if builder != null:
		builder.set_depth_fx_level(_quality_level)
	_update_environment(0.0, true)

func set_gate_states(next_gate: int, highlight: bool, free_ride: bool, finished: bool) -> void:
	if builder != null:
		builder.set_gate_states(next_gate, highlight, free_ride, finished)

func set_ring_collected(index: int, collected: bool) -> void:
	if builder != null:
		builder.set_ring_collected(index, collected)

func get_camera() -> Camera3D:
	if camera_rig != null:
		return camera_rig.camera
	return get_viewport().get_camera_3d()

func get_underwater_factor() -> float:
	return underwater_factor

# ---------------------------------------------------------------------------
# Per-frame environment blending
# ---------------------------------------------------------------------------

func _process(delta: float) -> void:
	env_time += delta
	_overlay_time += delta
	_update_environment(delta, false)
	if camera_rig != null and camera_rig.cam_mode == CameraRig.CamMode.SHOT:
		# Capture shots may move the camera manually; keep water and audio state in sync.
		pass
	if reflection != null and water != null:
		reflection.enabled = _reflection_scale > 0.01
		reflection.reflection_scale = _reflection_scale
		var active: bool = reflection.is_active()
		water.set_reflection_active(active, clampf(_reflection_scale * 2.0, 0.6, 1.0) if active else 0.0)
	# Planar-reflection clipping: floor geometry hidden below the water plane is
	# only clipped while the main camera is above water (the only time the mirrored
	# camera renders). Underwater gameplay therefore sees the full seabed/flora.
	var cam_now: Camera3D = get_camera()
	if cam_now != null:
		RenderingServer.global_shader_parameter_set(&"aether_reflection_clip", 1.0 if cam_now.global_position.y > 0.25 else 0.0)
	if builder != null:
		for mat in builder.current_mats:
			mat.set_shader_parameter("wave_time", water.wave_time if water != null else env_time)

func _update_environment(delta: float, force: bool) -> void:
	if environment == null:
		return
	var cam: Camera3D = get_camera()
	if cam == null:
		return
	var cam_pos: Vector3 = cam.global_position
	var t: float = water.wave_time if water != null else env_time
	var wave_h: float = wave_field.height(cam_pos.x, cam_pos.z, t)
	var target: float = 1.0 if cam_pos.y < wave_h - 0.02 else 0.0
	if force:
		underwater_factor = target
	elif delta > 0.0:
		underwater_factor = move_toward(underwater_factor, target, delta * 4.8)
	var depth_below: float = maxf(0.0, wave_h - cam_pos.y)
	var df: float = clampf(depth_below / 100.0, 0.0, 1.0)
	if delta > 0.0:
		depth_factor = df if underwater_factor > 0.5 else move_toward(depth_factor, 0.0, delta * 1.5)
		if underwater_factor > 0.5:
			depth_factor = df
	var u: float = underwater_factor

	var under_fog_color: Color = Color(0.08, 0.38, 0.42).lerp(Color(0.02, 0.085, 0.17), smoothstep(0.04, 0.9, df))
	var under_fog_density: float = lerpf(0.006, 0.021, pow(df, 0.86))
	var under_ambient: Color = Color(0.14, 0.48, 0.52).lerp(Color(0.085, 0.30, 0.46), df)
	var sun_under: float = 0.16 + 0.85 * exp(-depth_below / 30.0)
	var sun_energy: float = lerpf(_above_sun_energy, sun_under, u)

	environment.fog_density = lerpf(_above_fog_density, under_fog_density, u)
	environment.fog_light_color = _above_fog_color.lerp(under_fog_color, u)
	environment.fog_light_energy = lerpf(0.65, 0.85, u)
	environment.fog_sun_scatter = lerpf(0.25, 0.035, u)
	environment.fog_aerial_perspective = lerpf(0.35, 0.0, u)
	environment.fog_sky_affect = lerpf(0.10, 1.0, u)
	environment.fog_height = lerpf(25.0, 0.0, u)
	environment.fog_height_density = 0.0
	environment.ambient_light_color = _above_ambient.lerp(under_ambient, u)
	environment.ambient_light_energy = lerpf(_above_ambient_energy, 0.66 - 0.14 * df, u)
	if environment.volumetric_fog_enabled:
		environment.volumetric_fog_density = lerpf(0.008, 0.0, u)
		environment.volumetric_fog_sky_affect = lerpf(0.0, 0.0, u)
	if sun != null:
		sun.light_energy = sun_energy
		sun.light_color = Color(1.0, 0.86, 0.70).lerp(Color(0.55, 0.82, 0.95), u * 0.55)
	if camera_rig != null and camera_rig.has_method("set_underwater_fill"):
		camera_rig.set_underwater_fill(u, df)
	if overlay_mat != null:
		overlay_mat.set_shader_parameter("strength", u)
		overlay_mat.set_shader_parameter("depth_factor", df if u > 0.01 else 0.0)
	if overlay_rect != null:
		overlay_rect.visible = u > 0.01
	var audio := get_node_or_null("/root/AudioDirector")
	if audio != null and audio.has_method("set_underwater"):
		audio.set_underwater(u)
	if reflection != null:
		reflection.set_enabled(_reflection_scale > 0.01, _reflection_scale)
