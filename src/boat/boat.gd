extends RigidBody3D
class_name Boat
## NACRE-7: custom arcade hydrojet physics in three media (surface, submerged, air).
## Orientation and velocity are driven by the integrator in _integrate_forces; the
## RigidBody supplies collision detection and sliding against the static world.

signal mode_changed(new_mode: int, old_mode: int)
signal breached(position: Vector3, vertical_speed: float)
signal landed(position: Vector3, clean: bool, quality: float, went_under: bool, big: bool)
signal collided(position: Vector3, strength: float)
signal flow_changed(flow_value: float)
signal boost_started()
signal boost_ended()
signal depth_warning(depth_m: float)
signal depth_limit_reached(depth_m: float)
signal respawned(new_mode: int)

enum Mode { SURFACE, SUBMERGED, AIR }
const MODE_LABELS := ["OBERFLÄCHE", "UNTERWASSER", "LUFT"]
const COLLISION_LAYER_BOAT := 4
const COLLISION_MASK_WORLD := 1

@export var tuning: BoatTuning
@export var auto_visual := true
var controller: BoatInput = null
var wave_field: WaveField = WaveField.new()
var water_time: float = 0.0
var mode: int = Mode.SURFACE
var mode_time: float = 0.0
var yaw: float = 0.0
var pitch: float = 0.0
var roll: float = 0.0
var flow: float = 20.0
var boost_active: bool = false
var drifting: bool = false
var drift_intensity: float = 0.0
var forward_speed: float = 0.0
var lateral_speed: float = 0.0
var vertical_speed: float = 0.0
var speed_ms: float = 0.0
var depth_m: float = 0.0
var altitude_m: float = 0.0
var max_depth_reached: float = 0.0
var current_push: float = 0.0
var is_frozen: bool = true
var input_state: BoatInputState = BoatInputState.new()
var last_landing_clean: bool = false
var last_landing_big: bool = false
var last_landing_quality: float = 0.0

var _dive_time: float = 0.0
var _hop_cooldown: float = 0.0
var _ground_grace: float = 0.0
var _collision_cooldown: float = 0.0
var _collision_pending: bool = false
var _collision_strength: float = 0.0
var _collision_position: Vector3 = Vector3.ZERO
var _pre_impact_speed: float = 0.0
var _pending_reset: Dictionary = {}
var _depth_warned: bool = false
var _limit_hit: bool = false
var _idle_input := BoatInputState.new()
var _air_peak_altitude: float = 0.0
var _air_time: float = 0.0
var _visual: Node = null

func _ready() -> void:
	if tuning == null:
		tuning = BoatTuning.new()
	if flow <= 0.0:
		flow = tuning.flow_start
	mass = tuning.mass
	custom_integrator = true
	continuous_cd = true
	contact_monitor = true
	max_contacts_reported = 4
	gravity_scale = 0.0
	axis_lock_angular_x = true
	axis_lock_angular_y = true
	axis_lock_angular_z = true
	center_of_mass_mode = RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM
	center_of_mass = Vector3(0.0, -0.15, -0.1)
	collision_layer = COLLISION_LAYER_BOAT
	collision_mask = COLLISION_MASK_WORLD
	var shape := CollisionShape3D.new()
	shape.name = "HullShape"
	var box := BoxShape3D.new()
	box.size = Vector3(2.15, 1.2, 6.8)
	shape.shape = box
	shape.position = Vector3(0.0, -0.02, 0.0)
	add_child(shape)
	body_entered.connect(_on_body_entered)
	if auto_visual and ResourceLoader.exists("res://src/boat/boat_visual.gd"):
		var visual_script: Script = load("res://src/boat/boat_visual.gd")
		if visual_script != null:
			_visual = visual_script.new()
			_visual.name = "Visual"
			add_child(_visual)

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

func is_airborne() -> bool:
	return mode == Mode.AIR

func is_submerged() -> bool:
	return mode == Mode.SUBMERGED

