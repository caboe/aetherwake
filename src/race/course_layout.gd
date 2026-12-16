extends Resource
class_name CourseLayout
## The complete Lir circuit: centerline, gates, currents, jump walls, deep rings,
## medals and course constants. Single source of truth for world, race, HUD and autopilot.

const COURSE_ID := "lir_course"
const COURSE_VERSION := 1
const COURSE_NAME := "Lir-Rundkurs"
const SAMPLE_STEP := 1.5

const LAP_COUNT := 3
const CORRIDOR_WIDTH := 80.0
const DEPTH_LIMIT := 100.0
const START_BACK_OFFSET := 14.0
const OFF_COURSE_WARN_TIME := 2.0
const OFF_COURSE_RESET_TIME := 4.0
const RESET_GATE_COOLDOWN := 0.75
const SUBMERGED_GATE_DEPTH := 18.0
const DEEP_EYE_CENTER := Vector2(55.0, -275.0)
const DEEP_EYE_FLOOR := -130.0
const MEDAL_GOLD_MS := 165000
const MEDAL_SILVER_MS := 190000

# Course control points (x, z). Gate anchors are at indices 0,2,4,...,18.
const CONTROL_POINTS := [
	Vector2(0, 250), Vector2(85, 248), Vector2(175, 235), Vector2(255, 204),
	Vector2(315, 150), Vector2(335, 75), Vector2(330, 0), Vector2(315, -95),
	Vector2(270, -165), Vector2(190, -212), Vector2(100, -230), Vector2(0, -242),
	Vector2(-95, -245), Vector2(-185, -218), Vector2(-255, -165), Vector2(-300, -80),
	Vector2(-320, 20), Vector2(-285, 130), Vector2(-190, 220), Vector2(-90, 242),
]
const GATE_ANCHOR_INDICES := [0, 2, 4, 6, 8, 10, 12, 14, 16, 18]
const GATE_DEFS := [
	{"key": "start", "name": "Startbucht", "width": 22.0},
	{"key": "rib_arch", "name": "Knochenbogen", "width": 20.0},
	{"key": "spires_1", "name": "Rosenstacheln", "width": 18.0},
	{"key": "spires_2", "name": "Rosenstacheln", "width": 16.0},
	{"key": "dive_barrier", "name": "Tauchschwelle", "width": 16.0},
	{"key": "glass_channel", "name": "Glasrinne", "width": 18.0},
	{"key": "jump_1", "name": "Sprungkamm", "width": 18.0},
	{"key": "veil_curve", "name": "Schleierkurve", "width": 18.0},
	{"key": "storm_spur", "name": "Sturmsporn", "width": 16.0},
	{"key": "runout", "name": "Auslauf", "width": 18.0},
]
const SURFACE_OPENING_HEIGHT := 10.0
const SURFACE_OPENING_CENTER := 3.0
const SUBMERGED_OPENING_HEIGHT := 9.0

var total_length: float = 0.0
var gates: Array[GateSpec] = []
var currents: Array[TideCurrentSpec] = []
var obstacles: Array[ObstacleSpec] = []
var depth_rings: Array[DepthRingSpec] = []
var _samples: PackedVector2Array = PackedVector2Array()
var _sample_count: int = 0

func _init() -> void:
	_build()

func _cr(p0: Vector2, p1: Vector2, p2: Vector2, p3: Vector2, t: float) -> Vector2:
	var t2 := t * t
	var t3 := t2 * t
	return 0.5 * ((2.0 * p1) + (-p0 + p2) * t + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2 + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3)

