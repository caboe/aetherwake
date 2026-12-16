extends Node
class_name RaceDirector
## Race and free-ride logic. It runs the clock, validates 3D gate crossings,
## handles currents, deep rings, off-course recovery, respawns, laps and results.
## UI and audio listen to its signals and poll read-only properties.

signal gate_passed(gate_index: int, flow_gain: float, lap_number: int)
signal lap_completed(lap_number: int, lap_ms: int, best_lap_ms: int)
signal race_finished(result: Dictionary)
signal respawned(reason: String)
signal off_course_changed(active: bool)
signal ring_collected(ring_index: int, flow_gain: float)
signal current_entered(current_index: int, flow_gain: float)
signal warning(kind: String, data: Dictionary)
signal finishing_soon()

const MODE_NONE := "none"
const MODE_RACE := "race"
const MODE_FREE := "free"

var course: CourseLayout
var boat: Boat
var world: World
var mode: String = MODE_NONE
var active: bool = false
var timing: bool = false
var finished: bool = false
var total_laps: int = 3
var lap: int = 1
var next_gate_index: int = -1
var last_passed_gate: int = -1
var elapsed_ms_f: float = 0.0
var lap_start_ms_f: float = 0.0
var lap_times_ms: Array[int] = []
var best_lap_ms: int = 0
var gate_cooldown: float = 0.0
var off_course_time: float = 0.0
var off_course_active: bool = false
var current_push_active: float = 0.0
var rings_collected: Array[bool] = []
var current_cooldowns: Array[float] = []
var gate_cooldowns_free: Array[float] = []
var _prev_pos: Vector3 = Vector3.ZERO
var _ring_ids: Array = []
var _missed_warned: int = -1
var _respawn_count: int = 0
var _finish_lock: float = 0.0

func setup(layout: CourseLayout, boat_ref: Boat, world_ref: World) -> void:
	course = layout
	boat = boat_ref
	world = world_ref
	reset_rings()
	reset_cooldowns()

func reset_cooldowns() -> void:
	current_cooldowns.clear()
	for c in course.currents:
		current_cooldowns.append(0.0)
	gate_cooldowns_free.clear()
	for g in course.gates:
		gate_cooldowns_free.append(0.0)

func reset_rings() -> void:
	rings_collected.clear()
	for i in course.depth_rings.size():
		rings_collected.append(false)
		if world != null:
			world.set_ring_collected(i, false)

func start_grid_transform() -> Transform3D:
	var s: float = course.start_s()
	return Transform3D(Basis.looking_at(course.sample_forward(s), Vector3.UP), course.point_at(s, 0.0, 0.0))

func begin_race(laps: int = 3) -> void:
	mode = MODE_RACE
	active = true
	timing = true
	finished = false
	total_laps = maxi(laps, 1)
	lap = 1
	next_gate_index = 1
	last_passed_gate = -1
	elapsed_ms_f = 0.0
	lap_start_ms_f = 0.0
	lap_times_ms.clear()
	best_lap_ms = 0
	gate_cooldown = 0.2
	off_course_time = 0.0
	off_course_active = false
	current_push_active = 0.0
	_missed_warned = -1
	_respawn_count = 0
	_finish_lock = 0.0
	reset_cooldowns()
	if boat != null:
		_prev_pos = boat.global_position
		boat.current_push = 0.0
	if world != null:
		world.set_gate_states(next_gate_index, true, false, false)

func begin_free_ride() -> void:
	mode = MODE_FREE
	active = true
	timing = false
	finished = false
	next_gate_index = -1
	last_passed_gate = -1
	lap = 0
	elapsed_ms_f = 0.0
	lap_start_ms_f = 0.0
	lap_times_ms.clear()
	best_lap_ms = 0
	gate_cooldown = 0.2
	off_course_time = 0.0
	off_course_active = false
	current_push_active = 0.0
	_missed_warned = -1
	reset_cooldowns()
	if boat != null:
		_prev_pos = boat.global_position
		boat.current_push = 0.0
	if world != null:
		world.set_gate_states(-1, false, true, false)

func stop() -> void:
	active = false
	timing = false
	next_gate_index = -1
	if boat != null:
		boat.current_push = 0.0

func set_idle_gates() -> void:
	if world != null:
		world.set_gate_states(-1, false, true, false)

func elapsed_ms() -> int:
	return int(round(elapsed_ms_f))

func current_lap_ms() -> int:
	if not timing:
		return 0
	return int(round(elapsed_ms_f - lap_start_ms_f))

func next_gate() -> GateSpec:
	if mode == MODE_RACE and next_gate_index >= 0 and next_gate_index < course.gates.size():
		return course.gates[next_gate_index]
	return null

func off_course_seconds_left() -> float:
	return maxf(0.0, CourseLayout.OFF_COURSE_RESET_TIME - off_course_time)

