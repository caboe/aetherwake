extends Node
class_name GameDirector
## AETHERWAKE orchestrator. Owns the world, boat, camera, race logic and UI,
## runs the game-state machine and wires audio feedback.

enum State { TITLE, INTRO, COUNTDOWN, RACING, PAUSED, RESULTS, FREEROAM }

const STATE_LABELS := ["TITLE", "INTRO", "COUNTDOWN", "RACING", "PAUSED", "RESULTS", "FREEROAM"]

var state: int = State.TITLE
var world: World
var boat: Boat
var camera_rig: CameraRig
var race: RaceDirector
var ui: UIRoot
var fade: FadeLayer
var fx: BoatFX
var save_data: SaveData
var player_input: PlayerInput
var autopilot_input: AutopilotInput
var debug_flags: Dictionary = {}
var autopilot_enabled: bool = false

var _transition_token: int = 0
var _transitioning: bool = false
var _finish_serial: int = 0
var _paused_from: int = -1
var _was_drifting: bool = false
var _last_result: Dictionary = {}
var _last_flags: Dictionary = {}
var _depth_save_timer: float = 0.0
var _debug_runner: Node = null
var _ready_complete: bool = false
var _progress_timer: float = 0.0
var _progress_last_gate: int = -99

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	_parse_cli()
	if debug_flags.has("benchmark"):
		autopilot_enabled = true
		debug_flags["quick_start"] = true
		debug_flags["no_pause"] = true
	if debug_flags.has("capture"):
		debug_flags["no_pause"] = true
		debug_flags["quick_start"] = true
	save_data = SaveData.new()
	player_input = PlayerInput.new()
	autopilot_input = AutopilotInput.new()
	autopilot_input.debug_log = bool(debug_flags.get("ap_debug", false))

	world = World.new()
	world.name = "World"
	add_child(world)
	camera_rig = CameraRig.new()
	camera_rig.name = "CameraRig"
	add_child(camera_rig)
	camera_rig.set_boat(null)
	world.bind_camera(camera_rig)

	boat = Boat.new()
	boat.name = "Nacre7"
	boat.is_frozen = true
	world.add_child(boat)
	camera_rig.set_boat(boat)
	autopilot_input.course = world.course

	race = RaceDirector.new()
	race.name = "RaceDirector"
	add_child(race)
	race.setup(world.course, boat, world)

	fx = BoatFX.new()
	fx.name = "BoatFX"
	world.add_child(fx)
	fx.setup(boat, world)

	fade = FadeLayer.new()
	fade.name = "FadeLayer"
	add_child(fade)
	fade.snap(1.0)

	ui = UIRoot.new()
	ui.name = "UIRoot"
	add_child(ui)
	ui.setup(world.course, boat, race, world, save_data)
	_connect_ui()
	_connect_game_signals()

	state = State.TITLE
	await _place_boat_at_start(boat.tuning.flow_start)
	boat.max_depth_reached = 0.0
	fx.clear()
	race.stop()
	race.reset_rings()
	race.set_idle_gates()
	camera_rig.set_boat(boat)
	camera_rig.snap_follow()
	camera_rig.enter_attract()
	ui.show_title(save_data)
	_audio_music("title", 0.05)
	_ready_complete = true
	fade.snap(1.0)
	await fade.fade_in(0.85)
	_maybe_start_debug_runner()

# ---------------------------------------------------------------------------
# CLI flags for debug, capture and automation
# ---------------------------------------------------------------------------

func _parse_cli() -> void:
	for arg in OS.get_cmdline_user_args():
		var a: String = str(arg)
		if a == "--autopilot":
			autopilot_enabled = true
			debug_flags["autopilot"] = true
		elif a == "--auto-race":
			debug_flags["auto_race"] = true
		elif a == "--auto-free":
			debug_flags["auto_free"] = true
		elif a == "--skip-intro":
			debug_flags["skip_intro"] = true
		elif a == "--quick-start":
			debug_flags["quick_start"] = true
		elif a == "--no-pause":
			debug_flags["no_pause"] = true
		elif a == "--exit-on-finish":
			debug_flags["exit_on_finish"] = true
		elif a == "--benchmark":
			debug_flags["benchmark"] = true
		elif a == "--ap-debug":
			debug_flags["ap_debug"] = true
		elif a == "--progress":
			debug_flags["progress"] = true
		elif a.begins_with("--capture="):
			debug_flags["capture"] = a.get_slice("=", 1)
		elif a.begins_with("--timescale="):
			Engine.time_scale = clampf(float(a.get_slice("=", 1)), 0.1, 8.0)
		elif a.begins_with("--shots-dir="):
			debug_flags["shots_dir"] = a.get_slice("=", 1)
		elif a.begins_with("--report="):
			debug_flags["report"] = a.get_slice("=", 1)
		elif a == "--help-debug":
			print("AETHERWAKE debug flags: --autopilot --auto-race --auto-free --skip-intro --quick-start --no-pause --exit-on-finish --benchmark --capture=<suite|shot> --timescale=<n>")
		if a in ["--autopilot", "--benchmark"]:
			debug_flags["no_pause"] = true

