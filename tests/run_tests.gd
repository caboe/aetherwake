extends SceneTree
## Headless test suite for AETHERWAKE.
## Run: godot --headless --path . --script res://tests/run_tests.gd

class ScriptedInput extends BoatInput:
	var throttle := 0.0
	var steer := 0.0
	var dive := false
	var drift := false
	var boost := false
	func sample(_boat: Boat, _delta: float) -> BoatInputState:
		var st := BoatInputState.new()
		st.throttle = throttle
		st.steer = steer
		st.dive = dive
		st.drift = drift
		st.boost = boost
		return st

var _pass: int = 0
var _fail: int = 0
var _failures: Array[String] = []
var _settings_node: Node = null
var _settings_path: String = ""
var _gate_events: Array[int] = []
var _lap_events: Array[int] = []
var _race_result: Dictionary = {}
var _respawn_events: Array[String] = []

func _initialize() -> void:
	_run.call_deferred()

func _check(cond: bool, msg: String) -> void:
	if cond:
		_pass += 1
	else:
		_fail += 1
		_failures.append(msg)
		print("  FAIL: ", msg)

func _group(title: String) -> void:
	print("== ", title)

func _frames(n: int) -> void:
	for i in n:
		await physics_frame

func _run() -> void:
	Engine.time_scale = 1.0
	_setup_settings()
	_test_course()
	_test_wave_sync()
	_test_savedata()
	_test_quality()
	await _test_boat_surface_boost_drift()
	await _test_boat_jump_air()
	await _test_race_logic()
	await _test_world_and_deep_dive()
	Engine.time_scale = 1.0
	_cleanup_files()
	print("TESTS: %d passed, %d failed" % [_pass, _fail])
	if _fail > 0:
		for f in _failures:
			print("  - ", f)
	quit(1 if _fail > 0 else 0)

func _cleanup_files() -> void:
	if _settings_path != "":
		DirAccess.remove_absolute(ProjectSettings.globalize_path(_settings_path))

func _setup_settings() -> void:
	_group("Input & Settings setup")
	_settings_path = "user://test_settings_%d.cfg" % Time.get_ticks_usec()
	DirAccess.remove_absolute(ProjectSettings.globalize_path(_settings_path))
	var script: Script = load("res://src/autoload/settings.gd")
	_settings_node = script.new()
	_settings_node.name = "Settings"
	_settings_node.set("config_path", _settings_path)
	get_root().add_child(_settings_node)
	for action in ["accelerate", "reverse", "steer_left", "steer_right", "dive", "drift", "boost", "reset_course", "pause"]:
		_check(InputMap.has_action(action), "Input action missing: " + action)
	_check(_key_bound("accelerate", KEY_W), "accelerate bound to physical W")
	_check(_key_bound("reverse", KEY_S), "reverse bound to physical S")
	_check(_key_bound("steer_left", KEY_A), "steer_left bound to physical A")
	_check(_key_bound("steer_right", KEY_D), "steer_right bound to physical D")
	_check(_key_bound("dive", KEY_Q), "dive bound to physical Q")
	_check(not InputMap.has_action("elevator_down") and not InputMap.has_action("elevator_up"), "legacy elevator actions removed")
	_check(not _key_bound("dive", KEY_E), "E is not a dive/jump binding")
	_check(_key_bound("drift", KEY_SPACE), "drift bound to Space")
	_check(_key_bound("boost", KEY_SHIFT), "boost bound to Shift")
	_check(_key_bound("reset_course", KEY_R), "reset_course bound to R")
	_check(_joy_button_bound("dive", JOY_BUTTON_LEFT_SHOULDER), "dive bound to gamepad LB")
	for action in ["dive", "drift", "boost", "reset_course", "pause", "accelerate", "reverse"]:
		_check(not _joy_button_bound(action, JOY_BUTTON_RIGHT_SHOULDER), "RB has no jump binding on " + action)
	_check(_joy_button_bound("drift", JOY_BUTTON_A), "drift bound to gamepad A")
	_check(_joy_button_bound("boost", JOY_BUTTON_X), "boost bound to gamepad X")
	_check(_joy_button_bound("reset_course", JOY_BUTTON_Y), "reset bound to gamepad Y")
	_check(_joy_button_bound("pause", JOY_BUTTON_START), "pause bound to gamepad Start")
	# Fresh default settings round trip on an isolated config path.
	_check(_settings_node.call("get_value", "video", "quality") == "high", "default quality is high")
	_settings_node.call("set_value", "controls", "shake", false, true)
	_settings_node.call("set_value", "controls", "steering_sensitivity", 1.25, true)
	_settings_node.call("set_value", "audio", "music", 0.4, true)
	_settings_node.call("reload_from_disk")
	_check(bool(_settings_node.call("get_value", "controls", "shake")) == false, "camera shake persisted")
	_check(absf(float(_settings_node.call("get_value", "controls", "steering_sensitivity")) - 1.25) < 0.001, "steering sensitivity persisted")
	_check(absf(float(_settings_node.call("get_value", "audio", "music")) - 0.4) < 0.001, "music volume persisted")
	# Restore defaults for the remaining tests.
	_settings_node.call("set_value", "controls", "shake", true, false)
	_settings_node.call("set_value", "controls", "steering_sensitivity", 1.0, false)
	_settings_node.call("set_value", "audio", "music", 0.7, false)

