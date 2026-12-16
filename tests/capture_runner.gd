extends Node
## Debug capture runner for visual QA. Invoked with:
##   godot --path . --resolution 1920x1080 -- --capture=core
## Saves PNGs into artifacts/screenshots and exits when done.

var d: GameDirector
var _out_dir: String = ""
var _shot_names: Array[String] = []
var _flow_fail: int = 0

func run(director_ref: GameDirector, suite: String) -> void:
	d = director_ref
	process_mode = Node.PROCESS_MODE_ALWAYS
	_out_dir = ProjectSettings.globalize_path(str(d.debug_flags.get("shots_dir", "res://artifacts/screenshots/")))
	DirAccess.make_dir_recursive_absolute(_out_dir)
	await _wait(1.4)
	if suite == "flow":
		await _run_flow()
		print("[CAPTURE] flow done failures=%d shots=%s" % [_flow_fail, str(_shot_names)])
		await _wait(0.25)
		get_tree().quit(1 if _flow_fail > 0 else 0)
		return
	if suite == "jitter":
		await _run_jitter()
		await _wait(0.25)
		get_tree().quit(0)
		return
	d._transitioning = true
	if d.fx != null and d.fx.has_method("clear"):
		d.fx.clear()
		d.fx.set_process(false)
	Input.set_mouse_mode(Input.MOUSE_MODE_HIDDEN)
	match suite:
		"title":
			await _capture("title")
		"aspect", "aspects":
			await _run_aspect()
		"core", "all", "":
			await _run_core()
		"landmarks":
			await _run_landmarks()
		"quick":
			await _capture("title")
			await _stage_race_start()
			await _capture("race_start")
		"spot":
			await _run_spot()
		_:
			await _run_core()
	print("[CAPTURE] done suite=%s shots=%s" % [suite, str(_shot_names)])
	await _wait(0.25)
	get_tree().quit()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

func _wait(seconds: float) -> void:
	await get_tree().create_timer(seconds).timeout

func _frames(count: int) -> void:
	for i in count:
		await get_tree().process_frame

func _physics_frames(count: int) -> void:
	for i in count:
		await get_tree().physics_frame

func _capture(shot_name: String, prefix: String = "") -> void:
	await _frames(2)
	await RenderingServer.frame_post_draw
	var img: Image = get_viewport().get_texture().get_image()
	var fname: String = shot_name + ".png"
	if prefix != "":
		fname = prefix + "_" + fname
	var err: int = img.save_png(_out_dir.path_join(fname))
	_shot_names.append(fname)
	print("[CAPTURE] saved %s %s err=%d" % [fname, str(img.get_size()), err])

func _window_prefix() -> String:
	var ws: Vector2i = DisplayServer.window_get_size()
	return "%dx%d" % [ws.x, ws.y]

func _pose_xf(xf: Transform3D, mode: int, flow_value: float = 55.0, snap_wave: bool = true, freeze: bool = false, mock_speed: float = -1.0) -> void:
	var b: Boat = d.boat
	b.freeze = false
	b.controller = null
	b.is_frozen = true
	b.current_push = 0.0
	d.race.stop()
	b.request_placement(xf, mode, flow_value, snap_wave)
	await _physics_frames(2)
	b.linear_velocity = Vector3.ZERO
	b.angular_velocity = Vector3.ZERO
	b.current_push = 0.0
	if freeze or mode == Boat.Mode.AIR:
		b.freeze = true
	if mock_speed >= 0.0:
		b.speed_ms = mock_speed
		b.forward_speed = mock_speed

func _pose_course(s: float, lateral: float = 0.0, mode: int = Boat.Mode.SURFACE, height: float = 0.0, flow_value: float = 55.0, snap_wave: bool = true, freeze: bool = false, mock_speed: float = -1.0, yaw_offset_deg: float = 0.0) -> void:
	var c: CourseLayout = d.world.course
	var xf: Transform3D = c.transform_at(s, lateral, 0.0)
	if not is_equal_approx(yaw_offset_deg, 0.0):
		xf.basis = xf.basis.rotated(Vector3.UP, deg_to_rad(yaw_offset_deg))
	xf.origin.y = height
	await _pose_xf(xf, mode, flow_value, snap_wave, freeze, mock_speed)

