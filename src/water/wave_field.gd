extends RefCounted
class_name WaveField
## Analytic wave field shared with the water shaders.
## The shader include water_waves.gdshaderinc contains the exact same constants.
## Signs are vertical-only (no horizontal Gerstner displacement) so the CPU
## height used by the boat physics matches the rendered surface.

const WAVES := [
	{"dir": Vector2(0.8645, 0.5026), "k": 0.14960, "omega": 1.2114, "amp": 0.22, "phase": 0.3},
	{"dir": Vector2(-0.3489, 0.9371), "k": 0.23271, "omega": 1.5109, "amp": 0.13, "phase": 1.7},
	{"dir": Vector2(0.5524, -0.8336), "k": 0.36960, "omega": 1.9041, "amp": 0.07, "phase": 4.1},
	{"dir": Vector2(-0.9207, -0.3903), "k": 0.66139, "omega": 2.5472, "amp": 0.035, "phase": 2.4},
]

func height(x: float, z: float, t: float) -> float:
	var h := 0.0
	for w in WAVES:
		var dir: Vector2 = w.dir
		h += float(w.amp) * sin(float(w.k) * (dir.x * x + dir.y * z) - float(w.omega) * t + float(w.phase))
	return h

func height_at(pos: Vector3, t: float) -> float:
	return height(pos.x, pos.z, t)

func gradient(x: float, z: float, t: float) -> Vector2:
	var g := Vector2.ZERO
	for w in WAVES:
		var dir: Vector2 = w.dir
		var phase: float = float(w.k) * (dir.x * x + dir.y * z) - float(w.omega) * t + float(w.phase)
		g += dir * (float(w.amp) * float(w.k) * cos(phase))
	return g

func normal(x: float, z: float, t: float) -> Vector3:
	var g := gradient(x, z, t)
	return Vector3(-g.x, 1.0, -g.y).normalized()

static func make_normal_texture(size: int, seed_value: int) -> ImageTexture:
	# Procedural fallback normal map used when generated texture files are missing.
	var rng := RandomNumberGenerator.new()
	rng.seed = seed_value
	var img := Image.create(size, size, false, Image.FORMAT_RGB8)
	var noise := FastNoiseLite.new()
	noise.seed = seed_value
	noise.frequency = 0.045
	noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	noise.fractal_octaves = 3
	for y in size:
		for x in size:
			var e := 1.0
			var dx := noise.get_noise_2d(float(x) + e, float(y)) - noise.get_noise_2d(float(x) - e, float(y))
			var dy := noise.get_noise_2d(float(x), float(y) + e) - noise.get_noise_2d(float(x), float(y) - e)
			var n := Vector3(-dx * 2.4, -dy * 2.4, 1.0).normalized()
			img.set_pixel(x, y, Color(n.x * 0.5 + 0.5, n.y * 0.5 + 0.5, n.z * 0.5 + 0.5))
	img.generate_mipmaps()
	return ImageTexture.create_from_image(img)