func _key_bound(action: String, key_code: int) -> bool:
	for ev in InputMap.action_get_events(action):
		if ev is InputEventKey and (ev as InputEventKey).physical_keycode == key_code:
			return true
	return false

func _joy_button_bound(action: String, button: int) -> bool:
	for ev in InputMap.action_get_events(action):
		if ev is InputEventJoypadButton and (ev as InputEventJoypadButton).button_index == button:
			return true
	return false

# ---------------------------------------------------------------------------
# Course & data
# ---------------------------------------------------------------------------

func _test_course() -> void:
	_group("Course layout")
	var c := CourseLayout.new()
	_check(c.total_length > 1750.0 and c.total_length < 2050.0, "course length about 1.9 km (got %.1f)" % c.total_length)
	_check(c.gates.size() == 10, "exactly 10 gates")
	_check(c.gates[0].s < 1.0, "gate 0 is start/finish at s=0")
	var strictly_ordered := true
	for i in range(1, c.gates.size()):
		if c.gates[i].s <= c.gates[i - 1].s:
			strictly_ordered = false
		_check(c.gates[i].index == i, "gate index %d in order" % i)
	_check(strictly_ordered, "gates sorted by distance along the course")
	_check(c.gates[4].submerged, "gate 4 is submerged")
	_check(absf(c.gates[4].center_y + 18.0) < 0.01, "dive gate at -18 m")
	for g in c.gates:
		_check(g.width >= 15.0 and g.width <= 23.0, "gate width plausible (gate %d)" % g.index)
		if g.submerged:
			_check(g.top_y() < -5.0 and g.bottom_y() > -30.0, "submerged gate opening is underwater")
		else:
			_check(g.bottom_y() <= -1.5, "surface gate opening tolerates wave troughs (gate %d)" % g.index)
			_check(g.top_y() >= 7.0, "surface gate opening is at least 7 m high (gate %d)" % g.index)
	_check(c.obstacles.size() == 2, "two Riffkämme")
	if c.obstacles.size() == 2:
		_check(absf(c.obstacles[0].height - 5.0) < 0.01, "Riffkamm I is 5.0 m high")
		_check(absf(c.obstacles[1].height - 5.6) < 0.01, "Riffkamm II is 5.6 m high")
		for o in c.obstacles:
			_check(o.total_width() >= 2.0 * c.CORRIDOR_WIDTH, "ridge spans the whole racing corridor")
			_check(absf(c.lateral_offset(o.position, o.s)) < 0.05, "ridge is centred on the course")
			_check(c.delta_s(c.gates[6 if o.index == 0 else 9].s, o.s) > 80.0, "ridge has a long approach after its gate")
	_check(c.currents.size() == 3, "three tide currents")
	for cur in c.currents:
		_check(cur.s_end > cur.s_start and cur.half_width > 2.0, "current lane valid")
	_check(c.depth_rings.size() == 3, "three depth rings")
	var depths: Array = []
	for ring in c.depth_rings:
		depths.append(ring.depth_m)
		_check(ring.position.distance_to(Vector3(c.DEEP_EYE_CENTER.x, -ring.depth_m, c.DEEP_EYE_CENTER.y)) < 0.01, "ring sits over the Tiefenauge")
	_check(depths == [35.0, 65.0, 96.0], "rings at -35, -65, -96 m")
	_check(c.DEPTH_LIMIT == 100.0, "depth limit 100 m")
	# Closed, smooth centerline; sampling and offsets round-trip.
	_check(c.point_at(0.0).distance_to(c.point_at(c.total_length)) < 0.05, "centerline closes")
	for s in [0.0, 123.4, 500.0, 777.7, 1154.0, 1500.0, 1860.0]:
		var p: Vector3 = c.point_at(s, 0.0)
		var s_back: float = c.nearest_s(p)
		_check(absf(wrapf(s_back - s, -c.total_length * 0.5, c.total_length * 0.5)) < 2.2, "nearest_s round trip at %.1f (got %.1f)" % [s, s_back])
		var p_lat: Vector3 = c.point_at(s, 6.5)
		_check(absf(c.lateral_offset(p_lat) - 6.5) < 0.15, "lateral offset round trip at %.1f" % s)
	var fwd: Vector3 = c.sample_forward(100.0)
	_check(absf(fwd.length() - 1.0) < 0.001 and absf(fwd.y) < 0.001, "tangent is a horizontal unit vector")
	_check(c.distance_to_centerline(Vector3(c.DEEP_EYE_CENTER.x, 0, c.DEEP_EYE_CENTER.y)) < 45.0, "Tiefenauge is within the free-roam corridor")