func _pose_world(pos: Vector3, yaw: float, mode: int, flow_value: float = 80.0, freeze: bool = false, mock_speed: float = -1.0) -> void:
	var xf := Transform3D(Basis(Vector3.UP, yaw), pos)
	await _pose_xf(xf, mode, flow_value, false, freeze, mock_speed)

func _set_race_info(mode: String, next_gate: int, lap: int, elapsed_ms: int, best_lap_ms: int = 0, flow_value: float = -1.0) -> void:
	var r: RaceDirector = d.race
	r.mode = mode
	r.active = false
	r.timing = false
	r.finished = false
	r.next_gate_index = next_gate
	r.elapsed_ms_f = float(elapsed_ms)
	r.lap_start_ms_f = 0.0
	r.total_laps = 3
	r.lap = lap
	r.best_lap_ms = best_lap_ms
	r.off_course_time = 0.0
	r.off_course_active = false
	if flow_value >= 0.0:
		d.boat.flow = flow_value
	if mode == RaceDirector.MODE_RACE:
		d.world.set_gate_states(next_gate, true, false, false)
	else:
		d.world.set_gate_states(-1, false, true, false)

func _show_hud(free_mode: bool) -> void:
	d.ui.prepare_run_ui(free_mode)
	d.ui.hud.set_free_mode(free_mode)
	d.ui.hud.set_gameplay_visible(true)
	d.ui.hud.visible = true
	d.ui.hud.clear_toasts()
	if d.fade != null:
		d.fade.snap(0.0)

func _hide_hud() -> void:
	d.ui.hud.visible = false

func _cam_follow() -> void:
	d.camera_rig.snap_follow()

func _cam_shot(pos: Vector3, look_at: Vector3, fov: float = 62.0) -> void:
	d.camera_rig.set_shot(pos, look_at, fov)

func _unpause_and_hide() -> void:
	get_tree().paused = false
	d.ui.hide_all()
	d.ui.hud.visible = false

# ---------------------------------------------------------------------------
# Suites
# ---------------------------------------------------------------------------

func _stage_race_start() -> void:
	d.ui.hide_all()
	d.boat.freeze = false
	await _pose_course(8.0, 0.0, Boat.Mode.SURFACE, 0.0, 54.0, true, true, 33.8)
	_set_race_info(RaceDirector.MODE_RACE, 1, 1, 7300, 0, 54.0)
	_show_hud(false)
	_cam_follow()
	await _wait(0.5)

