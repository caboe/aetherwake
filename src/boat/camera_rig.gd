extends Node3D
class_name CameraRig
## Camera director: chase camera with medium-aware framing, title attract shot,
## race intro sweep, results orbit, and explicit capture shots.

signal intro_finished

enum CamMode { FOLLOW, ATTRACT, INTRO, RESULTS, SHOT }

var boat: Boat = null
var wave_field: WaveField = WaveField.new()
var camera: Camera3D
var cam_mode: int = CamMode.FOLLOW
var _time: float = 0.0
var _cam_pos: Vector3 = Vector3.ZERO
var _look_pos: Vector3 = Vector3.ZERO
var _fov: float = 64.0
var _has_snap: bool = false
var _trauma: float = 0.0
var _boost_smooth: float = 0.0
var _underwater_smooth: float = 0.0
var _intro_t: float = 0.0
var _intro_duration: float = 2.6
var _intro_start_pos: Vector3 = Vector3.ZERO
var _intro_start_look: Vector3 = Vector3.ZERO
var _attract_anchor: Vector3 = Vector3.ZERO
var _attract_angle: float = 0.0
var _results_angle: float = 0.0
var _shot_fov: float = 64.0
var _fill_light: OmniLight3D

func _ready() -> void:
	process_priority = 30
	camera = Camera3D.new()
	camera.name = "MainCamera"
	camera.current = true
	camera.cull_mask = Layers.MAIN_ONLY
	camera.fov = 64.0
	camera.near = 0.12
	camera.far = 1600.0
	# The rig positions the camera every rendered frame from the boat's
	# interpolated transform. Letting Camera3D also interpolate its own local
	# transform would double-smooth (and lag) the view.
	camera.physics_interpolation_mode = Node.PHYSICS_INTERPOLATION_MODE_OFF
	add_child(camera)
	_fill_light = OmniLight3D.new()
	_fill_light.name = "UnderwaterFill"
	_fill_light.light_color = Color(0.56, 0.86, 0.96)
	_fill_light.light_energy = 0.0
	_fill_light.omni_range = 68.0
	_fill_light.omni_attenuation = 0.72
	_fill_light.shadow_enabled = false
	camera.add_child(_fill_light)

func set_underwater_fill(factor: float, depth_factor: float) -> void:
	if _fill_light == null:
		return
	_fill_light.light_energy = clampf(factor, 0.0, 1.0) * (1.25 + 5.2 * depth_factor)

func set_boat(value: Boat) -> void:
	boat = value
	if boat != null:
		wave_field = boat.wave_field

func _settings_shake_enabled() -> bool:
	var settings_node = get_node_or_null("/root/Settings")
	if settings_node != null:
		return bool(settings_node.call("get_value", "controls", "shake"))
	return true

func enter_follow(snap: bool = false) -> void:
	cam_mode = CamMode.FOLLOW
	if snap:
		snap_follow()

func enter_attract() -> void:
	cam_mode = CamMode.ATTRACT
	_attract_angle = 0.0
	if boat != null:
		_attract_anchor = boat.global_position
	_has_snap = false
	_cam_pos = Vector3.ZERO
	_look_pos = Vector3.ZERO
	_fov = 58.0

func begin_intro(duration: float = 2.6) -> void:
	cam_mode = CamMode.INTRO
	_intro_t = 0.0
	_intro_duration = maxf(duration, 0.4)
	if boat != null:
		# Start with a wide hero framing of boat and bay, then sweep into the follow camera.
		var base: Vector3 = boat.global_position
		_intro_start_pos = base + Vector3(-26.0, 9.5, 28.0)
		_intro_start_look = base + Vector3(12.0, 9.0, -95.0)
	_snap_follow_values()
	# Set the initial camera immediately so there is no one-frame jump.
	_look_pos = _intro_start_look
	_apply_camera_transform(_intro_start_pos, _intro_start_look, 56.0)

func skip_intro() -> void:
	if cam_mode != CamMode.INTRO:
		return
	_finish_intro()

func _finish_intro() -> void:
	cam_mode = CamMode.FOLLOW
	snap_follow()
	intro_finished.emit()

func enter_results() -> void:
	cam_mode = CamMode.RESULTS
	if boat != null:
		var offset: Vector3 = camera.global_position - boat.global_position
		_results_angle = atan2(offset.x, offset.z)
	else:
		_results_angle = 0.6
	_has_snap = false

func set_shot(pos: Vector3, look_at: Vector3, fov_value: float = 64.0) -> void:
	cam_mode = CamMode.SHOT
	_shot_fov = fov_value
	_apply_camera_transform(pos, look_at, fov_value)

func add_shake(amount: float) -> void:
	_trauma = clampf(maxf(_trauma, amount), 0.0, 1.0)

func snap_follow() -> void:
	cam_mode = CamMode.FOLLOW
	_snap_follow_values()