func _build() -> void:
	var n := CONTROL_POINTS.size()
	var dense: Array[Vector2] = []
	for i in n:
		var p0: Vector2 = CONTROL_POINTS[(i - 1 + n) % n]
		var p1: Vector2 = CONTROL_POINTS[i]
		var p2: Vector2 = CONTROL_POINTS[(i + 1) % n]
		var p3: Vector2 = CONTROL_POINTS[(i + 2) % n]
		for k in 160:
			dense.append(_cr(p0, p1, p2, p3, float(k) / 160.0))
	# Cumulative arc length including closing segment.
	var dense_count := dense.size()
	var cum: Array[float] = [0.0]
	for i in dense_count:
		cum.append(cum[i] + dense[i].distance_to(dense[(i + 1) % dense_count]))
	total_length = cum[dense_count]
	_sample_count = int(floor(total_length / SAMPLE_STEP))
	_samples.resize(_sample_count)
	for i in _sample_count:
		_samples[i] = _dense_at_length(dense, cum, float(i) * SAMPLE_STEP)
	# Gates: nearest centerline sample to each anchor.
	gates.clear()
	for gi in GATE_DEFS.size():
		var def: Dictionary = GATE_DEFS[gi]
		var anchor: Vector2 = CONTROL_POINTS[int(GATE_ANCHOR_INDICES[gi])]
		var s := _nearest_s_to_xz(anchor)
		var spec := GateSpec.new()
		spec.index = gi
		spec.id = str(def.key)
		spec.display_name = str(def.name)
		spec.s = s
		spec.width = float(def.width)
		var p2d := sample_xz(s)
		var fwd := sample_tangent(s)
		spec.forward = Vector3(fwd.x, 0.0, fwd.y)
		spec.right = spec.forward.cross(Vector3.UP)
		if gi == 4:
			spec.submerged = true
			spec.center_y = -SUBMERGED_GATE_DEPTH
			spec.opening_height = SUBMERGED_OPENING_HEIGHT
		else:
			spec.submerged = false
			spec.center_y = SURFACE_OPENING_CENTER
			spec.opening_height = SURFACE_OPENING_HEIGHT
		spec.position = Vector3(p2d.x, spec.center_y, p2d.y)
		gates.append(spec)
	# Jump ridges, placed well after their gates and before the next gate.
	var wall_defs := [
		{"id": "wall_i", "name": "Riffkamm I", "after_gate": 6, "offset": 95.0, "height": 5.0, "segments": 9},
		{"id": "wall_ii", "name": "Riffkamm II", "after_gate": 9, "offset": 95.0, "height": 5.6, "segments": 9},
	]
	obstacles.clear()
	for wi in wall_defs.size():
		var wd: Dictionary = wall_defs[wi]
		var ws: float = wrap_s(gates[int(wd.after_gate)].s + float(wd.offset))
		var wp := sample_xz(ws)
		var wt := sample_tangent(ws)
		var obs: ObstacleSpec = ObstacleSpec.new()
		obs.index = wi
		obs.id = str(wd.id)
		obs.display_name = str(wd.name)
		obs.s = ws
		obs.forward = Vector3(wt.x, 0.0, wt.y)
		obs.right = obs.forward.cross(Vector3.UP)
		obs.position = Vector3(wp.x, 0.0, wp.y)
		obs.height = float(wd.height)
		obs.segment_count = int(wd.segments)
		obstacles.append(obs)
	# Tide currents (glowing flow lanes on the surface).
	var cur_defs := [
		{"id": "current_glass", "name": "Glasströmung", "s_start": gates[4].s + 25.0, "s_end": gates[5].s - 15.0, "offset": 0.0, "half_width": 5.5, "push": 1.15},
		{"id": "current_veil", "name": "Schleierströmung", "s_start": gates[7].s + 35.0, "s_end": gates[8].s - 25.0, "offset": -5.0, "half_width": 5.0, "push": 1.05},
		{"id": "current_spur", "name": "Spornströmung", "s_start": gates[8].s + 35.0, "s_end": gates[9].s - 25.0, "offset": 0.0, "half_width": 5.0, "push": 1.2},
	]
	currents.clear()
	for ci in cur_defs.size():
		var cd: Dictionary = cur_defs[ci]
		var cs: TideCurrentSpec = TideCurrentSpec.new()
		cs.index = ci
		cs.id = str(cd.id)
		cs.display_name = str(cd.name)
		cs.s_start = float(cd.s_start)
		cs.s_end = float(cd.s_end)
		cs.lateral_offset = float(cd.offset)
		cs.half_width = float(cd.half_width)
		cs.push = float(cd.push)
		currents.append(cs)
	# Optional deep line rings in the Tiefenauge shaft.
	depth_rings.clear()
	var depths := [35.0, 65.0, 96.0]
	for di in depths.size():
		var ring: DepthRingSpec = DepthRingSpec.new()
		ring.index = di
		ring.id = "deep_ring_%d" % (di + 1)
		ring.depth_m = float(depths[di])
		ring.position = Vector3(DEEP_EYE_CENTER.x, -float(depths[di]), DEEP_EYE_CENTER.y)
		depth_rings.append(ring)
	# Sort gates by s (the definitions are already in order, but keep the invariant explicit).
	gates.sort_custom(func(a: GateSpec, b: GateSpec) -> bool: return a.s < b.s)