func _maybe_start_debug_runner() -> void:
	if not _ready_complete:
		return
	if debug_flags.has("capture"):
		_start_debug_runner("res://tests/capture_runner.gd", str(debug_flags["capture"]))
	elif debug_flags.has("benchmark"):
		_start_debug_runner("res://tests/benchmark_runner.gd", "")
	elif debug_flags.has("auto_race"):
		_do_start_race(true)
	elif debug_flags.has("auto_free"):
		_do_start_free_ride()

func _start_debug_runner(script_path: String, arg: String) -> void:
	if not ResourceLoader.exists(script_path):
		push_error("Debug runner missing: " + script_path)
		return
	var script: Script = load(script_path)
	if script == null:
		return
	var runner: Node = script.new()
	runner.name = "DebugRunner"
	add_child(runner)
	_debug_runner = runner
	if runner.has_method("run"):
		runner.call("run", self, arg)

func _no_pause_allowed() -> bool:
	if bool(debug_flags.get("no_pause", false)):
		return true
	if autopilot_enabled:
		return true
	return debug_flags.has("benchmark") or debug_flags.has("capture") or debug_flags.has("auto_race") or debug_flags.has("auto_free")

# ---------------------------------------------------------------------------
# Signal wiring
# ---------------------------------------------------------------------------

func _connect_ui() -> void:
	ui.start_race_requested.connect(_on_ui_start_race)
	ui.start_free_ride_requested.connect(_on_ui_start_free_ride)
	ui.quit_requested.connect(_on_ui_quit)
	ui.resume_requested.connect(_on_ui_resume)
	ui.restart_requested.connect(_on_ui_restart)
	ui.title_requested.connect(_on_ui_title_from_pause)
	ui.results_retry_requested.connect(_on_ui_results_retry)
	ui.results_free_ride_requested.connect(_on_ui_start_free_ride)
	ui.results_title_requested.connect(_on_ui_results_title)
	ui.hud.visible = false

func _connect_game_signals() -> void:
	race.gate_passed.connect(_on_gate_passed)
	race.lap_completed.connect(_on_lap_completed)
	race.race_finished.connect(_on_race_finished)
	race.respawned.connect(_on_respawned)
	race.warning.connect(_on_warning)
	race.ring_collected.connect(_on_ring_collected)
	race.current_entered.connect(_on_current_entered)
	boat.boost_started.connect(_on_boost_started)
	boat.boost_ended.connect(_on_boost_ended)
	boat.breached.connect(_on_breached)
	boat.landed.connect(_on_landed)
	boat.collided.connect(_on_collided)
	boat.depth_warning.connect(_on_depth_warning)
	boat.depth_limit_reached.connect(_on_depth_limit_reached)

# ---------------------------------------------------------------------------
# Audio helpers (autoload-safe)
# ---------------------------------------------------------------------------

func _audio() -> Node:
	return get_node_or_null("/root/AudioDirector")

func _audio_sfx(sfx_name: String, volume_db: float = 0.0, pitch: float = 1.0) -> void:
	var a := _audio()
	if a != null:
		a.call("play_sfx", sfx_name, volume_db, pitch, false)

func _audio_music(track: String, fade: float = 1.0) -> void:
	var a := _audio()
	if a != null:
		a.call("play_music", track, fade)

func _audio_duck(value: float) -> void:
	var a := _audio()
	if a != null:
		a.call("set_music_duck", value)

func _audio_stinger() -> void:
	var a := _audio()
	if a != null:
		a.call("play_stinger")

func _audio_engine_suspended(value: bool) -> void:
	var a := _audio()
	if a != null:
		a.call("set_engine_suspended", value)

# ---------------------------------------------------------------------------
# UI callbacks
# ---------------------------------------------------------------------------