func add_flow(amount: float) -> void:
	var next_value: float = clampf(flow + amount, 0.0, tuning.flow_max)
	if not is_equal_approx(next_value, flow):
		flow = next_value
		flow_changed.emit(flow)

func request_placement(transform_in: Transform3D, new_mode: int = Mode.SURFACE, flow_value: float = -1.0, snap_to_wave: bool = true) -> void:
	_pending_reset = {
		"transform": transform_in,
		"mode": new_mode,
		"flow": flow_value,
		"snap_wave": snap_to_wave,
	}

func snap_surface_y(transform_in: Transform3D) -> Transform3D:
	var out := transform_in
	out.origin.y = wave_field.height(out.origin.x, out.origin.z, water_time)
	return out

func forward_dir() -> Vector3:
	return Vector3(-sin(yaw), 0.0, -cos(yaw))

func right_dir() -> Vector3:
	return Vector3(cos(yaw), 0.0, -sin(yaw))

func yaw_from_transform(transform_in: Transform3D) -> float:
	var fwd: Vector3 = -transform_in.basis.z
	return atan2(-fwd.x, -fwd.z)

func get_speed_kmh() -> float:
	return speed_ms * 3.6

# Interpolated render-time transform helpers. The physics state only advances at
# 60 Hz; on 100/120/144 Hz displays camera, FX and minimap must consume the
# interpolated transform (the same one Godot renders the boat with) or they step
# at the physics rate and the boat visibly jerks back and forth in the view.
func render_transform() -> Transform3D:
	return get_global_transform_interpolated()

func render_position() -> Vector3:
	return get_global_transform_interpolated().origin

func render_forward() -> Vector3:
	var f: Vector3 = -get_global_transform_interpolated().basis.z
	f.y = 0.0
	if f.length_squared() < 0.0001:
		return forward_dir()
	return f.normalized()

func render_right() -> Vector3:
	var r: Vector3 = get_global_transform_interpolated().basis.x
	r.y = 0.0
	if r.length_squared() < 0.0001:
		return right_dir()
	return r.normalized()

# ---------------------------------------------------------------------------
# Integrator
# ---------------------------------------------------------------------------

func _integrate_forces(state: PhysicsDirectBodyState3D) -> void:
	var dt: float = state.step
	if dt <= 0.0:
		return
	water_time += dt
	if not _pending_reset.is_empty():
		var data: Dictionary = _pending_reset
		_pending_reset = {}
		_apply_placement(state, data)
		return
	mode_time += dt
	_hop_cooldown = maxf(0.0, _hop_cooldown - dt)
	_ground_grace = maxf(0.0, _ground_grace - dt)
	_collision_cooldown = maxf(0.0, _collision_cooldown - dt)
	var pos: Vector3 = state.transform.origin
	var wave_h: float = wave_field.height(pos.x, pos.z, water_time)
	var active: BoatInputState = _idle_input
	if not is_frozen and controller != null:
		var sampled: BoatInputState = controller.sample(self, dt)
		if sampled != null:
			active = sampled
	input_state = active
	_pre_impact_speed = state.linear_velocity.length()
	if _collision_pending:
		_collision_pending = false
		_apply_collision_penalty(state)
	_update_boost(active, dt)
	match mode:
		Mode.SURFACE:
			_step_surface(state, dt, active, wave_h)
		Mode.SUBMERGED:
			_step_submerged(state, dt, active, wave_h)
		Mode.AIR:
			_step_air(state, dt, active, wave_h)
	_update_telemetry(state, wave_h)

func _update_boost(active: BoatInputState, dt: float) -> void:
	var wants_boost: bool = active.boost and active.throttle > 0.05 and mode != Mode.AIR and not is_frozen
	if boost_active:
		flow = maxf(0.0, flow - tuning.flow_boost_cost * dt)
		if not wants_boost or flow <= 0.0:
			boost_active = false
			boost_ended.emit()
	elif wants_boost and flow >= tuning.flow_boost_min:
		boost_active = true
		boost_started.emit()