func _physics_process(delta: float) -> void:
	if not active or boat == null or course == null:
		return
	gate_cooldown = maxf(0.0, gate_cooldown - delta)
	_finish_lock = maxf(0.0, _finish_lock - delta)
	for i in current_cooldowns.size():
		current_cooldowns[i] = maxf(0.0, current_cooldowns[i] - delta)
	for i in gate_cooldowns_free.size():
		gate_cooldowns_free[i] = maxf(0.0, gate_cooldowns_free[i] - delta)
	if timing:
		elapsed_ms_f += delta * 1000.0

	if Input.is_action_just_pressed("reset_course") and not _is_autopilot():
		request_respawn("manual")
		return

	var pos: Vector3 = boat.global_position
	var prev: Vector3 = _prev_pos
	var dt: float = delta

	# --- Gate crossings ------------------------------------------------------
	var crossings: Array = []
	for g in course.gates:
		var d_prev: float = (prev - g.position).dot(g.forward)
		var d_cur: float = (pos - g.position).dot(g.forward)
		if d_prev < 0.0 and d_cur >= 0.0:
			var denom: float = d_cur - d_prev
			var t: float = 1.0 if absf(denom) < 0.000001 else clampf(-d_prev / denom, 0.0, 1.0)
			var cross_pos: Vector3 = prev.lerp(pos, t)
			if g.contains_lateral(cross_pos) and g.contains_vertical(cross_pos.y):
				crossings.append({"gate": g, "t": t, "pos": cross_pos})
	crossings.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return float(a["t"]) < float(b["t"]))
	for c in crossings:
		var gate: GateSpec = c["gate"]
		var cross_pos: Vector3 = c["pos"]
		if mode == MODE_RACE:
			_process_race_gate(gate, cross_pos)
		elif mode == MODE_FREE:
			_process_free_gate(gate)
		if not active:
			break
	_prev_pos = pos

	if not active:
		return

	# --- Currents and rings --------------------------------------------------
	var s_now: float = course.nearest_s(pos)
	var lateral_now: float = course.lateral_offset(pos, s_now)
	var wave_h: float = boat.wave_field.height(pos.x, pos.z, boat.water_time)
	var rel_height: float = pos.y - wave_h
	_update_currents(s_now, lateral_now, rel_height)
	_update_rings(pos)

	# --- Off-course recovery (race only) ------------------------------------
	if mode == MODE_RACE and timing:
		_update_off_course(pos, s_now, dt)
		_update_missed_gate_hint(s_now)

func _process_race_gate(gate: GateSpec, _cross_pos: Vector3) -> void:
	if gate_cooldown > 0.0:
		return
	if gate.index != next_gate_index:
		return
	var flow_gain: float = boat.tuning.flow_gate
	boat.add_flow(flow_gain)
	gate_passed.emit(gate.index, flow_gain, lap)
	last_passed_gate = gate.index
	if gate.index == 0:
		var lap_ms: int = int(round(elapsed_ms_f - lap_start_ms_f))
		lap_times_ms.append(lap_ms)
		if best_lap_ms <= 0 or lap_ms < best_lap_ms:
			best_lap_ms = lap_ms
		lap_start_ms_f = elapsed_ms_f
		if lap >= total_laps:
			_finish_race()
			return
		lap_completed.emit(lap, lap_ms, best_lap_ms)
		lap += 1
		next_gate_index = 1
	else:
		next_gate_index = (gate.index + 1) % course.gates.size()
	_missed_warned = -1
	gate_cooldown = 0.12
	if world != null:
		world.set_gate_states(next_gate_index, true, false, false)

func _process_free_gate(gate: GateSpec) -> void:
	if gate.index < 0 or gate.index >= gate_cooldowns_free.size():
		return
	if gate_cooldowns_free[gate.index] > 0.0:
		return
	gate_cooldowns_free[gate.index] = 5.0
	var flow_gain: float = boat.tuning.flow_gate
	boat.add_flow(flow_gain)
	gate_passed.emit(gate.index, flow_gain, 0)

func _update_currents(s_now: float, lateral_now: float, rel_height: float) -> void:
	var found: Dictionary = course.current_at(boat.global_position, s_now, lateral_now, rel_height)
	if found.is_empty():
		boat.current_push = 0.0
		current_push_active = 0.0
		return
	var spec: TideCurrentSpec = found["spec"]
	boat.current_push = spec.push
	current_push_active = spec.push
	var idx: int = spec.index
	if idx >= 0 and idx < current_cooldowns.size() and current_cooldowns[idx] <= 0.0:
		current_cooldowns[idx] = 6.0
		boat.add_flow(spec.flow_reward)
		current_entered.emit(idx, spec.flow_reward)

func _update_rings(pos: Vector3) -> void:
	for i in course.depth_rings.size():
		if i >= rings_collected.size() or rings_collected[i]:
			continue
		var ring: DepthRingSpec = course.depth_rings[i]
		if pos.distance_to(ring.position) <= ring.radius + 1.0:
			rings_collected[i] = true
			boat.add_flow(ring.flow_reward)
			if world != null:
				world.set_ring_collected(i, true)
			ring_collected.emit(i, ring.flow_reward)

