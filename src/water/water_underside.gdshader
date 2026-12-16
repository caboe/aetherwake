shader_type spatial;
render_mode blend_mix, depth_draw_never, cull_front, unshaded, shadows_disabled;

#include "res://src/water/water_waves.gdshaderinc"

uniform float wave_time = 0.0;
uniform vec3 window_zenith : source_color = vec3(0.36, 0.72, 0.84);
uniform vec3 window_horizon : source_color = vec3(0.84, 0.88, 0.80);
uniform vec3 tir_color : source_color = vec3(0.035, 0.24, 0.28);
uniform vec3 tir_glow : source_color = vec3(0.10, 0.48, 0.50);
uniform sampler2D normal_a : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D normal_b : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D caustic_tex : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform float detail_strength = 1.0;

varying vec3 v_world_pos;
varying float v_wave_h;

void vertex() {
	vec3 wp = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	float h = wave_height(wp.xz, wave_time);
	VERTEX.y += h;
	v_wave_h = h;
	v_world_pos = vec3(wp.x, h, wp.z);
}

void fragment() {
	vec2 p = v_world_pos.xz;
	vec3 n_wave = wave_normal(p, wave_time);
	vec2 uv_a = p * 0.050 + vec2(wave_time * 0.014, wave_time * 0.010);
	vec2 uv_b = p * 0.125 + vec2(-wave_time * 0.011, wave_time * 0.016);
	vec3 na = texture(normal_a, uv_a).xyz * 2.0 - 1.0;
	vec3 nb = texture(normal_b, uv_b).xyz * 2.0 - 1.0;
	vec2 ripple = (na.xy * 0.7 + nb.xy * 0.5) * detail_strength;
	vec3 n = normalize(vec3(n_wave.x + ripple.x * 0.6, 1.0, n_wave.z + ripple.y * 0.6));

	vec3 ray_up = normalize(v_world_pos - CAMERA_POSITION_WORLD);
	// Looking upward through the interface: cos angle to the normal.
	float cos_up = clamp(dot(ray_up, n), 0.0, 1.0);
	float caustic = texture(caustic_tex, p * 0.035 + vec2(wave_time * 0.012, -wave_time * 0.009)).r;
	float window = smoothstep(0.60, 0.78, cos_up + (caustic - 0.5) * 0.08);
	float horizon_mix = pow(1.0 - cos_up, 2.2);

	vec3 window_col = mix(window_zenith, window_horizon, horizon_mix);
	window_col += vec3(1.0, 0.86, 0.62) * smoothstep(0.88, 0.99, cos_up) * 0.25;
	vec3 tir = mix(tir_color, tir_glow, clamp(cos_up * 1.3 - 0.15 + (caustic - 0.5) * 0.35, 0.0, 1.0));
	tir *= 0.72 + 0.28 * caustic;

	vec3 col = mix(tir, window_col, window);
	col += vec3(0.60, 0.88, 0.90) * pow(max(cos_up, 0.0), 24.0) * 0.25;
	float foam_hint = smoothstep(0.36, 0.45, v_wave_h) * smoothstep(0.55, 0.9, texture(caustic_tex, p * 0.11 + wave_time * 0.01).r) * 0.2;

	ALBEDO = col;
	ALPHA = clamp(mix(0.90, 0.82, window) + foam_hint, 0.0, 1.0);
	EMISSION = col * 0.35 + vec3(0.025, 0.08, 0.085) * window;
}