func _on_ui_start_race() -> void:
	if state != State.TITLE or ui.is_settings_open():
		return
	_do_start_race(false)

func _on_ui_start_free_ride() -> void:
	if (state == State.TITLE or state == State.RESULTS) and not ui.is_settings_open():
		_do_start_free_ride()

func _on_ui_quit() -> void:
	if _transitioning:
		return
	_transitioning = true
	ui.title_screen.set_interactive(false)
	get_tree().paused = false
	await fade.fade_out(0.35)
	get_tree().quit()

func _on_ui_resume() -> void:
	_close_pause()

func _on_ui_restart() -> void:
	if state != State.PAUSED or _transitioning:
		return
	get_tree().paused = false
	ui.hide_pause()
	_audio_duck(1.0)
	_audio_engine_suspended(false)
	state = State.RACING
	_do_start_race(true)

func _on_ui_title_from_pause() -> void:
	if state != State.PAUSED or _transitioning:
		return
	get_tree().paused = false
	ui.hide_pause()
	_audio_duck(1.0)
	_audio_engine_suspended(false)
	state = State.TITLE
	_return_to_title()

func _on_ui_results_retry() -> void:
	if state != State.RESULTS or _transitioning:
		return
	_do_start_race(true)

func _on_ui_results_title() -> void:
	if state != State.RESULTS or _transitioning:
		return
	_return_to_title()

# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

func _input(event: InputEvent) -> void:
	if not _ready_complete or ui == null:
		return
	if ui.is_settings_open():
		return
	if event.is_action_pressed("pause"):
		if state == State.INTRO:
			get_viewport().set_input_as_handled()
			_skip_intro_now()
		elif state == State.RACING or state == State.FREEROAM:
			if not _transitioning and not ui.is_pause_open():
				get_viewport().set_input_as_handled()
				_open_pause()
		elif state == State.PAUSED:
			if not ui.is_settings_open():
				get_viewport().set_input_as_handled()
				_close_pause()
	elif event.is_action_pressed("ui_cancel"):
		if state == State.INTRO:
			get_viewport().set_input_as_handled()
			_skip_intro_now()
		elif state == State.PAUSED and not ui.is_settings_open():
			get_viewport().set_input_as_handled()
			_close_pause()
	elif state == State.INTRO and (event.is_action_pressed("ui_accept") or event.is_action_pressed("accelerate")):
		get_viewport().set_input_as_handled()
		_skip_intro_now()

func _skip_intro_now() -> void:
	if state == State.INTRO and camera_rig != null and camera_rig.cam_mode == CameraRig.CamMode.INTRO:
		camera_rig.skip_intro()

func _notification(what: int) -> void:
	if what == NOTIFICATION_APPLICATION_FOCUS_OUT:
		if not _ready_complete or ui == null:
			return
		if (state == State.RACING or state == State.FREEROAM) and not _transitioning and not _no_pause_allowed() and not ui.is_settings_open():
			_open_pause()

# ---------------------------------------------------------------------------
# Pause
# ---------------------------------------------------------------------------

func _open_pause() -> void:
	if state != State.RACING and state != State.FREEROAM:
		return
	if _transitioning or ui.is_pause_open() or ui.is_settings_open():
		return
	_paused_from = state
	state = State.PAUSED
	get_tree().paused = true
	_audio_duck(0.35)
	_audio_engine_suspended(true)
	_commit_depth_record()
	_was_drifting = false
	ui.show_pause()

func _close_pause() -> void:
	if state != State.PAUSED or ui.is_settings_open():
		return
	get_tree().paused = false
	ui.hide_pause()
	state = _paused_from if (_paused_from == State.RACING or _paused_from == State.FREEROAM) else State.RACING
	_audio_duck(1.0)
	_audio_engine_suspended(false)

# ---------------------------------------------------------------------------
# Countdown helpers
# ---------------------------------------------------------------------------

func _wait(seconds: float) -> void:
	await get_tree().create_timer(seconds).timeout

# ---------------------------------------------------------------------------
# State flows
# ---------------------------------------------------------------------------

func _next_token() -> int:
	_transition_token += 1
	return _transition_token

func _place_boat_at_start(flow_value: float) -> void:
	boat.request_placement(race.start_grid_transform(), Boat.Mode.SURFACE, flow_value, true)
	await get_tree().physics_frame
	await get_tree().physics_frame

func _make_input_provider() -> BoatInput:
	if autopilot_enabled:
		return autopilot_input
	return player_input