func _snap_follow_values() -> void:
	if boat == null:
		return
	var target: Vector3 = _follow_look_target()
	var desired: Vector3 = _follow_desired_position(target)
	_cam_pos = desired
	_look_pos = target
	_fov = _follow_fov()
	_has_snap = true

func _follow_fov() -> float:
	if boat == null:
		return 64.0
	var speed_ratio: float = clampf(boat.speed_ms / 34.0, 0.0, 1.5)
	var boost_amount: float = 1.0 if boat.boost_active else 0.0
	return 62.0 + speed_ratio * 2.5 + _boost_smooth * 9.0 + boost_amount * 0.6

func _follow_desired_position(look_target: Vector3) -> Vector3:
	if boat == null:
		return Vector3.ZERO
	# Use the transform at which the boat is actually rendered this frame, not
	# its last fixed physics tick. On displays above 60 Hz the raw tick values
	# would make the view stutter (and the boat appear to jerk forward/back).
	var xf: Transform3D = boat.get_global_transform_interpolated()
	var fwd: Vector3 = _flat_forward(xf.basis)
	var right: Vector3 = _flat_right(xf.basis)
	var speed_ratio: float = clampf(boat.speed_ms / 34.0, 0.0, 1.6)
	var dist: float = 9.8 + speed_ratio * 0.8 + _boost_smooth * 1.2
	var height: float = 3.45 + speed_ratio * 0.2
	var side: float = 0.0
	if boat.mode == Boat.Mode.SUBMERGED:
		dist = 10.2
		height = 3.0
	elif boat.mode == Boat.Mode.AIR:
		dist = 12.6 + speed_ratio * 1.2
		height = 4.8
	# A slight lateral shift opposite to steering makes the turn readable.
	if boat.mode != Boat.Mode.AIR:
		side = -boat.input_state.steer * 0.9
	var base: Vector3 = xf.origin
	var p: Vector3 = base - fwd * dist + Vector3.UP * height + right * side
	# Do not let the camera dive under the surface rendering while following a boat on the surface.
	var wave_h: float = wave_field.height(p.x, p.z, boat.water_time)
	if boat.mode == Boat.Mode.SURFACE:
		p.y = maxf(p.y, wave_h + 0.65)
	elif boat.mode == Boat.Mode.SUBMERGED:
		# Keep the camera below the waterline while the boat is submerged.
		p.y = minf(p.y, wave_h - 0.35)
	return p

func _flat_forward(basis_in: Basis) -> Vector3:
	var f: Vector3 = -basis_in.z
	f.y = 0.0
	if f.length_squared() < 0.0001:
		return boat.forward_dir()
	return f.normalized()

func _flat_right(basis_in: Basis) -> Vector3:
	var r: Vector3 = basis_in.x
	r.y = 0.0
	if r.length_squared() < 0.0001:
		return boat.right_dir()
	return r.normalized()

func _follow_look_target() -> Vector3:
	if boat == null:
		return Vector3.ZERO
	var xf: Transform3D = boat.get_global_transform_interpolated()
	var fwd: Vector3 = _flat_forward(xf.basis)
	var base: Vector3 = xf.origin
	match boat.mode:
		Boat.Mode.AIR:
			return base + fwd * 2.5 + Vector3.UP * 1.8
		Boat.Mode.SUBMERGED:
			return base + fwd * 5.8 + Vector3.UP * 1.1
		_:
			return base + fwd * 5.0 + Vector3.UP * 1.25

func _camera_collision(from: Vector3, to: Vector3) -> Vector3:
	if not is_inside_tree() or boat == null:
		return to
	var world: World3D = get_world_3d()
	if world == null:
		return to
	var query := PhysicsRayQueryParameters3D.create(from, to, 1)
	query.exclude = [boat.get_rid()]
	var result: Dictionary = world.direct_space_state.intersect_ray(query)
	if result.is_empty():
		return to
	var hit: Vector3 = result["position"]
	var normal: Vector3 = result["normal"]
	return hit + normal * 0.35

func _process(delta: float) -> void:
	_time += delta
	if camera == null:
		return
	if cam_mode == CamMode.SHOT:
		return
	if boat == null:
		return
	_boost_smooth = move_toward(_boost_smooth, 1.0 if boat.boost_active else 0.0, delta * 3.0)
	_trauma = maxf(0.0, _trauma - delta * 1.8)
	var shake_on: bool = _settings_shake_enabled()
	match cam_mode:
		CamMode.FOLLOW:
			_update_follow(delta, shake_on)
		CamMode.ATTRACT:
			_update_attract(delta)
		CamMode.INTRO:
			_update_intro(delta, shake_on)
		CamMode.RESULTS:
			_update_results(delta)

