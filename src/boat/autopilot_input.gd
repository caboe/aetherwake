extends BoatInput
class_name AutopilotInput
## Debug/test autopilot. Follows the course centerline with pure-pursuit steering
## and performs the scripted vertical maneuvers for the buoyant boat: hold Q to
## dive under the Tauchschwelle / stay down, release Q to rise and breach-jump
## over both Riffkämme. There is no separate climb key.

enum Action { NONE, GATE_DIVE, GATE_RISE, GATE_RECOVER_AIR, JUMP_DIVE, JUMP_RISE, JUMP_RECOVER_AIR }

const ACTION_NAMES := ["NONE", "GATE_DIVE", "GATE_RISE", "GATE_RECOVER_AIR", "JUMP_DIVE", "JUMP_RISE", "JUMP_RECOVER_AIR"]

var course: CourseLayout
var enabled: bool = true
var use_boost: bool = false
var use_drift: bool = false
var debug_log: bool = false

# Tuning knobs for the automated run.
var gate_dive_start_dist: float = 64.0
var gate_target_depth: float = 18.6
var jump_dive_start_dist: float = 94.0
var jump_depth_target: float = 4.2
var lookahead_base: float = 14.0
var lookahead_speed: float = 0.42
var steer_gain: float = 2.35

var action: int = Action.NONE
var target_wall_s: float = -1.0
var action_time: float = 0.0
var _state := BoatInputState.new()
var _last_s: float = -1.0
var _last_mode: int = -1
var _action_changes: int = 0
var _gate_s: float = 0.0
var _gate_crossed_noted: bool = false
var _dbg_s: float = 0.0
var _dbg_mode: String = ""
var _dbg_depth: float = 0.0
var _dbg_alt: float = 0.0
var _dbg_speed: float = 0.0
var event_log: Array[String] = []

func _init(layout: CourseLayout = null) -> void:
	course = layout

func reset_action() -> void:
	action = Action.NONE
	target_wall_s = -1.0
	action_time = 0.0
	_last_s = -1.0
	_last_mode = -1

func _set_action(new_action: int, wall_s: float = -1.0) -> void:
	if action == new_action and target_wall_s == wall_s:
		return
	action = new_action
	target_wall_s = wall_s
	action_time = 0.0
	_action_changes += 1
	var line: String = "[AUTOPILOT] %s s=%.1f mode=%s depth=%.1f alt=%.1f speed=%.1f wall=%.1f" % [ACTION_NAMES[action], _dbg_s, _dbg_mode, _dbg_depth, _dbg_alt, _dbg_speed, wall_s]
	event_log.append(line)
	if event_log.size() > 80:
		event_log.pop_front()
	if debug_log:
		print(line)

func action_name() -> String:
	return ACTION_NAMES[action]

