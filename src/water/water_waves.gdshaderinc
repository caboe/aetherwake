// Shared by water.gdshader and water_underside.gdshader.
// Constants mirror src/water/wave_field.gd exactly.

float wave_height(vec2 p, float t) {
	float h = 0.0;
	h += 0.220 * sin(dot(vec2(0.8645, 0.5026), p) * 0.14960 - 1.2114 * t + 0.3);
	h += 0.130 * sin(dot(vec2(-0.3489, 0.9371), p) * 0.23271 - 1.5109 * t + 1.7);
	h += 0.070 * sin(dot(vec2(0.5524, -0.8336), p) * 0.36960 - 1.9041 * t + 4.1);
	h += 0.035 * sin(dot(vec2(-0.9207, -0.3903), p) * 0.66139 - 2.5472 * t + 2.4);
	return h;
}

vec2 wave_gradient(vec2 p, float t) {
	vec2 g = vec2(0.0);
	g += vec2(0.8645, 0.5026) * (0.220 * 0.14960 * cos(dot(vec2(0.8645, 0.5026), p) * 0.14960 - 1.2114 * t + 0.3));
	g += vec2(-0.3489, 0.9371) * (0.130 * 0.23271 * cos(dot(vec2(-0.3489, 0.9371), p) * 0.23271 - 1.5109 * t + 1.7));
	g += vec2(0.5524, -0.8336) * (0.070 * 0.36960 * cos(dot(vec2(0.5524, -0.8336), p) * 0.36960 - 1.9041 * t + 4.1));
	g += vec2(-0.9207, -0.3903) * (0.035 * 0.66139 * cos(dot(vec2(-0.9207, -0.3903), p) * 0.66139 - 2.5472 * t + 2.4));
	return g;
}

vec3 wave_normal(vec2 p, float t) {
	vec2 g = wave_gradient(p, t);
	return normalize(vec3(-g.x, 1.0, -g.y));
}