func _reset_autopilot_course() -> void:
	autopilot_input.course = world.course
	autopilot_input.reset_action()

func _prepare_race_common() -> void:
	if get_tree().paused:
		get_tree().paused = false
	ui.hide_pause()
	ui.hide_results()
	if ui.title_screen != null:
		ui.title_screen.visible = false
		ui.title_screen.set_interactive(false)
	_audio_duck(1.0)
	_audio_engine_suspended(false)
	_commit_depth_record()
	race.stop()
	_finish_serial += 1
	boat.is_frozen = true
	boat.controller = null
	fx.clear()
	_was_drifting = false

func _do_start_race(skip_intro: bool = false) -> void:
	if _transitioning:
		return
	_transitioning = true
	var token: int = _next_token()
	_prepare_race_common()
	await fade.fade_out(0.30)
	if token != _transition_token:
		return
	race.reset_rings()
	race.reset_cooldowns()
	race.set_idle_gates()
	await _place_boat_at_start(boat.tuning.flow_start)
	if token != _transition_token:
		return
	boat.max_depth_reached = 0.0
	boat.controller = _make_input_provider()
	_reset_autopilot_course()
	camera_rig.set_boat(boat)
	camera_rig.snap_follow()
	world.set_gate_states(1, true, false, false)
	ui.prepare_run_ui(false)
	_audio_music("race", 1.0)
	var quick: bool = bool(debug_flags.get("quick_start", false))
	var do_intro: bool = not skip_intro and not bool(debug_flags.get("skip_intro", false)) and not quick
	var do_countdown: bool = not quick
	if do_intro:
		state = State.INTRO
		camera_rig.begin_intro(2.5)
		ui.hud.visible = true
		ui.hud.show_intro_card()
		await fade.fade_in(0.45)
		if token != _transition_token:
			return
		if camera_rig.cam_mode == CameraRig.CamMode.INTRO:
			await camera_rig.intro_finished
		if token != _transition_token:
			return
	else:
		ui.hud.visible = true
		await fade.fade_in(0.35)
		if token != _transition_token:
			return
	state = State.COUNTDOWN
	ui.hud.set_countdown_phase()
	if do_countdown:
		for label in ["3", "2", "1"]:
			ui.hud.show_countdown(label)
			_audio_sfx("countdown", -4.0)
			await get_tree().create_timer(0.78).timeout
			if token != _transition_token:
				return
		ui.hud.show_countdown("LOS!", UIKit.CYAN, "3 RUNDEN  ·  VIEL GLÜCK")
		_audio_sfx("go", -1.0)
		await get_tree().create_timer(0.55).timeout
		if token != _transition_token:
			return
	ui.hud.hide_cinematic()
	boat.is_frozen = false
	_reset_autopilot_course()
	race.begin_race(3)
	state = State.RACING
	_transitioning = false
	_audio_engine_suspended(false)
	print("[AETHERWAKE] race started (autopilot=%s)" % str(autopilot_enabled))

func _do_start_free_ride() -> void:
	if _transitioning:
		return
	_transitioning = true
	var token: int = _next_token()
	_prepare_race_common()
	await fade.fade_out(0.30)
	if token != _transition_token:
		return
	race.reset_rings()
	race.reset_cooldowns()
	race.set_idle_gates()
	await _place_boat_at_start(boat.tuning.flow_start)
	if token != _transition_token:
		return
	boat.max_depth_reached = 0.0
	boat.controller = _make_input_provider()
	_reset_autopilot_course()
	camera_rig.set_boat(boat)
	camera_rig.snap_follow()
	ui.prepare_run_ui(true)
	_audio_music("race", 1.0)
	boat.is_frozen = false
	race.begin_free_ride()
	state = State.FREEROAM
	_transitioning = false
	_audio_engine_suspended(false)
	await fade.fade_in(0.35)
	if token != _transition_token:
		return
	print("[AETHERWAKE] free ride started")

func _return_to_title() -> void:
	if _transitioning:
		return
	_transitioning = true
	var token: int = _next_token()
	_prepare_race_common()
	await fade.fade_out(0.30)
	if token != _transition_token:
		return
	race.reset_rings()
	race.reset_cooldowns()
	race.set_idle_gates()
	await _place_boat_at_start(boat.tuning.flow_start)
	if token != _transition_token:
		return
	boat.max_depth_reached = 0.0
	fx.clear()
	race.stop()
	camera_rig.snap_follow()
	camera_rig.enter_attract()
	state = State.TITLE
	ui.show_title(save_data)
	_audio_music("title", 0.8)
	await fade.fade_in(0.55)
	if token != _transition_token:
		return
	_transitioning = false
	print("[AETHERWAKE] title")