func sample(boat: Boat, delta: float) -> BoatInputState:
	_state.throttle = 0.0
	_state.steer = 0.0
	_state.dive = false
	_state.drift = false
	_state.boost = false
	if course == null or boat == null or not enabled:
		return _state
	if boat.is_frozen:
		return _state
	action_time += delta
	var pos: Vector3 = boat.global_position
	var s: float = course.nearest_s(pos)
	var total: float = course.total_length
	if _last_s >= 0.0:
		var jump_s: float = wrapf(s - _last_s, -total * 0.5, total * 0.5)
		if absf(jump_s) > 160.0:
			# Respawn/teleport: abandon the current maneuver so the new position is driven cleanly.
			_set_action(Action.NONE)
	_last_s = s
	if boat.mode != _last_mode:
		_last_mode = boat.mode

	_dbg_s = s
	_dbg_mode = Boat.MODE_LABELS[boat.mode]
	_dbg_depth = boat.depth_m
	_dbg_alt = boat.altitude_m
	_dbg_speed = boat.speed_ms
	_gate_s = course.gates[4].s
	var d_gate: float = course.delta_s(s, _gate_s)
	var s_rel_gate: float = wrapf(s - _gate_s, -total * 0.5, total * 0.5)

	# --- Start a new maneuver -------------------------------------------------
	if action == Action.NONE and boat.mode == Boat.Mode.SURFACE:
		if d_gate > 2.0 and d_gate <= gate_dive_start_dist:
			_gate_crossed_noted = false
			_set_action(Action.GATE_DIVE)
		elif boat.mode == Boat.Mode.SURFACE:
			var best_dist := 1.0e9
			var best_wall := -1.0
			for obs in course.obstacles:
				var d_wall: float = course.delta_s(s, obs.s)
				if d_wall > 2.0 and d_wall <= jump_dive_start_dist and d_wall < best_dist:
					best_dist = d_wall
					best_wall = obs.s
			if best_wall >= 0.0:
				_set_action(Action.JUMP_DIVE, best_wall)

	# --- Advance the maneuver ------------------------------------------------
	match action:
		Action.GATE_DIVE:
			_state.dive = true
			if boat.mode == Boat.Mode.SUBMERGED and boat.depth_m >= gate_target_depth:
				# Release Q shortly before the gate. The boat still carries downward
				# momentum, crosses the opening while buoyancy turns it around, and
				# rises out on the far side. (Holding Q right up to the gate made the
				# boat overshoot the -22.5 m bottom of the opening on some laps.)
				_set_action(Action.GATE_RISE)
		Action.GATE_RISE:
			# Released Q: buoyancy turns the boat and carries it through the surface.
			if boat.mode == Boat.Mode.AIR:
				_set_action(Action.GATE_RECOVER_AIR)
			elif boat.mode == Boat.Mode.SURFACE and action_time > 0.3:
				_set_action(Action.NONE)
		Action.GATE_RECOVER_AIR:
			if boat.mode != Boat.Mode.AIR:
				_set_action(Action.NONE)
		Action.JUMP_DIVE:
			var s_rel_wall: float = wrapf(s - target_wall_s, -total * 0.5, total * 0.35)
			_state.dive = true
			if boat.mode == Boat.Mode.SUBMERGED and (boat.depth_m >= jump_depth_target or s_rel_wall > -24.0):
				_set_action(Action.JUMP_RISE, target_wall_s)
		Action.JUMP_RISE:
			# Released Q at depth: automatic buoyant rise becomes the breach jump.
			if boat.mode == Boat.Mode.AIR:
				_set_action(Action.JUMP_RECOVER_AIR, target_wall_s)
			elif boat.mode == Boat.Mode.SURFACE and action_time > 0.25:
				# Surfaced without enough vertical speed: dive again for another attempt.
				_set_action(Action.JUMP_DIVE, target_wall_s)
		Action.JUMP_RECOVER_AIR:
			if boat.mode != Boat.Mode.AIR:
				# Touched down (or clipped the ridge): always end the recovery phase.
				# If the ridge is still ahead, the regular trigger will start a fresh attempt.
				_set_action(Action.NONE)
		_:
			pass

	# --- Horizontal steering and throttle ------------------------------------
	var pos_2d := Vector2(pos.x, pos.z)
	var lookahead: float = lookahead_base + clampf(boat.speed_ms, 0.0, 46.0) * lookahead_speed
	if boat.mode == Boat.Mode.AIR:
		_state.steer = 0.0
	else:
		var target: Vector2 = course.sample_xz(course.wrap_s(s + lookahead))
		var to_target: Vector2 = target - pos_2d
		if to_target.length_squared() > 0.01:
			var desired_yaw: float = atan2(-to_target.x, -to_target.y)
			var yaw_error: float = wrapf(desired_yaw - boat.yaw, -PI, PI)
			_state.steer = clampf(-yaw_error * steer_gain, -1.0, 1.0)

	if action != Action.NONE and action != Action.GATE_RECOVER_AIR:
		_state.throttle = 1.0
	elif action == Action.GATE_RECOVER_AIR or action == Action.JUMP_RECOVER_AIR:
		_state.throttle = 1.0
	else:
		# Ease off a little for very sharp upcoming bends.
		var dir_a: Vector2 = course.sample_tangent(course.wrap_s(s + 8.0))
		var dir_b: Vector2 = course.sample_tangent(course.wrap_s(s + 44.0))
		var turn: float = absf(wrapf(atan2(dir_b.x, dir_b.y) - atan2(dir_a.x, dir_a.y), -PI, PI))
		_state.throttle = clampf(1.0 - maxf(0.0, turn - 0.45) * 1.25, 0.50, 1.0)

	if use_drift and action == Action.NONE and boat.mode == Boat.Mode.SURFACE and boat.speed_ms > 16.0 and absf(_state.steer) > 0.55:
		_state.drift = true
	if use_boost and action == Action.NONE and boat.mode == Boat.Mode.SURFACE and boat.flow >= 38.0:
		# Only boost when the next hazard is at least 150 m away.
		var clear_ahead: bool = d_gate > 150.0
		for obs in course.obstacles:
			if course.delta_s(s, obs.s) < 150.0:
				clear_ahead = false
		_state.boost = clear_ahead
	return _state