func _run_core() -> void:
	# 1. Title diorama.
	await _capture("title")

	# 2. Start with race HUD.
	await _stage_race_start()
	await _capture("race_start")

	# 3. Knochenbogen scenic shot (no HUD).
	d.ui.hide_all()
	var g1: GateSpec = d.world.course.gates[1]
	await _pose_course(g1.s - 27.0, 0.0, Boat.Mode.SURFACE, 0.0, 54.0, true, true, 32.0)
	_set_race_info(RaceDirector.MODE_RACE, 1, 1, 15200, 60100, 54.0)
	_cam_shot(d.world.course.point_at(g1.s - 45.0, -4.0, 4.2), d.world.course.point_at(g1.s - 6.0, 0.0, 9.5), 64.0)
	await _wait(0.5)
	await _capture("knochenbogen")

	# 4. Rosenstacheln (follow view through the slalom, HUD hidden).
	d.ui.hide_all()
	await _pose_course(404.0, 0.0, Boat.Mode.SURFACE, 0.0, 58.0, true, true, 31.0)
	_set_race_info(RaceDirector.MODE_RACE, 2, 1, 24600, 60100, 58.0)
	_cam_follow()
	await _wait(0.45)
	await _capture("rosenstacheln")

	# 5. Mid-air over the first Riffkamm, with HUD.
	d.ui.hide_all()
	var wall: ObstacleSpec = d.world.course.obstacles[0]
	await _pose_course(wall.s + 2.0, 0.0, Boat.Mode.AIR, 8.35, 66.0, false, true, 27.4)
	_set_race_info(RaceDirector.MODE_RACE, 7, 1, 64200, 60100, 66.0)
	_show_hud(false)
	_cam_follow()
	await _wait(0.5)
	await _capture("sprung_riffkamm")

	# 6. Underwater gate at the Tauchschwelle, with HUD.
	d.ui.hide_all()
	var g4: GateSpec = d.world.course.gates[4]
	await _pose_course(g4.s - 19.0, 0.0, Boat.Mode.SUBMERGED, g4.center_y, 63.0, false, true, 26.5)
	_set_race_info(RaceDirector.MODE_RACE, 4, 1, 42700, 60100, 63.0)
	_show_hud(false)
	_cam_follow()
	await _wait(1.35)
	await _capture("tauchschwelle_unterwasser")

	# 7. Tauchschwelle from above (no HUD).
	d.ui.hide_all()
	await _pose_course(g4.s - 46.0, 0.0, Boat.Mode.SURFACE, 0.0, 62.0, true, true, 32.0)
	_set_race_info(RaceDirector.MODE_RACE, 4, 1, 37300, 60100, 62.0)
	_cam_shot(d.world.course.point_at(g4.s - 82.0, -12.0, 8.5), d.world.course.point_at(g4.s - 4.0, 0.0, 2.0), 66.0)
	await _wait(0.5)
	await _capture("tauchschwelle")

	# 8. Tiefenauge at about 96 m, free ride (no HUD).
	d.ui.hide_all()
	var deep_center: Vector2 = CourseLayout.DEEP_EYE_CENTER
	var deep_xf := Transform3D(Basis(Vector3.UP, deg_to_rad(8.0)), Vector3(deep_center.x, -96.2, deep_center.y))
	await _pose_xf(deep_xf, Boat.Mode.SUBMERGED, 88.0, false, true, 18.0)
	d.race.reset_rings()
	_set_race_info(RaceDirector.MODE_FREE, -1, 0, 0, 0, 88.0)
	d.race.rings_collected = [true, true, false]
	d.world.set_ring_collected(0, true)
	d.world.set_ring_collected(1, true)
	d.world.set_ring_collected(2, false)
	_cam_shot(Vector3(deep_center.x + 9.5, -92.2, deep_center.y + 11.5), Vector3(deep_center.x, -99.0, deep_center.y - 0.6), 70.0)
	await _wait(1.6)
	await _capture("tiefenauge")

	# 9. Pause overlay on a live race backdrop.
	await _pose_course(d.world.course.gates[5].s - 26.0, 0.0, Boat.Mode.SURFACE, 0.0, 61.0, true, true, 31.5)
	_set_race_info(RaceDirector.MODE_RACE, 5, 2, 94100, 60100, 61.0)
	_show_hud(false)
	_cam_follow()
	await _wait(0.5)
	await _capture("hud_rennen")
	get_tree().paused = true
	d.ui.show_pause()
	await _frames(8)
	await _capture("pause")

	# 10. Settings opened from pause.
	d.ui.hide_pause()
	d.ui.open_settings("pause")
	await _frames(8)
	await _capture("einstellungen")
	d.ui.settings_menu._request_close()
	await _frames(4)
	d.ui.hide_pause()
	get_tree().paused = false
	d.ui.hide_all()

	# 11. Results overlay.
	await _pose_course(10.0, 0.0, Boat.Mode.SURFACE, 0.0, 40.0, true, true, 28.0)
	d.world.set_gate_states(-1, false, false, true)
	d.race.next_gate_index = -1
	d.race.mode = RaceDirector.MODE_RACE
	d.race.lap = 3
	d.race.elapsed_ms_f = 160900.0
	d.race.best_lap_ms = 53300
	d.ui.hide_all()
	d.camera_rig.enter_results()
	var fake_result := {
		"valid": true, "total_ms": 160900, "lap_times_ms": [54200, 53400, 53300],
		"best_lap_ms": 53300, "medal": "gold", "total_laps": 3, "top_depth_m": 96.4,
	}
	var fake_flags := {
		"first_clear": false, "new_best_total": true, "new_best_lap": true,
		"new_depth": true, "medal_upgraded": false,
	}
	d.ui.show_results(fake_result, fake_flags, d.save_data)
	await _wait(1.3)
	await _capture("ergebnis")

