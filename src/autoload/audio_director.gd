extends Node
## Central audio management: music crossfades, ambience, engine loops, SFX pools,
## and the underwater low-pass blend.

const AUDIO_DIR := "res://assets/audio/"
const MUSIC_FILES := {"title": "music_title.wav", "race": "music_race.wav"}
const STINGER_FILE := "stinger_result.wav"
const AMBIENT_FILES := {"sea": "amb_sea.wav", "deep": "amb_deep.wav"}
const ENGINE_FILES := {
	"idle": "engine_idle.wav",
	"cruise": "engine_cruise.wav",
	"boost": "engine_boost.wav",
	"rush": "water_rush.wav",
	"bubbles": "dive_bubbles.wav",
}
const SFX_FILES := {
	"gate_1": "sfx_gate_1.wav", "gate_2": "sfx_gate_2.wav", "gate_3": "sfx_gate_3.wav",
	"lap": "sfx_lap.wav", "finish": "sfx_finish.wav", "countdown": "sfx_countdown.wav",
	"go": "sfx_go.wav", "boost_start": "sfx_boost_start.wav", "boost_end": "sfx_boost_end.wav",
	"drift": "sfx_drift.wav", "collision": "sfx_collision.wav", "splash_small": "sfx_splash_small.wav",
	"splash_big": "sfx_splash_big.wav", "breach": "sfx_breach.wav", "land_clean": "sfx_land_clean.wav",
	"land_hard": "sfx_land_hard.wav", "dive_in": "sfx_dive_in.wav", "ring": "sfx_ring.wav",
	"depth_warn": "sfx_depth_warn.wav", "rescue": "sfx_rescue.wav", "record": "sfx_record.wav",
	"ui_hover": "sfx_ui_hover.wav", "ui_click": "sfx_ui_click.wav", "ui_back": "sfx_ui_back.wav",
}
const BUSES := ["Music", "Ambience", "SFX", "UI"]

var _music_players: Array[AudioStreamPlayer] = []
var _music_active: int = 0
var _music_current: String = ""
var _ambient_players: Dictionary = {}
var _engine_players: Dictionary = {}
var _sfx_pool: Array[AudioStreamPlayer] = []
var _ui_pool: Array[AudioStreamPlayer] = []
var _sfx_next: int = 0
var _ui_next: int = 0
var _streams: Dictionary = {}
var _underwater: float = 0.0
var _underwater_target: float = 0.0
var _music_duck: float = 1.0
var _music_duck_target: float = 1.0
var _engine_suspended: bool = false
var _volumes := {"master": 0.85, "music": 0.7, "sfx": 0.8}
var _engine_state := {"speed": 0.0, "throttle": 0.0, "boost": 0.0, "surface": 1.0, "underwater": 0.0, "active": 0.0, "air": 0.0}
var _engine_smooth := {"idle": 0.0, "cruise": 0.0, "boost": 0.0, "rush": 0.0, "bubbles": 0.0}
var _music_tween: Tween
var _missing_audio_warned: bool = false

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	_setup_buses()
	_create_players()
	apply_volumes()
	var settings_node = get_node_or_null("/root/Settings")
	if settings_node != null:
		settings_node.connect("changed", Callable(self, "apply_volumes"))
	_underwater = 0.0
	_underwater_target = 0.0

func _setup_buses() -> void:
	for bus_name in BUSES:
		if AudioServer.get_bus_index(bus_name) == -1:
			AudioServer.add_bus()
			var idx := AudioServer.bus_count - 1
			AudioServer.set_bus_name(idx, bus_name)
			AudioServer.set_bus_send(idx, "Master")
	# Low-pass filters for underwater transitions.
	for bus_name in ["Music", "Ambience", "SFX"]:
		var idx := AudioServer.get_bus_index(bus_name)
		if idx >= 0 and AudioServer.get_bus_effect_count(idx) == 0:
			var lp := AudioEffectLowPassFilter.new()
			lp.cutoff_hz = 20000.0
			lp.resonance = 0.6
			AudioServer.add_bus_effect(idx, lp)
	# Master limiter (class differs between Godot versions).
	if AudioServer.get_bus_effect_count(0) == 0:
		var limiter: AudioEffect = null
		if ClassDB.class_exists("AudioEffectHardLimiter"):
			limiter = ClassDB.instantiate("AudioEffectHardLimiter")
		elif ClassDB.class_exists("AudioEffectLimiter"):
			limiter = ClassDB.instantiate("AudioEffectLimiter")
		if limiter != null:
			if "ceiling_db" in limiter:
				limiter.set("ceiling_db", -0.6)
			if "threshold_db" in limiter:
				limiter.set("threshold_db", -3.0)
			AudioServer.add_bus_effect(0, limiter)

func _make_player(bus: String, loop: bool = false) -> AudioStreamPlayer:
	var p := AudioStreamPlayer.new()
	p.bus = bus
	p.process_mode = Node.PROCESS_MODE_ALWAYS
	add_child(p)
	return p

