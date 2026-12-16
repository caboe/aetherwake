shader_type spatial;
render_mode blend_mix, depth_draw_never, cull_disabled, unshaded, shadows_disabled;

uniform sampler2D foam_tex : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform float fx_time = 0.0;
uniform float opacity = 0.9;
uniform vec3 tint : source_color = vec3(0.86, 0.97, 0.98);

void fragment() {
	float edge = smoothstep(0.0, 0.24, UV.x) * smoothstep(1.0, 0.76, UV.x);
	float age = clamp(UV.y, 0.0, 1.0);
	float n1 = texture(foam_tex, vec2(UV.x * 1.7 + 0.13, UV.y * 3.1 - fx_time * 0.035)).r;
	float n2 = texture(foam_tex, vec2(UV.x * 0.7 - 0.21, UV.y * 1.4 + fx_time * 0.02)).r;
	float body = smoothstep(0.28, 0.80, n1 * 0.62 + n2 * 0.38);
	float fade = (1.0 - smoothstep(0.40, 1.0, age)) * smoothstep(0.0, 0.05, age);
	float a = edge * body * fade * opacity;
	ALBEDO = tint;
	ALPHA = clamp(a, 0.0, 1.0);
	EMISSION = tint * 0.25 * a;
}
