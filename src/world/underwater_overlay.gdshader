shader_type canvas_item;

uniform sampler2D screen_tex : hint_screen_texture, filter_linear, repeat_disable;
uniform float strength : hint_range(0.0, 1.0) = 0.0;
uniform float depth_factor : hint_range(0.0, 1.0) = 0.0;
uniform vec3 tint_deep : source_color = vec3(0.035, 0.27, 0.33);
uniform vec3 tint_abyss : source_color = vec3(0.012, 0.045, 0.11);

void fragment() {
	vec2 uv = SCREEN_UV;
	float wob = 0.0019 * strength;
	vec2 offset = vec2(sin(uv.y * 43.0 + TIME * 1.65), cos(uv.x * 37.0 + TIME * 1.25)) * wob;
	vec3 col = texture(screen_tex, clamp(uv + offset, vec2(0.001), vec2(0.999))).rgb;
	vec3 tint = mix(tint_deep, tint_abyss, depth_factor);
	float d = distance(SCREEN_UV, vec2(0.5));
	float vig = smoothstep(0.32, 0.90, d);
	col = mix(col, col * vec3(0.68, 0.97, 1.0), strength * 0.22);
	col = mix(col, tint, strength * (0.055 + 0.15 * depth_factor));
	col *= 1.0 - strength * (0.13 + 0.32 * depth_factor) * vig;
	COLOR = vec4(col, 1.0);
}