# ---------------------------------------------------------------------------
# Race signals
# ---------------------------------------------------------------------------

func _on_gate_passed(gate_index: int, _flow_gain: float, _lap_number: int) -> void:
	if state == State.RACING:
		if gate_index == 0:
			return
		var variant: int = ((gate_index - 1) % 3) + 1
		_audio_sfx("gate_%d" % variant, -5.0)
	elif state == State.FREEROAM:
		var free_variant: int = (gate_index % 3) + 1
		_audio_sfx("gate_%d" % free_variant, -11.0)

func _on_lap_completed(lap_number: int, lap_ms: int, best_lap_ms: int) -> void:
	if state != State.RACING:
		return
	_audio_sfx("lap", -3.0)
	var suffix: String = "  ·  BESTE RUNDE" if lap_ms == best_lap_ms else ""
	ui.hud.add_toast("RUNDE %d GESCHAFFT  ·  %s%s" % [lap_number, CourseLayout.format_ms_short(lap_ms), suffix], UIKit.CYAN, 2.6)

func _on_race_finished(result: Dictionary) -> void:
	if state != State.RACING:
		return
	_finish_serial += 1
	var serial: int = _finish_serial
	_transitioning = true
	_last_result = result
	_last_flags = save_data.submit_race(result)
	boat.controller = null
	boat.is_frozen = true
	_was_drifting = false
	_audio_sfx("finish", -1.0)
	var got_record: bool = bool(_last_flags.get("new_best_total", false)) or bool(_last_flags.get("new_best_lap", false)) or bool(_last_flags.get("new_depth", false))
	if got_record:
		_record_stinger_after(0.55)
	_show_results_later(serial)

func _record_stinger_after(delay: float) -> void:
	await get_tree().create_timer(delay).timeout
	_audio_sfx("record", -5.0)

func _show_results_later(serial: int) -> void:
	await get_tree().create_timer(1.35).timeout
	if serial != _finish_serial:
		return
	if state != State.RACING:
		return
	state = State.RESULTS
	_transitioning = false
	camera_rig.enter_results()
	ui.show_results(_last_result, _last_flags, save_data)
	_audio_stinger()
	_audio_duck(0.55)
	if bool(debug_flags.get("exit_on_finish", false)):
		_debug_emit_result_and_quit.call_deferred()

func _debug_emit_result_and_quit() -> void:
	var total_ms: int = int(_last_result.get("total_ms", 0))
	var summary := {
		"total_ms": total_ms,
		"lap_times_ms": _last_result.get("lap_times_ms", []),
		"best_lap_ms": int(_last_result.get("best_lap_ms", 0)),
		"medal": str(_last_result.get("medal", "")),
		"top_depth_m": float(_last_result.get("top_depth_m", 0.0)),
		"new_best_total": bool(_last_flags.get("new_best_total", false)),
		"new_best_lap": bool(_last_flags.get("new_best_lap", false)),
		"autopilot": autopilot_enabled,
		"autopilot_action_changes": autopilot_input._action_changes,
		"state": STATE_LABELS[state],
	}
	print("AETHERWAKE_RESULT " + JSON.stringify(summary))
	await get_tree().create_timer(0.25).timeout
	get_tree().quit(0)

func _on_respawned(reason: String) -> void:
	_was_drifting = false
	_reset_autopilot_course()
	fx.clear()
	_audio_sfx("rescue", -5.0)
	if ui.hud != null:
		var text: String = "ZURÜCK AUF KURS" if reason == "manual" else "KURS VERLASSEN  ·  ZURÜCKGEKEHRT"
		ui.hud.add_toast(text, UIKit.CYAN_SOFT, 2.0)
	await get_tree().physics_frame
	await get_tree().physics_frame
	if (state == State.RACING or state == State.FREEROAM) and not _transitioning:
		camera_rig.snap_follow()

func _on_warning(kind: String, _data: Dictionary) -> void:
	if state != State.RACING and state != State.FREEROAM:
		return
	if kind == "gate_missed":
		ui.hud.add_toast("TOR VERPASST  ·  UMKEHREN", UIKit.AMBER, 2.6)