func _run_spot() -> void:
	# Mid-air over Riffkamm I (facing the low sun).
	d.ui.hide_all()
	var wall: ObstacleSpec = d.world.course.obstacles[0]
	await _pose_course(wall.s + 2.0, 0.0, Boat.Mode.AIR, 8.35, 66.0, false, true, 27.4)
	_set_race_info(RaceDirector.MODE_RACE, 7, 1, 64200, 60100, 66.0)
	_show_hud(false)
	_cam_follow()
	await _wait(0.5)
	await _capture("sprung_riffkamm")
	# Underwater gate.
	d.ui.hide_all()
	var g4: GateSpec = d.world.course.gates[4]
	await _pose_course(g4.s - 19.0, 0.0, Boat.Mode.SUBMERGED, g4.center_y, 63.0, false, true, 26.5)
	_set_race_info(RaceDirector.MODE_RACE, 4, 1, 42700, 60100, 63.0)
	_show_hud(false)
	_cam_follow()
	await _wait(1.35)
	await _capture("tauchschwelle_unterwasser")
	# Deep eye.
	d.ui.hide_all()
	var deep_center: Vector2 = CourseLayout.DEEP_EYE_CENTER
	var deep_xf := Transform3D(Basis(Vector3.UP, deg_to_rad(8.0)), Vector3(deep_center.x, -96.2, deep_center.y))
	await _pose_xf(deep_xf, Boat.Mode.SUBMERGED, 88.0, false, true, 18.0)
	d.race.reset_rings()
	_set_race_info(RaceDirector.MODE_FREE, -1, 0, 0, 0, 88.0)
	d.race.rings_collected = [true, true, false]
	d.world.set_ring_collected(0, true)
	d.world.set_ring_collected(1, true)
	d.world.set_ring_collected(2, false)
	_cam_shot(Vector3(deep_center.x + 9.5, -92.2, deep_center.y + 11.5), Vector3(deep_center.x, -99.0, deep_center.y - 0.6), 70.0)
	await _wait(1.6)
	await _capture("tiefenauge")
	# Arch with closer camera.
	d.ui.hide_all()
	var g1: GateSpec = d.world.course.gates[1]
	await _pose_course(g1.s - 25.0, 0.0, Boat.Mode.SURFACE, 0.0, 54.0, true, true, 32.0)
	_set_race_info(RaceDirector.MODE_RACE, 1, 1, 15200, 60100, 54.0)
	_cam_shot(d.world.course.point_at(g1.s - 45.0, -4.0, 4.2), d.world.course.point_at(g1.s - 6.0, 0.0, 9.5), 64.0)
	await _wait(0.5)
	await _capture("knochenbogen")
	# Slalom chase view.
	await _pose_course(404.0, 0.0, Boat.Mode.SURFACE, 0.0, 58.0, true, true, 31.0)
	_set_race_info(RaceDirector.MODE_RACE, 2, 1, 24600, 60100, 58.0)
	_cam_follow()
	await _wait(0.45)
	await _capture("rosenstacheln")

# ---------------------------------------------------------------------------
# Real menu / flow test (no direct state manipulation except clearing the
# capture runner's quick-start flag). Buttons emit their real pressed signals.
# ---------------------------------------------------------------------------

func _flow_check(cond: bool, msg: String) -> void:
	if cond:
		print("[FLOW] ok   ", msg)
	else:
		_flow_fail += 1
		print("[FLOW] FAIL ", msg)

func _send_action(action: String) -> void:
	var ev := InputEventAction.new()
	ev.action = action
	ev.pressed = true
	Input.parse_input_event(ev)
	await get_tree().process_frame
	var ev_up := InputEventAction.new()
	ev_up.action = action
	ev_up.pressed = false
	Input.parse_input_event(ev_up)

func _wait_flow_state(states: Array, timeout: float, idle: bool = true) -> bool:
	var started: int = Time.get_ticks_msec()
	while float(Time.get_ticks_msec() - started) / 1000.0 < timeout:
		await get_tree().process_frame
		if d.state in states and (not idle or not d._transitioning):
			return true
	return false

