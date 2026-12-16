extends RefCounted
class_name SaveData
## Persistent best times, medals and the deepest dive record.

const DEFAULT_PATH := "user://records.cfg"
const MEDAL_RANK := {"bronze": 1, "silver": 2, "gold": 3}

var path: String = DEFAULT_PATH
var version: int = CourseLayout.COURSE_VERSION
var best_total_ms: int = 0
var best_lap_ms: int = 0
var best_medal: String = ""
var best_depth_m: float = 0.0

func _init(custom_path: String = DEFAULT_PATH) -> void:
	path = custom_path
	load_records()

func has_best_time() -> bool:
	return best_total_ms > 0

func load_records() -> void:
	version = CourseLayout.COURSE_VERSION
	best_total_ms = 0
	best_lap_ms = 0
	best_medal = ""
	best_depth_m = 0.0
	var cfg := ConfigFile.new()
	if cfg.load(path) != OK:
		return
	if int(cfg.get_value("lir_course", "version", -1)) != CourseLayout.COURSE_VERSION:
		return
	best_total_ms = maxi(0, int(cfg.get_value("lir_course", "best_total_ms", 0)))
	best_lap_ms = maxi(0, int(cfg.get_value("lir_course", "best_lap_ms", 0)))
	var medal: String = str(cfg.get_value("lir_course", "best_medal", ""))
	if MEDAL_RANK.has(medal):
		best_medal = medal
	best_depth_m = clampf(float(cfg.get_value("lir_course", "best_depth_m", 0.0)), 0.0, CourseLayout.DEPTH_LIMIT)

func save_records() -> bool:
	var cfg := ConfigFile.new()
	cfg.set_value("lir_course", "version", version)
	cfg.set_value("lir_course", "best_total_ms", best_total_ms)
	cfg.set_value("lir_course", "best_lap_ms", best_lap_ms)
	cfg.set_value("lir_course", "best_medal", best_medal)
	cfg.set_value("lir_course", "best_depth_m", best_depth_m)
	return cfg.save(path) == OK

func reset_to_defaults() -> void:
	best_total_ms = 0
	best_lap_ms = 0
	best_medal = ""
	best_depth_m = 0.0
	version = CourseLayout.COURSE_VERSION
	save_records()

func submit_race(result: Dictionary) -> Dictionary:
	var flags := {
		"new_best_total": false,
		"new_best_lap": false,
		"new_depth": false,
		"first_clear": best_total_ms <= 0,
		"previous_best_total_ms": best_total_ms,
		"previous_best_lap_ms": best_lap_ms,
	}
	var total: int = int(result.get("total_ms", 0))
	var lap: int = int(result.get("best_lap_ms", 0))
	var medal: String = str(result.get("medal", "bronze"))
	var depth: float = float(result.get("top_depth_m", 0.0))
	if total > 0 and (best_total_ms <= 0 or total < best_total_ms):
		best_total_ms = total
		flags["new_best_total"] = true
	if lap > 0 and (best_lap_ms <= 0 or lap < best_lap_ms):
		best_lap_ms = lap
		flags["new_best_lap"] = true
	if MEDAL_RANK.has(medal) and int(MEDAL_RANK[medal]) > int(MEDAL_RANK.get(best_medal, 0)):
		best_medal = medal
		flags["medal_upgraded"] = true
	if depth > best_depth_m + 0.05:
		best_depth_m = clampf(depth, 0.0, CourseLayout.DEPTH_LIMIT)
		flags["new_depth"] = true
	flags["best_total_ms"] = best_total_ms
	flags["best_lap_ms"] = best_lap_ms
	flags["best_medal"] = best_medal
	flags["best_depth_m"] = best_depth_m
	flags["saved"] = save_records()
	return flags

func update_depth(depth_m: float) -> bool:
	var clamped: float = clampf(depth_m, 0.0, CourseLayout.DEPTH_LIMIT)
	if clamped > best_depth_m + 0.05:
		best_depth_m = clamped
		save_records()
		return true
	return false

func medal_for_time(total_ms: int) -> String:
	if total_ms <= 0:
		return ""
	if total_ms <= CourseLayout.MEDAL_GOLD_MS:
		return "gold"
	if total_ms <= CourseLayout.MEDAL_SILVER_MS:
		return "silver"
	return "bronze"