func _step_surface(state: PhysicsDirectBodyState3D, dt: float, active: BoatInputState, wave_h: float) -> void:
	var vel: Vector3 = state.linear_velocity
	var fwd: Vector3 = Vector3(-sin(yaw), 0.0, -cos(yaw))
	var right: Vector3 = Vector3(cos(yaw), 0.0, -sin(yaw))
	var fwd_pre: float = vel.x * fwd.x + vel.z * fwd.z
	var speed_abs: float = absf(fwd_pre)
	var can_drift: bool = active.drift and not is_frozen and speed_abs > tuning.drift_min_speed and absf(active.steer) > 0.15
	drifting = can_drift
	var yaw_factor: float = clampf(speed_abs / 9.0, 0.0, 1.0) * lerpf(1.0, 0.62, clampf(speed_abs / tuning.surface_max_speed, 0.0, 1.0))
	var direction_sign: float = -1.0 if fwd_pre < -0.5 else 1.0
	var yaw_rate: float = tuning.surface_yaw_rate * (tuning.drift_yaw_multiplier if drifting else 1.0)
	yaw -= active.steer * yaw_rate * yaw_factor * direction_sign * dt
	fwd = Vector3(-sin(yaw), 0.0, -cos(yaw))
	right = Vector3(cos(yaw), 0.0, -sin(yaw))
	var fwd_vel: float = vel.x * fwd.x + vel.z * fwd.z
	var lat_vel: float = vel.x * right.x + vel.z * right.z

	if drifting:
		var slip_angle: float = atan2(lat_vel, absf(fwd_vel) + 0.8)
		var intensity: float = clampf(absf(slip_angle) / 0.42, 0.0, 1.0) * clampf(speed_abs / 26.0, 0.0, 1.0)
		drift_intensity = move_toward(drift_intensity, intensity, dt * 3.0)
		if intensity > 0.05 and flow < tuning.flow_max:
			flow = minf(tuning.flow_max, flow + tuning.drift_flow_rate * intensity * dt)
	else:
		drift_intensity = move_toward(drift_intensity, 0.0, dt * 4.5)

	var grip: float = tuning.drift_lateral_grip if drifting else tuning.surface_lateral_grip
	var new_lat: float = lat_vel * exp(-grip * dt)
	var target_fwd: float = 0.0
	var rate: float = tuning.surface_coast_decel
	if boost_active:
		target_fwd = tuning.surface_boost_speed
		rate = tuning.surface_boost_accel
	elif active.throttle > 0.05:
		target_fwd = tuning.surface_max_speed * active.throttle + tuning.current_speed_bonus * current_push
		rate = tuning.surface_accel * (0.45 + 0.55 * active.throttle)
	elif active.throttle < -0.05:
		if fwd_vel > 0.8:
			target_fwd = 0.0
			rate = tuning.surface_brake
		else:
			target_fwd = tuning.surface_reverse_speed * active.throttle
			rate = tuning.surface_reverse_accel
	var new_fwd: float = move_toward(fwd_vel, target_fwd, rate * dt)
	var horiz: Vector3 = fwd * new_fwd + right * new_lat

	var pitch_target: float = 0.025 * clampf(active.throttle, 0.0, 1.0) + minf(active.elevator, 0.0) * 0.24 + maxf(active.elevator, 0.0) * 0.14
	var roll_target: float = -active.steer * (tuning.drift_bank if drifting else tuning.bank_angle) * yaw_factor
	pitch = move_toward(pitch, pitch_target, tuning.surface_pitch_rate * dt)
	roll = move_toward(roll, roll_target, tuning.surface_roll_rate * dt)

	var hop_requested: bool = active.elevator > 0.55 and fwd_pre > tuning.hop_min_speed and _hop_cooldown <= 0.0 and _ground_grace <= 0.0 and not is_frozen
	var dive_requested: bool = active.elevator < -0.45 and fwd_pre > tuning.dive_min_speed and not is_frozen
	if dive_requested:
		_dive_time += dt
	else:
		_dive_time = 0.0

	var origin: Vector3 = state.transform.origin
	var target_vy: float
	if dive_requested and _dive_time > tuning.dive_grace:
		target_vy = -tuning.dive_sink_speed
	elif hop_requested:
		target_vy = tuning.hop_velocity
	else:
		target_vy = clampf((wave_h - origin.y) * tuning.wave_follow_gain, -tuning.wave_follow_max_vy, tuning.wave_follow_max_vy)
	var new_vy: float = move_toward(vel.y, target_vy, tuning.wave_follow_rate * dt)
	if hop_requested:
		new_vy = maxf(new_vy, tuning.hop_velocity)
	var est_y: float = origin.y + new_vy * dt

	if dive_requested and _dive_time > tuning.dive_grace and (wave_h - est_y) > tuning.dive_submerge_margin:
		_transition_mode(Mode.SUBMERGED)
		state.transform = Transform3D(_make_basis(yaw, pitch, roll), origin)
		state.linear_velocity = Vector3(horiz.x, new_vy, horiz.z)
		return

	if hop_requested:
		_hop_cooldown = tuning.hop_cooldown
		_ground_grace = tuning.landing_grace
		pitch = tuning.hop_pitch
		_begin_air()
		_transition_mode(Mode.AIR)
		state.transform = Transform3D(_make_basis(yaw, pitch, roll), origin)
		state.linear_velocity = Vector3(horiz.x, tuning.hop_velocity, horiz.z)
		return

	state.transform = Transform3D(_make_basis(yaw, pitch, roll), origin)
	state.linear_velocity = Vector3(horiz.x, new_vy, horiz.z)