func _test_wave_sync() -> void:
	_group("Wave field and shader constants")
	var w := WaveField.new()
	var finite := true
	var max_h := 0.0
	for i in 40:
		var x: float = -120.0 + float(i) * 6.1
		for j in 20:
			var z: float = -90.0 + float(j) * 9.3
			var t: float = float(i + j) * 0.37
			var h: float = w.height(x, z, t)
			if is_nan(h) or is_inf(h):
				finite = false
			max_h = maxf(max_h, absf(h))
			var n: Vector3 = w.normal(x, z, t)
			if is_nan(n.x) or absf(n.length() - 1.0) > 0.01:
				finite = false
	_check(finite, "heights and normals are finite")
	_check(max_h > 0.15 and max_h < 0.6, "wave amplitude stays gentle (max %.3f)" % max_h)
	var h0: float = w.height(10.0, -20.0, 5.0)
	var h1: float = w.height(10.0, -20.0, 5.001)
	_check(absf(h1 - h0) < 0.01, "wave height is continuous in time")
	# Constants in the shader include must mirror the CPU field.
	var inc: String = FileAccess.get_file_as_string("res://src/water/water_waves.gdshaderinc")
	for token in ["0.8645", "0.5026", "0.14960", "1.2114", "0.220", "0.3489", "0.9371", "0.23271", "1.5109", "0.130", "0.5524", "0.8336", "0.36960", "1.9041", "0.070", "0.9207", "0.3903", "0.66139", "2.5472", "0.035"]:
		_check(inc.find(token) >= 0, "wave shader include contains constant " + token)