func _update_off_course(pos: Vector3, _s_now: float, dt: float) -> void:
	var dist: float = course.distance_to_centerline(pos)
	var corridor: float = course.CORRIDOR_WIDTH
	if dist > corridor:
		off_course_time = minf(off_course_time + dt, CourseLayout.OFF_COURSE_RESET_TIME + 1.0)
		if not off_course_active and off_course_time >= CourseLayout.OFF_COURSE_WARN_TIME:
			off_course_active = true
			off_course_changed.emit(true)
			warning.emit("off_course", {"seconds": off_course_seconds_left()})
		if off_course_time >= CourseLayout.OFF_COURSE_RESET_TIME:
			request_respawn("off_course")
	else:
		off_course_time = maxf(0.0, off_course_time - dt * 2.5)
		if off_course_active and off_course_time < 0.6:
			off_course_active = false
			off_course_changed.emit(false)

func _update_missed_gate_hint(s_now: float) -> void:
	if next_gate_index < 0 or next_gate_index >= course.gates.size():
		return
	if _missed_warned == next_gate_index:
		return
	var gate: GateSpec = course.gates[next_gate_index]
	# How far the boat is past the next gate along the circuit.
	var past: float = course.delta_s(gate.s, s_now)
	if past > 42.0 and past < course.total_length * 0.35:
		_missed_warned = next_gate_index
		warning.emit("gate_missed", {"gate": gate.index})

func _finish_race() -> void:
	if finished:
		return
	finished = true
	active = false
	timing = false
	next_gate_index = -1
	boat.current_push = 0.0
	total_laps = maxi(total_laps, lap)
	var total_ms: int = int(round(elapsed_ms_f))
	var medal: String = "bronze"
	if total_ms <= CourseLayout.MEDAL_GOLD_MS:
		medal = "gold"
	elif total_ms <= CourseLayout.MEDAL_SILVER_MS:
		medal = "silver"
	var result := {
		"valid": true,
		"total_ms": total_ms,
		"lap_times_ms": lap_times_ms.duplicate(),
		"best_lap_ms": best_lap_ms,
		"medal": medal,
		"total_laps": total_laps,
		"top_depth_m": boat.max_depth_reached,
	}
	if world != null:
		world.set_gate_states(-1, false, false, true)
	race_finished.emit(result)

func request_respawn(reason: String = "manual") -> void:
	if boat == null or not active:
		return
	var s: float
	var spawn_mode: int = Boat.Mode.SURFACE
	var flow_value: float = 0.0
	var height: float = 0.0
	if mode == MODE_RACE:
		if last_passed_gate >= 0:
			var gate: GateSpec = course.gates[last_passed_gate]
			s = course.wrap_s(gate.s + 6.0)
			if gate.submerged:
				spawn_mode = Boat.Mode.SUBMERGED
				height = gate.center_y
			else:
				spawn_mode = Boat.Mode.SURFACE
				height = 0.0
		else:
			s = course.start_s()
			spawn_mode = Boat.Mode.SURFACE
			height = 0.0
		flow_value = 0.0
	else:
		s = course.nearest_s(boat.global_position)
		spawn_mode = Boat.Mode.SURFACE
		height = 0.0
		flow_value = boat.flow
	var fwd: Vector3 = course.sample_forward(s)
	var base: Vector3 = course.point_at(s, 0.0, height)
	var xf := Transform3D(Basis.looking_at(fwd, Vector3.UP), base)
	boat.request_placement(xf, spawn_mode, flow_value, true)
	_prev_pos = base
	gate_cooldown = CourseLayout.RESET_GATE_COOLDOWN
	off_course_time = 0.0
	if off_course_active:
		off_course_active = false
		off_course_changed.emit(false)
	_missed_warned = -1
	boat.current_push = 0.0
	_respawn_count += 1
	gate_cooldown = maxf(gate_cooldown, 0.75)
	# Free ride: place at the closest centreline point but keep the current headings plane.
	# One-tick gate guard prevents the teleport from triggering a gate.
	respawned.emit(reason)

func _is_autopilot() -> bool:
	return boat != null and boat.controller is AutopilotInput

# ---------------------------------------------------------------------------
# Debug / test helpers
# ---------------------------------------------------------------------------

func simulate_gate_crossing(gate_index: int) -> void:
	## Test hook: feed a gate crossing with the boat positioned just before the gate plane.
	if boat == null or gate_index < 0 or gate_index >= course.gates.size():
		return
	var g: GateSpec = course.gates[gate_index]
	var before: Vector3 = g.position - g.forward * 1.0
	var after: Vector3 = g.position + g.forward * 1.0
	_prev_pos = before
	boat.global_position = after