func _step_submerged(state: PhysicsDirectBodyState3D, dt: float, active: BoatInputState, wave_h: float) -> void:
	var vel: Vector3 = state.linear_velocity
	drifting = false
	drift_intensity = move_toward(drift_intensity, 0.0, dt * 5.0)
	var fwd: Vector3 = Vector3(-sin(yaw), 0.0, -cos(yaw))
	var right: Vector3 = Vector3(cos(yaw), 0.0, -sin(yaw))
	var fwd_pre: float = vel.x * fwd.x + vel.z * fwd.z
	var speed_abs: float = absf(fwd_pre)
	var yaw_factor: float = clampf(speed_abs / 8.0, 0.0, 1.0) * lerpf(1.0, 0.72, clampf(speed_abs / tuning.submerged_max_speed, 0.0, 1.0))
	var direction_sign: float = -1.0 if fwd_pre < -0.5 else 1.0
	yaw -= active.steer * tuning.submerged_yaw_rate * yaw_factor * direction_sign * dt
	fwd = Vector3(-sin(yaw), 0.0, -cos(yaw))
	right = Vector3(cos(yaw), 0.0, -sin(yaw))
	var fwd_vel: float = vel.x * fwd.x + vel.z * fwd.z
	var lat_vel: float = vel.x * right.x + vel.z * right.z
	var new_lat: float = lat_vel * exp(-tuning.submerged_lateral_grip * dt)
	var target_fwd: float = 0.0
	var rate: float = tuning.submerged_coast_decel
	if boost_active:
		target_fwd = tuning.submerged_boost_speed
		rate = tuning.submerged_boost_accel
	elif active.throttle > 0.05:
		target_fwd = tuning.submerged_max_speed * active.throttle
		rate = tuning.submerged_accel * (0.5 + 0.5 * active.throttle)
	elif active.throttle < -0.05:
		if fwd_vel > 0.8:
			target_fwd = 0.0
			rate = tuning.submerged_brake
		else:
			target_fwd = tuning.submerged_reverse_speed * active.throttle
			rate = tuning.submerged_reverse_accel
	var new_fwd: float = move_toward(fwd_vel, target_fwd, rate * dt)
	var horiz: Vector3 = fwd * new_fwd + right * new_lat

	var target_vy: float = 0.0
	if active.elevator > 0.05:
		target_vy = tuning.submerged_max_climb * active.elevator
	elif active.elevator < -0.05:
		target_vy = tuning.submerged_max_dive * active.elevator
	var new_vy: float = move_toward(vel.y, target_vy, tuning.submerged_vertical_accel * dt)
	var origin: Vector3 = state.transform.origin
	var limit_y: float = wave_h - tuning.depth_limit
	if new_vy < 0.0 and origin.y < limit_y + tuning.submerged_depth_soft_zone:
		var closeness: float = clampf((limit_y + tuning.submerged_depth_soft_zone - origin.y) / maxf(tuning.submerged_depth_soft_zone, 0.01), 0.0, 1.0)
		# Diving keeps a minimum sink rate so the 100 m limit is actually reachable;
		# releasing Q lets the boat settle at its current depth instead.
		var soft_target: float = -2.4 if active.elevator < -0.05 else new_vy
		new_vy = lerpf(new_vy, soft_target, closeness * 0.80)
	var est_y: float = origin.y + new_vy * dt
	if est_y <= limit_y:
		if not _limit_hit:
			_limit_hit = true
			depth_limit_reached.emit(tuning.depth_limit)
		new_vy = maxf(new_vy, 0.0)
		est_y = limit_y
	else:
		_limit_hit = false

	var pitch_target: float = active.elevator * 0.36
	var roll_target: float = -active.steer * 0.22 * yaw_factor
	pitch = move_toward(pitch, pitch_target, tuning.surface_pitch_rate * dt)
	roll = move_toward(roll, roll_target, tuning.surface_roll_rate * dt)

	# Breach or gentle surfacing.
	if est_y >= wave_h - 0.12:
		if new_vy > tuning.breach_min_vertical_speed:
			_ground_grace = tuning.landing_grace
			pitch = maxf(pitch, 0.22)
			_begin_air()
			_transition_mode(Mode.AIR)
			state.transform = Transform3D(_make_basis(yaw, pitch, roll), Vector3(origin.x, wave_h + 0.04, origin.z))
			state.linear_velocity = Vector3(horiz.x, new_vy, horiz.z)
			breached.emit(Vector3(origin.x, wave_h, origin.z), new_vy)
		else:
			_hop_cooldown = tuning.landing_hop_cooldown
			_ground_grace = tuning.landing_grace
			pitch = move_toward(pitch, 0.0, 0.3)
			_transition_mode(Mode.SURFACE)
			state.transform = Transform3D(_make_basis(yaw, pitch, roll), Vector3(origin.x, wave_h, origin.z))
			state.linear_velocity = Vector3(horiz.x, maxf(new_vy, 0.0), horiz.z)
		return

	if est_y <= limit_y + 0.001:
		origin.y = limit_y
		new_vy = 0.0
	state.transform = Transform3D(_make_basis(yaw, pitch, roll), origin)
	state.linear_velocity = Vector3(horiz.x, new_vy, horiz.z)