func _test_savedata() -> void:
	_group("Records and depth save")
	var path := "user://test_records_%d.cfg" % Time.get_ticks_usec()
	DirAccess.remove_absolute(ProjectSettings.globalize_path(path))
	var rec := SaveData.new(path)
	_check(not rec.has_best_time(), "new record book starts empty")
	_check(rec.best_depth_m == 0.0, "new depth record starts at 0")
	var r1 := {"total_ms": 200000, "best_lap_ms": 66000, "medal": "silver", "top_depth_m": 30.0}
	var f1: Dictionary = rec.submit_race(r1)
	_check(bool(f1.get("new_best_total")) and bool(f1.get("first_clear")), "first race sets best time and first clear")
	_check(bool(f1.get("new_best_lap")) and bool(f1.get("new_depth")), "first race sets lap and depth records")
	_check(rec.best_total_ms == 200000 and rec.best_medal == "silver", "race result stored")
	var rec2 := SaveData.new(path)
	_check(rec2.best_total_ms == 200000 and rec2.best_lap_ms == 66000 and rec2.best_medal == "silver" and absf(rec2.best_depth_m - 30.0) < 0.01, "records persist across reload")
	var f2: Dictionary = rec2.submit_race({"total_ms": 210000, "best_lap_ms": 70000, "medal": "bronze", "top_depth_m": 20.0})
	_check(not bool(f2.get("new_best_total")) and not bool(f2.get("new_best_lap")), "slower race does not overwrite records")
	_check(rec2.best_medal == "silver", "worse medal does not downgrade best medal")
	var f3: Dictionary = rec2.submit_race({"total_ms": 150000, "best_lap_ms": 50000, "medal": "gold", "top_depth_m": 100.5})
	_check(bool(f3.get("new_best_total")) and bool(f3.get("new_best_lap")) and bool(f3.get("new_depth")), "faster race updates all records")
	_check(absf(rec2.best_depth_m - 100.0) < 0.001, "depth record clamped to 100 m")
	_check(rec2.best_medal == "gold", "medal upgraded to gold")
	_check(not rec2.update_depth(94.0), "shallower dive does not overwrite depth record")
	# Version mismatch resets records.
	var cfg := ConfigFile.new()
	cfg.set_value("lir_course", "version", 999)
	cfg.set_value("lir_course", "best_total_ms", 5)
	cfg.save(path)
	var rec3 := SaveData.new(path)
	_check(not rec3.has_best_time() and rec3.best_depth_m == 0.0, "outdated record version resets records")
	var missing := SaveData.new("user://does_not_exist_%d.cfg" % Time.get_ticks_usec())
	_check(not missing.has_best_time(), "missing record file falls back to defaults")
	DirAccess.remove_absolute(ProjectSettings.globalize_path(path))

func _test_quality() -> void:
	_group("Quality presets")
	_check(Quality.ORDER == ["low", "medium", "high"], "quality order")
	_check(Quality.level("high") == 2 and Quality.level("ultra") == 2, "quality level lookup")
	_check(float(Quality.preset("high").reflection_scale) > float(Quality.preset("medium").reflection_scale), "reflections scale down with quality")
	_check(float(Quality.preset("low").render_scale) < 1.0, "low quality uses render scaling")
	_check(not bool(Quality.preset("low").volumetric), "volumetric fog off on low")
	_check(bool(Quality.preset("high").ssao), "SSAO on for high")
	_check(str(Quality.preset("medium").label) == "Mittel", "German quality labels")

# ---------------------------------------------------------------------------
# Boat physics
# ---------------------------------------------------------------------------

func _new_boat(inp: BoatInput) -> Boat:
	var b := Boat.new()
	b.auto_visual = false
	b.controller = inp
	b.is_frozen = false
	get_root().add_child(b)
	b.request_placement(Transform3D(Basis.IDENTITY, Vector3(0, 0, 0)), Boat.Mode.SURFACE, 20.0)
	await _frames(3)
	return b