func _on_ring_collected(ring_index: int, flow_gain: float) -> void:
	if state != State.RACING and state != State.FREEROAM:
		return
	_audio_sfx("ring", -2.0)
	var count: int = race.rings_collected.size()
	ui.hud.add_toast("TIEFENRING %d / %d  ·  +%d FLOW" % [ring_index + 1, count, int(round(flow_gain))], UIKit.GOLD, 2.3)
	_commit_depth_record()

func _on_current_entered(_current_index: int, flow_gain: float) -> void:
	if state != State.RACING and state != State.FREEROAM:
		return
	ui.hud.add_toast("STRÖMUNG  ·  +%d FLOW" % int(round(flow_gain)), UIKit.CYAN, 1.6)

# ---------------------------------------------------------------------------
# Boat signals
# ---------------------------------------------------------------------------

func _driving() -> bool:
	return state == State.RACING or state == State.FREEROAM

func _on_boost_started() -> void:
	if _driving():
		_audio_sfx("boost_start", -6.0)

func _on_boost_ended() -> void:
	if _driving():
		_audio_sfx("boost_end", -9.0)

func _on_breached(_pos: Vector3, _vertical_speed: float) -> void:
	if _driving():
		_audio_sfx("breach", -2.0)
		_audio_sfx("splash_big", -5.0)
		camera_rig.add_shake(0.22)

func _on_landed(_pos: Vector3, clean: bool, _quality: float, _went_under: bool, big: bool) -> void:
	if not _driving():
		return
	if clean:
		_audio_sfx("land_clean", -4.0)
		if big:
			ui.hud.add_toast("PERFEKTER SPRUNG  ·  +15 FLOW", UIKit.GOLD, 2.0)
		camera_rig.add_shake(0.12)
	else:
		_audio_sfx("land_hard", -3.0)
		if big:
			ui.hud.add_toast("HARTE LANDUNG", UIKit.AMBER, 1.8)
		camera_rig.add_shake(0.42)

func _on_collided(_pos: Vector3, strength: float) -> void:
	if not _driving():
		return
	_audio_sfx("collision", -3.0, clampf(1.1 - strength / 80.0, 0.8, 1.15))
	camera_rig.add_shake(clampf(strength / 28.0, 0.2, 0.85))

func _on_depth_warning(_depth_m: float) -> void:
	if not _driving():
		return
	_audio_sfx("depth_warn", -5.0)
	ui.hud.add_toast("TIEFENWARNUNG  ·  85 m", UIKit.AMBER, 2.0)

func _on_depth_limit_reached(_depth_m: float) -> void:
	if not _driving():
		return
	_audio_sfx("depth_warn", -2.0, 0.78)
	ui.hud.add_toast("TIEFENLIMIT  ·  100 m", UIKit.DANGER, 2.2)

# ---------------------------------------------------------------------------
# Per-frame
# ---------------------------------------------------------------------------

func _commit_depth_record() -> bool:
	if save_data == null or boat == null:
		return false
	var changed: bool = save_data.update_depth(boat.max_depth_reached)
	if changed and ui != null:
		ui.refresh_records(save_data)
	return changed

func _process(delta: float) -> void:
	if not _ready_complete:
		return
	if _driving() and boat != null:
		if boat.drifting and not _was_drifting:
			_audio_sfx("drift", -11.0)
		_was_drifting = boat.drifting
	_depth_save_timer -= delta
	if _depth_save_timer <= 0.0:
		_depth_save_timer = 0.75
		if _driving():
			_commit_depth_record()
	if bool(debug_flags.get("progress", false)) and _driving():
		_progress_timer += delta
		if _progress_timer >= 2.0:
			_progress_timer = 0.0
			var s_now: float = world.course.nearest_s(boat.global_position)
			print("[PROGRESS] t=%.1f s=%.0f pos=(%.1f,%.2f,%.1f) mode=%s speed=%.1f lap=%d next=%d depth=%.1f alt=%.1f ap=%s" % [race.elapsed_ms_f / 1000.0, s_now, boat.global_position.x, boat.global_position.y, boat.global_position.z, Boat.MODE_LABELS[boat.mode], boat.speed_ms, race.lap, race.next_gate_index, boat.depth_m, boat.altitude_m, autopilot_input.action_name()])
		if race.next_gate_index != _progress_last_gate:
			_progress_last_gate = race.next_gate_index

func get_state_label() -> String:
	return STATE_LABELS[state]
