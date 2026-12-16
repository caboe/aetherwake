extends Node
## Real-renderer performance probe. Invoked with:
##   godot --path . --resolution 1920x1080 --disable-vsync -- --benchmark
## Starts a quick autopilot race, warms up, measures ~38 s of play and writes
## artifacts/reports/benchmark.json.

var d: GameDirector
var _report_path_default := "res://artifacts/reports/benchmark.json"

func run(director_ref: GameDirector, _arg: String) -> void:
	d = director_ref
	process_mode = Node.PROCESS_MODE_ALWAYS
	await _wait_real(0.4)
	DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	Engine.max_fps = 0
	print("[BENCHMARK] starting quick autopilot race")
	d._do_start_race(true)
	var waited: float = 0.0
	while d.state != GameDirector.State.RACING and waited < 20.0:
		await get_tree().process_frame
		waited += get_process_delta_time()
	if d.state != GameDirector.State.RACING:
		push_error("BENCHMARK: race did not start")
		get_tree().quit(1)
		return
	# Warm-up: let shaders, water, reflections and the camera settle.
	await _wait_real(2.5)
	var measure_start_sim: float = d.race.elapsed_ms_f / 1000.0
	var frames: Array[float] = []
	var draw_calls: Array[float] = []
	var prims: Array[float] = []
	var objects: Array[float] = []
	var texture_mem: Array[float] = []
	var buffer_mem: Array[float] = []
	var video_mem: Array[float] = []
	var mode_time := {"surface": 0.0, "submerged": 0.0, "air": 0.0}
	var observed := {"underwater": false, "breach_air": false, "sun_jump": false}
	var max_altitude: float = 0.0
	var min_depth: float = 0.0
	var max_speed: float = 0.0
	var last_usec: int = Time.get_ticks_usec()
	var elapsed: float = 0.0
	var next_metrics: float = 0.0
	var duration: float = 38.0
	while elapsed < duration:
		await get_tree().process_frame
		var now: int = Time.get_ticks_usec()
		var dt: float = float(now - last_usec) / 1e6
		last_usec = now
		if dt <= 0.0 or dt > 1.0:
			continue
		elapsed += dt
		frames.append(dt)
		var b: Boat = d.boat
		match b.mode:
			Boat.Mode.SUBMERGED:
				mode_time["submerged"] += dt
			Boat.Mode.AIR:
				mode_time["air"] += dt
			_:
				mode_time["surface"] += dt
		if b.mode == Boat.Mode.SUBMERGED and b.depth_m >= 10.0:
			observed["underwater"] = true
		if b.mode == Boat.Mode.AIR and b.altitude_m >= 4.0:
			observed["breach_air"] = true
			var wall: ObstacleSpec = d.world.course.obstacles[0]
			var s_now: float = d.world.course.nearest_s(b.global_position)
			var ds: float = absf(wrapf(s_now - wall.s, -d.world.course.total_length * 0.5, d.world.course.total_length * 0.5))
			if ds < 22.0:
				observed["sun_jump"] = true
		max_altitude = maxf(max_altitude, b.altitude_m)
		min_depth = maxf(min_depth, b.depth_m)
		max_speed = maxf(max_speed, b.speed_ms)
		if elapsed >= next_metrics:
			next_metrics += 0.25
			draw_calls.append(float(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TOTAL_DRAW_CALLS_IN_FRAME)))
			prims.append(float(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TOTAL_PRIMITIVES_IN_FRAME)))
			objects.append(float(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TOTAL_OBJECTS_IN_FRAME)))
			texture_mem.append(float(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TEXTURE_MEM_USED)) / 1048576.0)
			buffer_mem.append(float(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_BUFFER_MEM_USED)) / 1048576.0)
			video_mem.append(float(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_VIDEO_MEM_USED)) / 1048576.0)
		if d.state == GameDirector.State.RESULTS or not d.race.active:
			break
	var total: float = 0.0
	for f in frames:
		total += f
	frames.sort()
	var n: int = frames.size()
	var avg_fps: float = float(n) / maxf(total, 0.0001)
	var p95: float = frames[mini(n - 1, int(ceil(float(n) * 0.95)) - 1)] * 1000.0 if n > 0 else 0.0
	var p99: float = frames[mini(n - 1, int(ceil(float(n) * 0.99)) - 1)] * 1000.0 if n > 0 else 0.0
	var worst: float = frames[n - 1] * 1000.0 if n > 0 else 0.0
	var median: float = frames[n / 2] * 1000.0 if n > 0 else 0.0
	var stutter33: int = 0
	var stutter50: int = 0
	var sorted_unmeasured: Array[float] = []
	for f in frames:
		if f > 0.0334:
			stutter33 += 1
		if f > 0.05:
			stutter50 += 1
	var ws: Vector2i = DisplayServer.window_get_size()
	var report := {
		"timestamp": Time.get_datetime_string_from_system(true),
		"engine": Engine.get_version_info().get("string", ""),
		"renderer": RenderingServer.get_video_adapter_name(),
		"api": RenderingServer.get_current_rendering_method(),
		"resolution": {"width": ws.x, "height": ws.y},
		"quality": str(get_node("/root/Settings").call("quality_key")),
		"vsync": "disabled",
		"duration_s": snappedf(elapsed, 0.01),
		"warmup_s": 2.5,
		"frames": n,
		"fps_avg": snappedf(avg_fps, 0.01),
		"frame_ms_median": snappedf(median, 0.001),
		"frame_ms_p95": snappedf(p95, 0.001),
		"frame_ms_p99": snappedf(p99, 0.001),
		"frame_ms_max": snappedf(worst, 0.001),
		"stutter_frames_gt_33ms": stutter33,
		"stutter_frames_gt_50ms": stutter50,
		"draw_calls_avg": _mean(draw_calls),
		"draw_calls_max": _max(draw_calls),
		"primitives_avg": _mean(prims),
		"primitives_max": _max(prims),
		"objects_avg": _mean(objects),
		"texture_mem_mb_max": _max(texture_mem),
		"buffer_mem_mb_max": _max(buffer_mem),
		"video_mem_mb_max": _max(video_mem),
		"metric_samples": draw_calls.size(),
		"mode_time_s": mode_time,
		"max_altitude_m": snappedf(max_altitude, 0.01),
		"max_depth_m": snappedf(min_depth, 0.01),
		"max_speed_kmh": snappedf(max_speed * 3.6, 0.1),
		"race_elapsed_start_s": snappedf(measure_start_sim, 0.01),
		"race_elapsed_end_s": snappedf(d.race.elapsed_ms_f / 1000.0, 0.01),
		"observed": observed,
	}
	var path: String = str(d.debug_flags.get("report", _report_path_default))
	var abs_path: String = ProjectSettings.globalize_path(path)
	DirAccess.make_dir_recursive_absolute(abs_path.get_base_dir())
	var f := FileAccess.open(abs_path, FileAccess.WRITE)
	if f != null:
		f.store_string(JSON.stringify(report, "  "))
		f.close()
	else:
		push_error("BENCHMARK: could not write report " + abs_path)
	print("[BENCHMARK] ", JSON.stringify(report))
	await _wait_real(0.2)
	get_tree().quit(0)

func _mean(a: Array[float]) -> float:
	if a.is_empty():
		return 0.0
	var t: float = 0.0
	for v in a:
		t += v
	return snappedf(t / float(a.size()), 0.01)

func _max(a: Array[float]) -> float:
	var m: float = 0.0
	for v in a:
		m = maxf(m, v)
	return snappedf(m, 0.01)

func _wait_real(seconds: float) -> void:
	await get_tree().create_timer(seconds, true, false, true).timeout