func _run_flow() -> void:
	d.debug_flags.erase("quick_start")
	d.debug_flags.erase("skip_intro")
	_flow_check(d.state == GameDirector.State.TITLE and d.ui.title_screen.visible, "startup shows title")
	# 1) Start race via the real title button → intro → skip → countdown → racing.
	d.ui.title_screen.start_button.pressed.emit()
	_flow_check(await _wait_flow_state([GameDirector.State.INTRO], 3.0, false), "title button starts intro")
	await _wait(0.35)
	await _capture("flow_intro")
	await _send_action("ui_accept")
	_flow_check(await _wait_flow_state([GameDirector.State.COUNTDOWN], 4.5, false), "intro can be skipped into countdown")
	await _wait(0.25)
	await _capture("flow_countdown")
	_flow_check(await _wait_flow_state([GameDirector.State.RACING], 7.0, true), "countdown starts the race")
	await _wait(0.4)
	# 2) Pause with the real input action, resume with the real button.
	await _send_action("pause")
	await _wait(0.15)
	_flow_check(d.state == GameDirector.State.PAUSED and get_tree().paused and d.ui.is_pause_open(), "pause action opens pause")
	d.ui.pause_menu._resume_button.pressed.emit()
	await _wait(0.2)
	_flow_check(d.state == GameDirector.State.RACING and not get_tree().paused and not d.ui.is_pause_open(), "resume button returns to the race")
	# 3) Pause → settings → back; pause twice with the action; title button.
	await _send_action("pause")
	await _wait(0.15)
	d.ui.pause_menu._settings_button.pressed.emit()
	await _wait(0.35)
	_flow_check(d.ui.is_settings_open(), "settings opens from pause")
	d.ui.settings_menu._request_close()
	await _wait(0.3)
	_flow_check(not d.ui.is_settings_open() and d.ui.is_pause_open() and get_tree().paused, "closing settings returns to pause")
	await _send_action("pause")
	await _wait(0.2)
	_flow_check(d.state == GameDirector.State.RACING and not get_tree().paused, "pause action toggles back to racing")
	await _send_action("pause")
	await _wait(0.15)
	d.ui.pause_menu._title_button.pressed.emit()
	_flow_check(await _wait_flow_state([GameDirector.State.TITLE], 6.0, true), "pause button returns to title")
	await _wait(0.25)
	# 4) Free ride via the real title button, then pause → title.
	d.ui.title_screen.free_button.pressed.emit()
	_flow_check(await _wait_flow_state([GameDirector.State.FREEROAM], 6.0, true), "title button starts free ride")
	await _wait(0.3)
	_flow_check(d.race.mode == RaceDirector.MODE_FREE and d.boat.controller == d.player_input, "free ride is in free mode with player input")
	await _send_action("pause")
	await _wait(0.15)
	d.ui.pause_menu._title_button.pressed.emit()
	_flow_check(await _wait_flow_state([GameDirector.State.TITLE], 6.0, true), "free ride returns to title")
	await _wait(0.25)
	# 5) Settings from the title, and closing it restores the title.
	d.ui.title_screen.settings_button.pressed.emit()
	await _wait(0.3)
	_flow_check(d.ui.is_settings_open(), "title settings opens")
	d.ui.settings_menu._request_close()
	await _wait(0.3)
	_flow_check(not d.ui.is_settings_open() and d.ui.title_screen.visible and d.state == GameDirector.State.TITLE, "closing title settings restores title")

# ---------------------------------------------------------------------------
# Jitter probe: records per-frame boat/camera positions during a real autopilot
# straight at full cruise speed. Used to diagnose high-frequency view jitter.
# ---------------------------------------------------------------------------