func _test_boat_surface_boost_drift() -> void:
	_group("Boat: surface, steering, boost, drift")
	var inp := ScriptedInput.new()
	var boat: Boat = await _new_boat(inp)
	await _frames(45)
	_check(not is_nan(boat.global_position.y), "idle height is finite")
	_check(boat.mode == Boat.Mode.SURFACE, "boat rests on the surface")
	_check(absf(boat.global_position.y) < 0.7, "boat follows waves around y=0")
	_check(absf(boat.pitch) < 0.2 and absf(boat.roll) < 0.2, "boat idles upright")
	_check(boat.speed_ms < 0.5, "boat does not drift away at idle")
	inp.throttle = 1.0
	await _frames(170)
	_check(boat.mode == Boat.Mode.SURFACE, "throttle stays on the surface")
	_check(boat.speed_ms > 28.0, "reaches cruise speed (%.1f m/s)" % boat.speed_ms)
	_check(boat.flow == 20.0, "throttle alone does not change Flow")
	# Steering: positive input turns to starboard (yaw decreases in Godot).
	var yaw0: float = boat.yaw
	inp.steer = 1.0
	await _frames(36)
	inp.steer = 0.0
	var yaw_delta: float = wrapf(boat.yaw - yaw0, -PI, PI)
	_check(yaw_delta < -0.2, "steering right turns the boat (%.2f rad)" % yaw_delta)
	# Drift charges Flow.
	boat.request_placement(Transform3D(Basis.IDENTITY, Vector3(0, 0, 0)), Boat.Mode.SURFACE, 5.0)
	await _frames(3)
	inp.throttle = 1.0
	await _frames(150)
	var flow_before_drift: float = boat.flow
	inp.steer = 0.8
	inp.drift = true
	await _frames(45)
	var drifted: bool = boat.drifting
	inp.drift = false
	inp.steer = 0.0
	await _frames(12)
	_check(drifted, "drift engages at speed with steering")
	_check(boat.flow > flow_before_drift + 1.0, "drifting charges Flow (%.1f -> %.1f)" % [flow_before_drift, boat.flow])
	# Boost accelerates beyond cruise speed and consumes Flow.
	boat.request_placement(Transform3D(Basis.IDENTITY, Vector3(0, 0, 0)), Boat.Mode.SURFACE, 60.0)
	await _frames(3)
	inp.throttle = 1.0
	await _frames(150)
	var cruise: float = boat.speed_ms
	var flow_before_boost: float = boat.flow
	inp.boost = true
	var saw_boost := false
	for i in 75:
		await physics_frame
		if boat.boost_active:
			saw_boost = true
	_check(saw_boost, "boost activates with sufficient Flow")
	_check(boat.speed_ms > cruise + 3.0, "boost exceeds cruise speed (%.1f -> %.1f)" % [cruise, boat.speed_ms])
	_check(boat.flow < flow_before_boost - 8.0, "boost consumes Flow (%.1f -> %.1f)" % [flow_before_boost, boat.flow])
	inp.boost = false
	await _frames(10)
	_check(not boat.boost_active, "releasing boost ends it")
	# Reverse and braking sanity.
	inp.throttle = -1.0
	await _frames(240)
	_check(boat.speed_ms < 2.0 or boat.forward_speed < -0.5, "brake/reverse slows the boat (%.1f m/s)" % boat.speed_ms)
	boat.queue_free()
	await _frames(2)