func _dense_at_length(dense: Array[Vector2], cum: Array[float], s: float) -> Vector2:
	var wrapped := fposmod(s, total_length)
	var lo := 0
	var hi := dense.size()
	while lo + 1 < hi:
		var mid := (lo + hi) >> 1
		if cum[mid] <= wrapped:
			lo = mid
		else:
			hi = mid
	var seg_len := cum[lo + 1] - cum[lo]
	var f: float = 0.0 if seg_len <= 0.00001 else (wrapped - cum[lo]) / seg_len
	return dense[lo].lerp(dense[(lo + 1) % dense.size()], clampf(f, 0.0, 1.0))

func _nearest_s_to_xz(p: Vector2) -> float:
	var best := 0.0
	var best_d := INF
	for i in _sample_count:
		var d := _samples[i].distance_squared_to(p)
		if d < best_d:
			best_d = d
			best = float(i) * SAMPLE_STEP
	return wrap_s(best)

func wrap_s(s: float) -> float:
	if total_length <= 0.0:
		return 0.0
	return fposmod(s, total_length)

func delta_s(from_s: float, to_s: float) -> float:
	return fposmod(to_s - from_s, total_length)

func sample_xz(s: float) -> Vector2:
	var t := wrap_s(s) / SAMPLE_STEP
	var i := int(floor(t)) % _sample_count
	var f: float = t - floor(t)
	return _samples[i].lerp(_samples[(i + 1) % _sample_count], f)

func sample_point(s: float) -> Vector3:
	var p := sample_xz(s)
	return Vector3(p.x, 0.0, p.y)

func sample_tangent(s: float) -> Vector2:
	var a := sample_xz(s - 2.0)
	var b := sample_xz(s + 2.0)
	var d := b - a
	if d.length_squared() < 0.000001:
		return Vector2(0.0, -1.0)
	return d.normalized()

func sample_forward(s: float) -> Vector3:
	var t := sample_tangent(s)
	return Vector3(t.x, 0.0, t.y)

func sample_right(s: float) -> Vector3:
	return sample_forward(s).cross(Vector3.UP)

func point_at(s: float, lateral: float = 0.0, height: float = 0.0) -> Vector3:
	var p := sample_point(s)
	var r := sample_right(s)
	return p + r * lateral + Vector3(0.0, height, 0.0)

func transform_at(s: float, lateral: float = 0.0, height: float = 0.0) -> Transform3D:
	var fwd := sample_forward(s)
	return Transform3D(Basis.looking_at(fwd, Vector3.UP), point_at(s, lateral, height))

func nearest_s(pos: Vector3) -> float:
	var p := Vector2(pos.x, pos.z)
	var best := 0.0
	var best_d := INF
	for i in _sample_count:
		var d := _samples[i].distance_squared_to(p)
		if d < best_d:
			best_d = d
			best = float(i) * SAMPLE_STEP
	return wrap_s(best)

func lateral_offset(pos: Vector3, s: float = -100000.0) -> float:
	var use_s := s
	if use_s < -90000.0:
		use_s = nearest_s(pos)
	var p := sample_point(use_s)
	var r := sample_right(use_s)
	return (pos - p).dot(r)

func distance_to_centerline(pos: Vector3) -> float:
	var s := nearest_s(pos)
	var p := sample_point(s)
	return Vector2(pos.x - p.x, pos.z - p.z).length()

## Returns the current combined with the lateral distance to its center, or an empty dictionary.
func current_at(pos: Vector3, s: float, lateral: float, height_above_water: float) -> Dictionary:
	if height_above_water < -2.0 or height_above_water > 1.5:
		return {}
	# s may wrap around the seam. Handle by checking each current with wrapped delta.
	for c in currents:
		var run_len: float = c.s_end - c.s_start
		var rel: float = fposmod(s - c.s_start, total_length)
		if rel <= run_len:
			if absf(lateral - c.lateral_offset) <= c.half_width:
				return {"spec": c, "rel": rel, "run_length": run_len}
	return {}

func start_s() -> float:
	return wrap_s(-START_BACK_OFFSET)

func finish_gate() -> GateSpec:
	return gates[0]

func gate_by_id(id: String) -> GateSpec:
	for g in gates:
		if g.id == id:
			return g
	return null

static func format_ms(ms: int) -> String:
	var clamped := maxi(ms, 0)
	var minutes := clamped / 60000
	var seconds := (clamped % 60000) / 1000
	var millis := clamped % 1000
	return "%d:%02d.%03d" % [minutes, seconds, millis]

static func format_ms_short(ms: int) -> String:
	var clamped := maxi(ms, 0)
	var minutes := clamped / 60000
	var seconds := (clamped % 60000) / 1000
	var millis := clamped % 1000
	return "%d:%02d,%03d" % [minutes, seconds, millis]