func _step_air(state: PhysicsDirectBodyState3D, dt: float, active: BoatInputState, wave_h: float) -> void:
	var vel: Vector3 = state.linear_velocity
	drifting = false
	drift_intensity = move_toward(drift_intensity, 0.0, dt * 6.0)
	var origin: Vector3 = state.transform.origin
	_air_time += dt
	_air_peak_altitude = maxf(_air_peak_altitude, origin.y - wave_h)
	yaw -= active.steer * tuning.air_yaw_rate * dt
	pitch = move_toward(pitch, active.elevator * tuning.air_pitch_max, tuning.air_pitch_rate * dt)
	roll = move_toward(roll, -active.steer * tuning.air_roll_max, tuning.air_roll_rate * dt)

	var new_vy: float = vel.y - tuning.air_gravity * dt
	var speed_ratio: float = clampf(Vector2(vel.x, vel.z).length() / 30.0, 0.35, 1.0)
	if active.elevator > 0.0:
		new_vy += tuning.air_gravity * tuning.air_lift_factor * active.elevator * speed_ratio * dt
	elif active.elevator < 0.0:
		new_vy += tuning.air_gravity * tuning.air_lift_factor * 0.6 * active.elevator * speed_ratio * dt
	var drag: float = exp(-tuning.air_drag_horizontal * dt)
	var horiz := Vector3(vel.x * drag, 0.0, vel.z * drag)
	var falling_y: float = origin.y + new_vy * dt
	if falling_y <= wave_h + 0.03 and new_vy <= 0.0:
		_land_airborne(state, wave_h, origin, horiz, new_vy)
		return
	state.transform = Transform3D(_make_basis(yaw, pitch, roll), origin)
	state.linear_velocity = Vector3(horiz.x, new_vy, horiz.z)

