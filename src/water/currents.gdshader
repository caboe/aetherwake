shader_type spatial;
render_mode blend_add, depth_draw_never, cull_disabled, unshaded, shadows_disabled, fog_disabled;

#include "res://src/water/water_waves.gdshaderinc"

uniform float wave_time = 0.0;
uniform vec3 color : source_color = vec3(0.16, 0.94, 0.84);
uniform float opacity = 0.62;

varying vec3 v_world_pos;

void vertex() {
	vec3 wp = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	float h = wave_height(wp.xz, wave_time);
	VERTEX.y += h;
	v_world_pos = vec3(wp.x, h, wp.z);
}

void fragment() {
	float u = UV.x;
	float v = UV.y;
	float edge = smoothstep(0.0, 0.24, u) * smoothstep(1.0, 0.76, u);
	float flow = v * 2.6 - wave_time * 1.35;
	float streak = smoothstep(0.50, 0.94, 0.5 + 0.5 * sin(flow * 6.28318 + (u - 0.5) * 5.0));
	float chevron = smoothstep(0.62, 0.94, 0.5 + 0.5 * sin((v * 1.9 - wave_time * 0.85) * 6.28318 + u * 3.4));
	float centre = 1.0 - abs(u - 0.5) * 0.85;
	float a = edge * (streak * 0.72 + chevron * 0.35) * opacity * centre;
	ALBEDO = color * 1.8;
	ALPHA = clamp(a, 0.0, 1.0);
	EMISSION = color * 1.5;
}
