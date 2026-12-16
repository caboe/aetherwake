extends Node
class_name PlanarReflection
## Renders a mirrored view of the scene for the planar water reflection.
## The reflection camera only sees render layer 2 (static world + proxy boat).

const MIRROR := Basis(Vector3(1, 0, 0), Vector3(0, -1, 0), Vector3(0, 0, 1))

var main_camera: Camera3D = null
var viewport: SubViewport
var mirror_camera: Camera3D
var enabled: bool = true
var camera_above_water: bool = true
var reflection_scale: float = 0.5
var _size: Vector2i = Vector2i(960, 540)

func _ready() -> void:
	process_priority = 100
	viewport = SubViewport.new()
	viewport.name = "ReflectionViewport"
	viewport.transparent_bg = false
	viewport.handle_input_locally = false
	viewport.gui_disable_input = true
	viewport.msaa_3d = Viewport.MSAA_DISABLED
	viewport.screen_space_aa = Viewport.SCREEN_SPACE_AA_DISABLED
	viewport.use_taa = false
	viewport.scaling_3d_scale = 1.0
	viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	viewport.size = _size
	add_child(viewport)
	mirror_camera = Camera3D.new()
	mirror_camera.name = "MirrorCamera"
	mirror_camera.cull_mask = Layers.REFLECT
	mirror_camera.current = true
	mirror_camera.near = 0.15
	mirror_camera.far = 1600.0
	mirror_camera.fov = 65.0
	mirror_camera.environment = null
	# Its global transform is mirrored from the main camera every rendered frame.
	mirror_camera.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	viewport.add_child(mirror_camera)

func get_texture() -> Texture2D:
	return viewport.get_texture() if viewport != null else null

func set_enabled(value: bool, scale_value: float) -> void:
	enabled = value
	reflection_scale = clampf(scale_value, 0.0, 1.0)
	if viewport != null:
		viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS if enabled else SubViewport.UPDATE_DISABLED

func is_active() -> bool:
	return enabled and camera_above_water and mirror_camera != null

func _process(_delta: float) -> void:
	if viewport == null or mirror_camera == null:
		return
	if main_camera == null or not is_instance_valid(main_camera):
		viewport.render_target_update_mode = SubViewport.UPDATE_DISABLED
		return
	camera_above_water = main_camera.global_position.y > 0.25
	var should_render: bool = enabled and camera_above_water and reflection_scale > 0.01
	viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS if should_render else SubViewport.UPDATE_DISABLED
	if not should_render:
		return
	var root_size: Vector2 = get_viewport().get_visible_rect().size
	var target_size := Vector2i(maxi(int(root_size.x * reflection_scale), 64), maxi(int(root_size.y * reflection_scale), 64))
	if viewport.size != target_size:
		viewport.size = target_size
	var cam_xf: Transform3D = main_camera.global_transform
	var mirrored_basis: Basis = MIRROR * cam_xf.basis * MIRROR
	var mirrored_origin: Vector3 = MIRROR * cam_xf.origin
	mirror_camera.global_transform = Transform3D(mirrored_basis, mirrored_origin)
	mirror_camera.fov = main_camera.fov
	mirror_camera.near = main_camera.near
	mirror_camera.far = main_camera.far
	mirror_camera.projection = main_camera.projection
	mirror_camera.keep_aspect = main_camera.keep_aspect
	mirror_camera.cull_mask = Layers.REFLECT