func _test_boat_jump_air() -> void:
	_group("Boat: Q dive, buoyant ascent, breach jump, ballistic air")
	var inp := ScriptedInput.new()
	inp.throttle = 1.0
	var boat: Boat = await _new_boat(inp)
	await _frames(150)
	inp.dive = true
	var submerged := false
	for i in 80:
		await physics_frame
		if boat.mode == Boat.Mode.SUBMERGED:
			submerged = true
			break
	_check(submerged, "holding Q at speed submerges the boat")
	await _frames(25)
	var depth_held: float = boat.depth_m
	await _frames(25)
	_check(boat.depth_m > depth_held + 0.3, "holding Q keeps pushing the boat deeper (%.1f -> %.1f m)" % [depth_held, boat.depth_m])
	_check(boat.vertical_speed < -0.5, "Q keeps downward speed while held")
	var depth_at_release: float = boat.depth_m
	inp.dive = false
	var released_rise := false
	for i in 65:
		await physics_frame
		if boat.vertical_speed > 1.0:
			released_rise = true
	_check(released_rise, "releasing Q starts the automatic buoyant ascent")
	_check(boat.depth_m < depth_at_release, "after release the boat rises without any climb input")
	var saw_air := false
	var breach_vy := 0.0
	var speed_at_breach := 0.0
	var peak_altitude := 0.0
	var flow_at_breach := 0.0
	var last_air_speed := 0.0
	var flow_at_landing := 0.0
	var boosted_in_air := false
	var landed := false
	for i in 420:
		await physics_frame
		if boat.mode == Boat.Mode.AIR:
			if not saw_air:
				saw_air = true
				breach_vy = boat.vertical_speed
				speed_at_breach = boat.speed_ms
				flow_at_breach = boat.flow
				inp.boost = true
			peak_altitude = maxf(peak_altitude, boat.altitude_m)
			last_air_speed = boat.speed_ms
			if boat.boost_active:
				boosted_in_air = true
		elif saw_air:
			landed = true
			flow_at_landing = boat.flow
			break
	_check(saw_air, "releasing Q under water makes the boat breach out")
	_check(breach_vy > 8.0, "breach has strong upward momentum (%.1f m/s)" % breach_vy)
	_check(peak_altitude > 4.5, "breach jump reaches useful height (%.1f m)" % peak_altitude)
	_check(landed, "boat lands back on the water")
	_check(last_air_speed <= speed_at_breach + 0.6, "no water-jet thrust in the air (%.1f -> %.1f)" % [speed_at_breach, last_air_speed])
	_check(not boosted_in_air, "boost is inactive while airborne")
	_check(flow_at_landing >= flow_at_breach - 21.0, "air time does not drain Flow")
	inp.boost = false
	inp.throttle = 0.0
	boat.queue_free()
	await _frames(2)


# ---------------------------------------------------------------------------
# Race logic
# ---------------------------------------------------------------------------

func _on_gate(gate_index: int, _gain: float, _lap: int) -> void:
	_gate_events.append(gate_index)

func _on_lap(lap_number: int, _lap_ms: int, _best_ms: int) -> void:
	_lap_events.append(lap_number)

func _on_finish(result: Dictionary) -> void:
	_race_result = result

func _on_respawn(reason: String) -> void:
	_respawn_events.append(reason)