func _update_follow(delta: float, shake_on: bool) -> void:
	var look_target: Vector3 = _follow_look_target()
	var desired: Vector3 = _follow_desired_position(look_target)
	if not _has_snap:
		_cam_pos = desired
		_look_pos = look_target
		_has_snap = true
	var anchor: Vector3 = boat.get_global_transform_interpolated().origin + Vector3.UP * 1.6
	# Collision-safe desired position: pull the camera in when scenery is in the way.
	var safe_desired: Vector3 = _camera_collision(anchor, desired)
	var pos_alpha: float = 1.0 - exp(-7.5 * delta)
	var look_alpha: float = 1.0 - exp(-10.0 * delta)
	# Vertical motion is smoothed a little more softly to damp wave bobbing.
	_cam_pos.x = lerpf(_cam_pos.x, safe_desired.x, pos_alpha)
	_cam_pos.z = lerpf(_cam_pos.z, safe_desired.z, pos_alpha)
	_cam_pos.y = lerpf(_cam_pos.y, safe_desired.y, 1.0 - exp(-5.5 * delta))
	_look_pos = _look_pos.lerp(look_target, look_alpha)
	_fov = lerpf(_fov, _follow_fov(), 1.0 - exp(-4.5 * delta))
	var final_pos: Vector3 = _cam_pos
	var final_look: Vector3 = _look_pos
	if shake_on:
		var speed_ratio: float = clampf(boat.speed_ms / 34.0, 0.0, 1.6)
		var amp: float = 0.012 * speed_ratio + 0.035 * _boost_smooth + 0.45 * _trauma * _trauma
		if boat.mode == Boat.Mode.SUBMERGED:
			amp *= 0.55
		final_pos += Vector3(sin(_time * 37.0), sin(_time * 43.0 + 1.7), sin(_time * 31.0 + 0.4)) * amp
		final_look += Vector3(sin(_time * 29.0 + 2.0), sin(_time * 41.0), 0.0) * amp * 0.5
	_apply_camera_transform(final_pos, final_look, _fov + (sin(_time * 39.0) * 0.25 * _trauma if shake_on else 0.0))

func _update_attract(delta: float) -> void:
	_attract_angle += delta
	var base: Vector3 = _attract_anchor if _attract_anchor != Vector3.ZERO else boat.global_position
	# Composed hero shot: boat side-on in the foreground, citadel to the right,
	# both moons in the upper-left, warm sun from behind-right.
	var drift: Vector3 = Vector3(sin(_attract_angle * 0.07) * 1.1, sin(_attract_angle * 0.11) * 0.18, cos(_attract_angle * 0.06) * 0.6)
	var pos: Vector3 = base + Vector3(3.2, 3.9, 14.8) + drift
	var look: Vector3 = base + Vector3(-43.0, 10.5, -74.5) + Vector3(sin(_attract_angle * 0.05) * 1.2, 0.0, 0.0)
	var first: bool = _cam_pos == Vector3.ZERO
	if first:
		_cam_pos = pos
		_look_pos = look
		_fov = 58.0
	var rate: float = 0.0 if first else 1.0 - exp(-1.4 * delta)
	_cam_pos = _cam_pos.lerp(pos, rate)
	_look_pos = _look_pos.lerp(look, rate)
	_fov = lerpf(_fov, 58.0, 0.0 if first else 1.0 - exp(-1.4 * delta))
	_has_snap = false
	_apply_camera_transform(_cam_pos, _look_pos, _fov)

func _update_intro(delta: float, _shake_on: bool) -> void:
	_intro_t += delta
	var k: float = clampf(_intro_t / _intro_duration, 0.0, 1.0)
	var eased: float = k * k * (3.0 - 2.0 * k)
	var look_target: Vector3 = _follow_look_target()
	var desired: Vector3 = _follow_desired_position(look_target)
	var pos: Vector3 = _intro_start_pos.lerp(desired, eased)
	var look: Vector3 = _intro_start_look.lerp(look_target, eased)
	var fov_value: float = lerpf(56.0, _follow_fov(), eased)
	_apply_camera_transform(pos, look, fov_value)
	if k >= 1.0:
		_finish_intro()

func _update_results(delta: float) -> void:
	_results_angle += delta * 0.16
	var base: Vector3 = boat.get_global_transform_interpolated().origin
	var radius: float = 13.5
	var pos: Vector3 = base + Vector3(sin(_results_angle) * radius, 4.4, cos(_results_angle) * radius)
	var wave_h: float = wave_field.height(pos.x, pos.z, boat.water_time)
	pos.y = maxf(pos.y, wave_h + 0.8)
	var look: Vector3 = base + Vector3.UP * 1.4
	_cam_pos = pos
	_look_pos = look
	_apply_camera_transform(pos, look, 56.0)

func _apply_camera_transform(pos: Vector3, look_at_pos: Vector3, fov_value: float) -> void:
	if camera == null:
		return
	if pos.distance_squared_to(look_at_pos) < 0.0001:
		return
	var up: Vector3 = Vector3.UP
	camera.look_at_from_position(pos, look_at_pos, up)
	camera.fov = clampf(fov_value, 25.0, 95.0)