func _land_airborne(state: PhysicsDirectBodyState3D, wave_h: float, origin: Vector3, horiz: Vector3, incoming_vy: float) -> void:
	var clean: bool = absf(pitch) <= tuning.air_clean_pitch and incoming_vy >= -tuning.air_clean_vertical_speed and absf(roll) <= tuning.air_clean_roll
	var quality: float = clampf(1.0 - absf(pitch) / 0.5, 0.0, 1.0) * clampf(1.0 - absf(incoming_vy) / 22.0, 0.0, 1.0)
	var big: bool = _air_peak_altitude >= tuning.air_reward_peak or _air_time >= tuning.air_reward_time
	var went_under: bool = (not clean) and (pitch < tuning.air_dive_threshold_pitch or incoming_vy < tuning.air_dive_threshold_vertical)
	var retention: float = tuning.air_speed_retention_clean if clean else tuning.air_speed_retention_hard
	horiz *= retention
	if clean and big:
		flow = minf(tuning.flow_max, flow + tuning.flow_jump_bonus)
	elif not clean:
		flow = maxf(0.0, flow - tuning.flow_hard_landing_loss)
	flow_changed.emit(flow)
	last_landing_clean = clean
	last_landing_big = big
	last_landing_quality = quality
	_hop_cooldown = tuning.landing_hop_cooldown
	_ground_grace = tuning.landing_grace
	_air_peak_altitude = 0.0
	_air_time = 0.0
	var land_pos := Vector3(origin.x, wave_h, origin.z)
	if went_under:
		pitch = minf(pitch, -0.2)
		_transition_mode(Mode.SUBMERGED)
		var submerged_vy: float = maxf(minf(incoming_vy * 0.5, -2.0), -tuning.submerged_max_dive)
		state.transform = Transform3D(_make_basis(yaw, pitch, roll), Vector3(origin.x, wave_h - 0.25, origin.z))
		state.linear_velocity = Vector3(horiz.x, submerged_vy, horiz.z)
	else:
		pitch = 0.0
		roll *= 0.3
		_transition_mode(Mode.SURFACE)
		state.transform = Transform3D(_make_basis(yaw, 0.0, roll), land_pos)
		state.linear_velocity = Vector3(horiz.x, -0.2, horiz.z)
	landed.emit(land_pos, clean, quality, went_under, big)

func _update_telemetry(state: PhysicsDirectBodyState3D, wave_h: float) -> void:
	var pos: Vector3 = state.transform.origin
	var vel: Vector3 = state.linear_velocity
	var fwd := Vector3(-sin(yaw), 0.0, -cos(yaw))
	var right := Vector3(cos(yaw), 0.0, -sin(yaw))
	forward_speed = vel.x * fwd.x + vel.z * fwd.z
	lateral_speed = vel.x * right.x + vel.z * right.z
	vertical_speed = vel.y
	speed_ms = Vector2(vel.x, vel.z).length()
	depth_m = maxf(0.0, wave_h - pos.y)
	altitude_m = maxf(0.0, pos.y - wave_h)
	if depth_m > max_depth_reached:
		max_depth_reached = depth_m
	if depth_m >= tuning.depth_warning and not _depth_warned:
		_depth_warned = true
		depth_warning.emit(depth_m)
	elif depth_m < tuning.depth_warning - 4.0:
		_depth_warned = false

# ---------------------------------------------------------------------------
# Transitions, placement, collisions
# ---------------------------------------------------------------------------