func _test_race_logic() -> void:
	_group("Race logic: gate order, laps, finish, respawn")
	_gate_events.clear()
	_lap_events.clear()
	_race_result = {}
	_respawn_events.clear()
	var course := CourseLayout.new()
	var boat := Boat.new()
	boat.auto_visual = false
	boat.is_frozen = true
	get_root().add_child(boat)
	boat.request_placement(Transform3D(Basis.looking_at(course.sample_forward(course.start_s()), Vector3.UP), course.point_at(course.start_s())), Boat.Mode.SURFACE, 20.0, true)
	await _frames(4)
	var race := RaceDirector.new()
	get_root().add_child(race)
	race.setup(course, boat, null)
	race.gate_passed.connect(_on_gate)
	race.lap_completed.connect(_on_lap)
	race.race_finished.connect(_on_finish)
	race.respawned.connect(_on_respawn)
	race.begin_race(3)
	await _frames(2)
	# Wrong gate first: must be ignored.
	race.gate_cooldown = 0.0
	race.simulate_gate_crossing(2)
	await _frames(2)
	_check(_gate_events.is_empty(), "out-of-order gate is ignored")
	_check(race.next_gate_index == 1, "next gate stays 1 after wrong crossing")
	for lap_i in 3:
		for gi in range(1, 10):
			race.gate_cooldown = 0.0
			race.simulate_gate_crossing(gi)
			await _frames(2)
			_check(_gate_events.size() == lap_i * 10 + gi, "gate %d counted on lap %d" % [gi, lap_i + 1])
		_check(race.next_gate_index == 0, "finish gate is next after gate 9")
		race.gate_cooldown = 0.0
		race.simulate_gate_crossing(0)
		await _frames(3)
		if lap_i < 2:
			_check(_lap_events.size() == lap_i + 1, "lap %d completed" % (lap_i + 1))
			_check(race.lap == lap_i + 2, "lap counter increments")
			_check(race.next_gate_index == 1, "next gate resets to 1 after a lap")
		# Wrong gate on the next lap should again be ignored at least once.
	_check(_lap_events == [1, 2], "two intermediate lap completions")
	_check(not _race_result.is_empty(), "race finishes after three laps")
	if not _race_result.is_empty():
		_check(bool(_race_result.get("valid", false)), "result is valid")
		_check(int(_race_result.get("total_laps", 0)) == 3, "result covers three laps")
		var laps: Array = _race_result.get("lap_times_ms", [])
		_check(laps.size() == 3, "three lap times recorded")
		_check(int(_race_result.get("best_lap_ms", 0)) > 0, "best lap is set")
		_check(str(_race_result.get("medal", "")) in ["bronze", "silver", "gold"], "medal assigned")
		_check(int(_race_result.get("top_depth_m", -1.0)) >= 0.0, "top depth included")
	_check(not race.active, "race director stops after finish")
	_check(race.best_lap_ms > 0, "best lap retained")
	# New race: invalid crossing height / lateral must be ignored; respawn logic with world null still works.
	race.begin_race(3)
	await _frames(2)
	race.gate_cooldown = 0.0
	# Gate 1 with boat far outside its lateral opening:
	var g1: GateSpec = course.gates[1]
	var far_side: Vector3 = g1.position + g1.right * (g1.width * 0.5 + 6.0)
	race._prev_pos = far_side - g1.forward * 1.0
	boat.global_position = far_side + g1.forward * 1.0
	await _frames(2)
	_check(_gate_events.size() == 30, "crossing outside the gate width is ignored")
	_check(race.next_gate_index == 1, "next gate remains 1 after a miss")
	# Pass gate 1 validly, then respawn at the last gate with Flow reset and a gate cooldown.
	race.gate_cooldown = 0.0
	race.simulate_gate_crossing(1)
	await _frames(2)
	boat.flow = 70.0
	_respawn_events.clear()
	race.request_respawn("manual")
	await _frames(4)
	var gp: GateSpec = course.gates[1]
	var expected_s: float = course.wrap_s(gp.s + 6.0)
	var expected_pos: Vector3 = course.point_at(expected_s)
	_check(_respawn_events == ["manual"], "respawn signal emitted")
	_check(Vector2(boat.global_position.x - expected_pos.x, boat.global_position.z - expected_pos.z).length() < 1.5, "respawn places the boat just after the last gate")
	_check(boat.flow < 1.0, "respawn resets Flow")
	_check(race.gate_cooldown > 0.5, "respawn applies a gate cooldown")
	_check(race.next_gate_index == 2, "respawn keeps the next gate")
	# Free ride: any gate grants Flow, no laps or finish.
	race.begin_free_ride()
	await _frames(2)
	var flow_before: float = boat.flow
	race.gate_cooldowns_free[3] = 0.0
	race.simulate_gate_crossing(3)
	await _frames(2)
	_check(race.next_gate_index == -1, "free ride has no next gate")
	_check(boat.flow > flow_before + 5.0, "free ride gate grants Flow")
	_check(_lap_events.size() == 2, "free ride never completes laps")
	race.stop()
	race.queue_free()
	boat.queue_free()
	await _frames(2)

# ---------------------------------------------------------------------------
# World integration and 100 m dive
# ---------------------------------------------------------------------------