func _run_jitter() -> void:
	# Diagnostic: remove presentation caps to emulate high-refresh displays.
	DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	Engine.max_fps = 0
	# Optional override to amplify interpolation problems (e.g. AETHER_JITTER_TPS=30).
	var tps_env: String = OS.get_environment("AETHER_JITTER_TPS")
	if tps_env != "":
		Engine.physics_ticks_per_second = maxi(10, int(tps_env))
	d.debug_flags["quick_start"] = true
	d.debug_flags["no_pause"] = true
	d.autopilot_enabled = true
	d._do_start_race(true)
	var started: int = Time.get_ticks_msec()
	while (d.state != GameDirector.State.RACING or d._transitioning) and Time.get_ticks_msec() - started < 10000:
		await get_tree().process_frame
	await _wait(4.5)
	var rows: Array[String] = ["frame,time,dt,phys_frame,boat_x,boat_y,boat_z,interp_x,interp_y,interp_z,cam_x,cam_y,cam_z,screen_x,screen_y,gap_fwd,fwd_speed,speed_ms,yaw,pitch,roll"]
	var last_usec: int = Time.get_ticks_usec()
	var t0: float = Time.get_ticks_usec() / 1e6
	var n: int = 0
	var last_phys: int = Engine.get_physics_frames()
	while n < 300:
		# Sample after the frame has been rendered, so both the camera transform
		# (set in CameraRig._process) and get_global_transform_interpolated()
		# belong to the same rendered frame.
		await RenderingServer.frame_post_draw
		var now_usec: int = Time.get_ticks_usec()
		var dt: float = float(now_usec - last_usec) / 1e6
		last_usec = now_usec
		var b: Boat = d.boat
		var bp: Vector3 = b.global_position
		var itf: Transform3D = b.get_global_transform_interpolated()
		var ip: Vector3 = itf.origin
		var cp: Vector3 = d.camera_rig.camera.global_position
		var fwd: Vector3 = -itf.basis.z
		fwd.y = 0.0
		fwd = fwd.normalized()
		var rel: Vector3 = ip - cp
		var gap: float = rel.x * fwd.x + rel.z * fwd.z
		var scr: Vector2 = d.camera_rig.camera.unproject_position(ip + Vector3.UP * 0.5)
		var phys: int = Engine.get_physics_frames()
		rows.append("%d,%.6f,%.6f,%d,%.5f,%.5f,%.5f,%.5f,%.5f,%.5f,%.5f,%.5f,%.5f,%.2f,%.2f,%.5f,%.4f,%.4f,%.5f,%.5f,%.5f" % [n, now_usec / 1e6 - t0, dt, phys - last_phys, bp.x, bp.y, bp.z, ip.x, ip.y, ip.z, cp.x, cp.y, cp.z, scr.x, scr.y, gap, b.forward_speed, b.speed_ms, b.yaw, b.pitch, b.roll])
		last_phys = phys
		n += 1
	var abs_dir: String = ProjectSettings.globalize_path("res://artifacts/reports/")
	DirAccess.make_dir_recursive_absolute(abs_dir)
	var f := FileAccess.open(abs_dir.path_join("jitter_probe.csv"), FileAccess.WRITE)
	if f != null:
		f.store_string("\n".join(rows) + "\n")
		f.close()
	print("[JITTER] wrote %d frames; physics interpolation setting = %s; tps = %d" % [rows.size() - 1, str(ProjectSettings.get_setting("physics/common/physics_interpolation", false)), Engine.physics_ticks_per_second])

func _run_aspect() -> void:
	var prefix: String = "aspect_" + _window_prefix()
	await _capture("title", prefix)
	await _stage_race_start()
	await _capture("race_start", prefix)

func _run_landmarks() -> void:
	d.ui.hide_all()
	var c: CourseLayout = d.world.course
	var g1: GateSpec = c.gates[1]
	await _pose_course(g1.s - 27.0, 0.0, Boat.Mode.SURFACE, 0.0, 54.0, true, true, 32.0)
	d.world.set_gate_states(1, true, false, false)
	_cam_shot(c.point_at(g1.s - 45.0, -4.0, 4.2), c.point_at(g1.s - 6.0, 0.0, 9.5), 64.0)
	await _wait(0.5)
	await _capture("knochenbogen")
	await _pose_course(404.0, 0.0, Boat.Mode.SURFACE, 0.0, 58.0, true, true, 31.0)
	_cam_follow()
	await _wait(0.45)
	await _capture("rosenstacheln")
	var g4: GateSpec = c.gates[4]
	await _pose_course(g4.s - 46.0, 0.0, Boat.Mode.SURFACE, 0.0, 62.0, true, true, 32.0)
	_cam_shot(c.point_at(g4.s - 82.0, -12.0, 8.5), c.point_at(g4.s - 4.0, 0.0, 2.0), 66.0)
	await _wait(0.5)
	await _capture("tauchschwelle")
