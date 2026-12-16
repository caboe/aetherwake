extends RefCounted
class_name Quality
## Shared quality presets used by Settings, World, Water and UI.

const ORDER := ["low", "medium", "high"]
const PRESETS := {
	"high": {
		"label": "Hoch",
		"render_scale": 1.0,
		"msaa": 1, # Viewport.MSAA_2X
		"fxaa": true,
		"water_mesh": 2,
		"reflection_scale": 0.5,
		"shadow_size": 4096,
		"shadow_splits": 4,
		"ssao": true,
		"volumetric": true,
		"particles": 1.0,
		"underwater_fx": 2,
	},
	"medium": {
		"label": "Mittel",
		"render_scale": 1.0,
		"msaa": 0,
		"fxaa": true,
		"water_mesh": 1,
		"reflection_scale": 0.35,
		"shadow_size": 2048,
		"shadow_splits": 2,
		"ssao": true,
		"volumetric": false,
		"particles": 0.65,
		"underwater_fx": 1,
	},
	"low": {
		"label": "Niedrig",
		"render_scale": 0.75,
		"msaa": 0,
		"fxaa": true,
		"water_mesh": 0,
		"reflection_scale": 0.0,
		"shadow_size": 1024,
		"shadow_splits": 2,
		"ssao": false,
		"volumetric": false,
		"particles": 0.35,
		"underwater_fx": 0,
	},
}

static func level(key: String) -> int:
	var idx: int = ORDER.find(key)
	return idx if idx >= 0 else 2

static func preset(key: String) -> Dictionary:
	return PRESETS.get(key, PRESETS["high"])