func _make_basis(yaw_in: float, pitch_in: float, roll_in: float) -> Basis:
	return Basis(Vector3.UP, yaw_in) * Basis(Vector3.RIGHT, pitch_in) * Basis(Vector3.BACK, roll_in)

func _begin_air() -> void:
	_air_peak_altitude = 0.0
	_air_time = 0.0

func _transition_mode(new_mode: int) -> void:
	if mode == new_mode:
		return
	var old_mode: int = mode
	mode = new_mode
	mode_time = 0.0
	mode_changed.emit(new_mode, old_mode)

func _apply_placement(state: PhysicsDirectBodyState3D, data: Dictionary) -> void:
	var tr: Transform3D = data["transform"]
	var new_mode: int = int(data["mode"])
	var flow_value: float = float(data["flow"])
	var old_mode: int = mode
	yaw = yaw_from_transform(tr)
	pitch = 0.0
	roll = 0.0
	var origin: Vector3 = tr.origin
	if new_mode == Mode.SURFACE and bool(data["snap_wave"]):
		origin.y = wave_field.height(origin.x, origin.z, water_time + 0.016)
	mode = new_mode
	mode_time = 0.0
	flow = clampf(flow_value if flow_value >= 0.0 else flow, 0.0, tuning.flow_max)
	boost_active = false
	drifting = false
	drift_intensity = 0.0
	_dive_time = 0.0
	_hop_cooldown = 0.0
	_ground_grace = 0.0
	_collision_cooldown = 0.0
	_collision_pending = false
	_air_peak_altitude = 0.0
	_air_time = 0.0
	_depth_warned = false
	_limit_hit = false
	input_state = _idle_input
	state.transform = Transform3D(_make_basis(yaw, 0.0, 0.0), origin)
	state.linear_velocity = Vector3.ZERO
	state.angular_velocity = Vector3.ZERO
	# Respawn/initial placement is a teleport: do not interpolate across the map.
	reset_physics_interpolation.call_deferred()
	_update_telemetry(state, wave_field.height(origin.x, origin.z, water_time))
	flow_changed.emit(flow)
	if mode != old_mode:
		mode_changed.emit(mode, old_mode)
	respawned.emit(mode)

func _on_body_entered(_body: Node) -> void:
	if _collision_pending or _collision_cooldown > 0.0:
		return
	if _pre_impact_speed < tuning.collision_min_speed:
		return
	_collision_pending = true
	_collision_strength = _pre_impact_speed
	_collision_position = global_position

func _apply_collision_penalty(state: PhysicsDirectBodyState3D) -> void:
	if _collision_cooldown > 0.0 or _collision_strength < tuning.collision_min_speed:
		return
	var vel: Vector3 = state.linear_velocity
	vel.x *= tuning.collision_speed_retention
	vel.z *= tuning.collision_speed_retention
	if mode == Mode.AIR:
		vel.y *= 0.5
	state.linear_velocity = vel
	flow = maxf(0.0, flow - tuning.flow_collision_loss)
	flow_changed.emit(flow)
	if boost_active:
		boost_active = false
		boost_ended.emit()
	_collision_cooldown = tuning.collision_cooldown
	collided.emit(_collision_position, _collision_strength)

# ---------------------------------------------------------------------------
# Audio / visual hooks
# ---------------------------------------------------------------------------

func _process(_delta: float) -> void:
	if not has_node("/root/AudioDirector"):
		return
	var max_speed: float = tuning.surface_max_speed
	if mode == Mode.SUBMERGED:
		max_speed = tuning.submerged_max_speed
	elif mode == Mode.AIR:
		max_speed = tuning.surface_boost_speed
	var ratio: float = clampf(speed_ms / max_speed, 0.0, 1.5)
	var thr: float = clampf(absf(input_state.throttle), 0.0, 1.0)
	var audio := get_node("/root/AudioDirector")
	audio.call("set_engine_state", ratio, thr, boost_active, mode == Mode.AIR, mode == Mode.SUBMERGED and not is_frozen)