func _create_players() -> void:
	for i in 2:
		_music_players.append(_make_player("Music"))
	for key in AMBIENT_FILES.keys():
		_ambient_players[key] = _make_player("Ambience")
	for key in ENGINE_FILES.keys():
		_engine_players[key] = _make_player("SFX")
	for i in 12:
		_sfx_pool.append(_make_player("SFX"))
	for i in 6:
		_ui_pool.append(_make_player("UI"))

func _load_stream(file_name: String, loop: bool = false) -> AudioStream:
	if _streams.has(file_name):
		return _streams[file_name]
	var path := AUDIO_DIR + file_name
	var stream: AudioStream = null
	if ResourceLoader.exists(path):
		stream = load(path)
		if loop and stream is AudioStreamWAV:
			var wav := stream as AudioStreamWAV
			wav.loop_mode = AudioStreamWAV.LOOP_FORWARD
			wav.loop_begin = 0
			wav.loop_end = int(round(wav.get_length() * wav.mix_rate))
	_streams[file_name] = stream
	return stream

func _ensure_ambient() -> void:
	for key in AMBIENT_FILES.keys():
		var p: AudioStreamPlayer = _ambient_players[key]
		if p.stream == null:
			p.stream = _load_stream(AMBIENT_FILES[key], true)
		if p.stream != null and not p.playing:
			p.play()
	if _engine_players.size() > 0:
		for key in ENGINE_FILES.keys():
			var p: AudioStreamPlayer = _engine_players[key]
			if p.stream == null:
				p.stream = _load_stream(ENGINE_FILES[key], true)
			if p.stream != null and not p.playing:
				p.play()
				p.volume_db = -60.0

func apply_volumes() -> void:
	var v := {"master": 0.85, "music": 0.7, "sfx": 0.8}
	var settings_node = get_node_or_null("/root/Settings")
	if settings_node != null:
		var live_v = settings_node.get("values")
		if live_v is Dictionary and live_v.has("audio"):
			v = live_v["audio"]
	_volumes = {"master": float(v.master), "music": float(v.music), "sfx": float(v.sfx)}
	_apply_bus_volumes()

func _apply_bus_volumes() -> void:
	_set_bus_volume("Master", float(_volumes.master))
	_set_bus_volume("Music", float(_volumes.music) * _music_duck)
	_set_bus_volume("Ambience", float(_volumes.sfx))
	_set_bus_volume("SFX", float(_volumes.sfx))
	_set_bus_volume("UI", float(_volumes.sfx))

func _set_bus_volume(bus_name: String, linear: float) -> void:
	var idx := AudioServer.get_bus_index(bus_name)
	if idx < 0:
		return
	AudioServer.set_bus_volume_db(idx, linear_to_db(clampf(linear, 0.0001, 1.0)))
	AudioServer.set_bus_mute(idx, linear <= 0.001)

func play_music(track: String, fade: float = 1.2) -> void:
	if _music_current == track:
		return
	_music_current = track
	var stream := _load_stream(MUSIC_FILES.get(track, ""), true)
	if stream == null:
		return
	var old := _music_players[_music_active]
	_music_active = 1 - _music_active
	var active := _music_players[_music_active]
	active.stream = stream
	active.volume_db = -40.0
	active.play()
	if _music_tween != null and _music_tween.is_valid():
		_music_tween.kill()
	_music_tween = create_tween().set_parallel(true).set_pause_mode(Tween.TWEEN_PAUSE_PROCESS)
	_music_tween.tween_property(active, "volume_db", 0.0, fade).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_OUT)
	_music_tween.tween_property(old, "volume_db", -50.0, fade).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_IN)
	_music_tween.chain().tween_callback(func():
		if old != active:
			old.stop()
	)

func play_stinger() -> void:
	var stream := _load_stream(STINGER_FILE, false)
	if stream == null:
		return
	# Use the pooled SFX bus for the stinger so music crossfades are not disturbed.
	_play_from_pool(_sfx_pool, stream, 0.0, 1.0)

func set_music_duck(target: float) -> void:
	_music_duck_target = clampf(target, 0.0, 1.0)

func set_engine_suspended(value: bool) -> void:
	_engine_suspended = value

func stop_engine() -> void:
	_engine_state.active = 0.0

func set_engine_state(speed_ratio: float, throttle: float, boosting: bool, airborne: bool, submerged: bool) -> void:
	_engine_state.speed = clampf(speed_ratio, 0.0, 1.5)
	_engine_state.throttle = clampf(throttle, 0.0, 1.0)
	_engine_state.boost = 1.0 if boosting else 0.0
	_engine_state.air = 1.0 if airborne else 0.0
	_engine_state.underwater = 1.0 if submerged else 0.0
	_engine_state.surface = 0.0 if airborne else 1.0
	_engine_state.active = 0.0 if airborne else 1.0