func _test_world_and_deep_dive() -> void:
	_group("World assets and 100 m dive")
	var world := World.new()
	get_root().add_child(world)
	await process_frame
	await process_frame
	var binder: MaterialBinder = MaterialBinder.get_shared()
	_check(binder.unmapped_names.is_empty(), "all imported materials are mapped (unmapped: %s)" % str(binder.unmapped_names))
	_check(binder.missing_textures.is_empty(), "all generated textures loaded (missing: %s)" % str(binder.missing_textures))
	var missing_assets: Array[String] = []
	for w in world.builder.warnings:
		if str(w).ends_with(".glb") or str(w).contains("collision"):
			missing_assets.append(str(w))
	_check(missing_assets.is_empty(), "no gameplay assets missing (missing: %s)" % str(missing_assets))
	_check(world.builder.gate_arches.size() == 10, "ten gate arches built")
	_check(world.builder.depth_ring_nodes.size() == 3, "three depth rings built")
	_check(world.sky_loaded_from_blender, "Blender HDR sky loaded")
	_check(world.builder.collision_root.get_child_count() > 20, "static collisions built (%d)" % world.builder.collision_root.get_child_count())
	# Dive straight down through the Tiefenauge.
	var deep: Vector2 = CourseLayout.DEEP_EYE_CENTER
	var inp := ScriptedInput.new()
	inp.dive = true
	inp.throttle = 0.0
	var boat := Boat.new()
	boat.auto_visual = false
	boat.controller = inp
	boat.is_frozen = false
	world.add_child(boat)
	boat.request_placement(Transform3D(Basis.IDENTITY, Vector3(deep.x, -2.5, deep.y)), Boat.Mode.SUBMERGED, 60.0, false)
	await _frames(4)
	var race := RaceDirector.new()
	get_root().add_child(race)
	race.setup(world.course, boat, world)
	race.begin_free_ride()
	await _frames(2)
	var deepest_y := 0.0
	var all_rings_at := -1.0
	for i in 900:
		await physics_frame
		deepest_y = minf(deepest_y, boat.global_position.y)
		var all_collected := true
		for c in race.rings_collected:
			if not c:
				all_collected = false
		if all_collected and all_rings_at < 0.0:
			all_rings_at = boat.depth_m
		if all_collected and boat.depth_m >= 99.6:
			break
	_check(race.rings_collected.size() == 3 and race.rings_collected[0] and race.rings_collected[1] and race.rings_collected[2], "all three Tiefenringe collected on the way down")
	_check(all_rings_at > 90.0, "deepest ring collected near -96 m (at %.1f m)" % all_rings_at)
	# Keep pushing down to prove the 100 m depth limit.
	for i in 240:
		await physics_frame
		deepest_y = minf(deepest_y, boat.global_position.y)
	_check(boat.mode == Boat.Mode.SUBMERGED, "still submerged at the depth limit")
	_check(boat.max_depth_reached >= 99.4 and boat.max_depth_reached <= 100.4, "max depth reaches 100 m but not beyond (%.2f m)" % boat.max_depth_reached)
	_check(deepest_y >= -100.7, "hard floor keeps the boat at or above -100 m (%.2f)" % deepest_y)
	_check(boat.depth_m >= 99.0, "HUD depth reaches 100 m at the limit")
	# Release Q at the 100 m limit: buoyancy must carry the boat all the way out.
	inp.dive = false
	inp.throttle = 0.0
	var surfaced := false
	var breached := false
	for i in 600:
		await physics_frame
		if boat.mode == Boat.Mode.AIR:
			breached = true
		if boat.mode == Boat.Mode.SURFACE or boat.mode == Boat.Mode.AIR:
			surfaced = true
			break
	_check(surfaced, "releasing Q lets the boat ascend from 100 m back to the surface")
	_check(breached, "releasing Q at 100 m produces a breach jump")
	_check(boat.max_depth_reached >= 99.4, "depth record retained during ascent")
	race.stop()
	race.queue_free()
	boat.queue_free()
	await _frames(2)
	world.queue_free()
	await process_frame
	await process_frame
