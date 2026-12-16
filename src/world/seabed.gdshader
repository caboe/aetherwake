shader_type spatial;
global uniform float aether_reflection_clip;
render_mode diffuse_burley, specular_schlick_ggx;

uniform sampler2D sand_base : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D sand_normal : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D rock_base : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D caustic_tex : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform vec2 sand_scale = vec2(0.085, 0.085);
uniform vec2 caustic_scale = vec2(0.030, 0.030);
uniform vec3 deep_tint : source_color = vec3(0.035, 0.10, 0.13);
uniform vec3 rock_tint : source_color = vec3(0.50, 0.42, 0.40);

varying vec3 v_world_pos;
varying vec3 v_world_normal;

void vertex() {
	v_world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	v_world_normal = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
}

void fragment() {
	if (aether_reflection_clip > 0.5 && CAMERA_POSITION_WORLD.y < 0.0 && v_world_pos.y < 0.0) {
		discard;
	}
	vec3 wn = normalize(v_world_normal);
	float slope = 1.0 - clamp(wn.y, 0.0, 1.0);
	vec2 uv = v_world_pos.xz * sand_scale;
	vec3 sand = texture(sand_base, uv).rgb;
	vec3 nrm = texture(sand_normal, uv).xyz * 2.0 - 1.0;
	vec3 rock = texture(rock_base, uv * 0.45 + vec2(0.37, 0.11)).rgb * rock_tint;
	float depth = clamp(-v_world_pos.y, 0.0, 135.0);
	float rockiness = smoothstep(0.22, 0.55, slope);
	rockiness = max(rockiness, smoothstep(24.0, 60.0, depth) * 0.7);
	vec3 col = mix(sand * vec3(1.02, 0.95, 0.84), rock, rockiness);
	/// Natural color absorption with depth.
	col *= mix(1.0, 0.38, clamp(depth / 70.0, 0.0, 1.0));
	col = mix(col, deep_tint, clamp(depth / 110.0, 0.0, 1.0) * 0.55);

	vec2 cuv = v_world_pos.xz * caustic_scale + vec2(TIME * 0.010, TIME * 0.006);
	float c1 = texture(caustic_tex, cuv).r;
	float c2 = texture(caustic_tex, cuv * 1.37 + vec2(-TIME * 0.007, TIME * 0.004)).r;
	float caust = clamp(c1 * 0.65 + c2 * 0.35, 0.0, 1.0);
	float caust_mask = exp(-depth * 0.040) * smoothstep(0.30, 0.78, caust) * (1.0 - rockiness * 0.45);

	col += vec3(0.60, 0.92, 0.86) * caust_mask * 0.42;

	vec3 wn_pert = normalize(wn + vec3(nrm.x, 0.0, nrm.y) * 0.42 * (1.0 - rockiness * 0.7));
	NORMAL = normalize((VIEW_MATRIX * vec4(wn_pert, 0.0)).xyz);
	ALBEDO = col;
	ROUGHNESS = 0.90;
	METALLIC = 0.0;
	SPECULAR = 0.22;
	EMISSION = vec3(0.28, 0.70, 0.66) * caust_mask * 0.22;
}