func set_underwater(factor: float) -> void:
	_underwater_target = clampf(factor, 0.0, 1.0)

func play_sfx(sfx_name: String, volume_db: float = 0.0, pitch: float = 1.0, ui: bool = false) -> void:
	if not SFX_FILES.has(sfx_name):
		return
	var stream := _load_stream(SFX_FILES[sfx_name], false)
	if stream == null:
		return
	if ui:
		_play_from_pool(_ui_pool, stream, volume_db, pitch, true)
	else:
		_play_from_pool(_sfx_pool, stream, volume_db, pitch)

func _play_from_pool(pool: Array[AudioStreamPlayer], stream: AudioStream, volume_db: float, pitch: float, ui_cycle: bool = false) -> void:
	if pool.is_empty():
		return
	var p: AudioStreamPlayer
	if ui_cycle:
		p = pool[_ui_next % pool.size()]
		_ui_next += 1
	else:
		p = pool[_sfx_next % pool.size()]
		_sfx_next += 1
	p.stream = stream
	p.volume_db = volume_db
	p.pitch_scale = clampf(pitch, 0.3, 3.0)
	p.play()

func _process(delta: float) -> void:
	_ensure_ambient()
	var prev_duck := _music_duck
	_underwater = move_toward(_underwater, _underwater_target, delta * 4.0)
	_music_duck = move_toward(_music_duck, _music_duck_target, delta * 3.0)
	if not is_equal_approx(prev_duck, _music_duck):
		_apply_bus_volumes()
	_update_bus_filters()
	_update_ambience()
	_update_engine(delta)

func _update_bus_filters() -> void:
	var u := _underwater
	for bus_name in ["Music", "Ambience", "SFX"]:
		var idx := AudioServer.get_bus_index(bus_name)
		if idx < 0:
			continue
		for i in AudioServer.get_bus_effect_count(idx):
			var fx := AudioServer.get_bus_effect(idx, i)
			if fx is AudioEffectLowPassFilter:
				var lp := fx as AudioEffectLowPassFilter
				if bus_name == "Music":
					lp.cutoff_hz = lerpf(20000.0, 4200.0, u)
				else:
					lp.cutoff_hz = lerpf(20000.0, 850.0, u)
				lp.resonance = lerpf(0.6, 1.4, u)

func _update_ambience() -> void:
	var sea: AudioStreamPlayer = _ambient_players.get("sea")
	var deep: AudioStreamPlayer = _ambient_players.get("deep")
	if sea != null and sea.stream != null:
		sea.volume_db = lerpf(-5.0, -24.0, _underwater)
	if deep != null and deep.stream != null:
		deep.volume_db = lerpf(-55.0, -7.0, _underwater)

func _update_engine(delta: float) -> void:
	if _engine_players.is_empty():
		return
	var st := _engine_state
	var active: float = 0.0 if _engine_suspended else st.active
	var speed: float = st.speed
	var throttle: float = st.throttle
	var boost_on: float = st.boost
	var underwater: float = st.underwater
	var target_idle: float = active * (0.35 + 0.3 * (1.0 - minf(speed * 2.0, 1.0)))
	var target_cruise: float = active * (0.15 + 0.85 * clampf(speed, 0.0, 1.3)) * (0.45 + 0.55 * throttle)
	var target_boost: float = active * boost_on * 0.95
	var target_rush: float = active * clampf(speed * 1.05, 0.0, 1.0) * (1.0 - 0.35 * underwater)
	var target_bubbles: float = active * underwater * (0.35 + 0.5 * clampf(speed + abs(throttle) * 0.3, 0.0, 1.0))
	var targets := {"idle": target_idle, "cruise": target_cruise, "boost": target_boost, "rush": target_rush, "bubbles": target_bubbles}
	for key in targets.keys():
		_engine_smooth[key] = move_toward(float(_engine_smooth[key]), float(targets[key]), delta * 3.5)
		var p: AudioStreamPlayer = _engine_players[key]
		if p.stream == null:
			continue
		var level: float = _engine_smooth[key]
		p.volume_db = linear_to_db(maxf(level, 0.0005))
		if key == "idle":
			p.pitch_scale = lerpf(0.85, 1.15, clampf(speed, 0.0, 1.0))
		elif key == "cruise":
			p.pitch_scale = lerpf(0.7, 1.45, clampf(speed * 0.9 + boost_on * 0.25, 0.0, 1.5))
		elif key == "boost":
			p.pitch_scale = lerpf(0.9, 1.25, speed / 1.5)
		elif key == "rush":
			p.pitch_scale = lerpf(0.8, 1.2, clampf(speed, 0.0, 1.0))
		elif key == "bubbles":
			p.pitch_scale = lerpf(0.85, 1.2, clampf(speed, 0.0, 1.0))
