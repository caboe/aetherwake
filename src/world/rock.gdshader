shader_type spatial;
global uniform float aether_reflection_clip;
render_mode diffuse_burley, specular_schlick_ggx;

uniform sampler2D base_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D normal_tex : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D rough_tex : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform sampler2D glow_tex : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform vec3 tint_a : source_color = vec3(0.80, 0.54, 0.48);
uniform vec3 tint_b : source_color = vec3(0.98, 0.72, 0.58);
uniform vec3 deep_tint : source_color = vec3(0.035, 0.10, 0.13);
uniform vec3 glow_color : source_color = vec3(0.14, 0.86, 1.0);
uniform float glow_strength = 0.0;
uniform float triplanar_scale = 0.075;
uniform float normal_strength = 0.55;
uniform float wet_height = 1.8;
uniform float color_boost = 1.20;

varying vec3 v_world_pos;
varying vec3 v_world_normal;

void vertex() {
	vec3 wp = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	v_world_pos = wp;
	v_world_normal = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
}

void fragment() {
	if (aether_reflection_clip > 0.5 && CAMERA_POSITION_WORLD.y < 0.0 && v_world_pos.y < 0.0) {
		discard;
	}
	vec3 wn = normalize(v_world_normal);
	vec3 bw = pow(abs(wn), vec3(4.0));
	bw /= (bw.x + bw.y + bw.z + 0.0001);
	vec2 uvx = v_world_pos.zy * triplanar_scale;
	vec2 uvy = v_world_pos.xz * triplanar_scale;
	vec2 uvz = v_world_pos.xy * triplanar_scale;
	vec3 cx = texture(base_tex, uvx).rgb;
	vec3 cy = texture(base_tex, uvy).rgb;
	vec3 cz = texture(base_tex, uvz).rgb;
	vec3 c = cx * bw.x + cy * bw.y + cz * bw.z;
	float rx = texture(rough_tex, uvx).r;
	float ry = texture(rough_tex, uvy).r;
	float rz = texture(rough_tex, uvz).r;
	float rough = rx * bw.x + ry * bw.y + rz * bw.z;
	vec3 nx = texture(normal_tex, uvx).xyz * 2.0 - 1.0;
	vec3 ny = texture(normal_tex, uvy).xyz * 2.0 - 1.0;
	vec3 nz = texture(normal_tex, uvz).xyz * 2.0 - 1.0;

	float strata = 0.5 + 0.5 * sin(v_world_pos.y * 0.62 + c.r * 4.0 + v_world_pos.x * 0.036 + v_world_pos.z * 0.028);
	vec3 tint = mix(tint_a, tint_b, clamp(0.30 + 0.42 * strata + (c.r - 0.5) * 0.55, 0.0, 1.0));
	vec3 col = c * tint * color_boost;

	float wet = smoothstep(wet_height, 0.05, v_world_pos.y);
	col *= mix(1.0, 0.58, wet);
	float underwater = clamp(-v_world_pos.y / 35.0, 0.0, 1.0);
	col = mix(col, deep_tint, underwater * 0.52);

	vec3 offset = vec3(nx.x, 0.0, nx.y) * bw.x + vec3(ny.x, 0.0, ny.y) * bw.y + vec3(nz.x, nz.y, 0.0) * bw.z;
	vec3 wn_pert = normalize(wn + offset * normal_strength);
	NORMAL = normalize((VIEW_MATRIX * vec4(wn_pert, 0.0)).xyz);

	ALBEDO = col;
	ROUGHNESS = clamp(0.64 + (rough - 0.5) * 0.42 - wet * 0.22, 0.22, 0.97);
	METALLIC = 0.0;
	SPECULAR = 0.30;

	if (glow_strength > 0.001) {
		vec2 guv = vec2(v_world_pos.x * 0.055 + v_world_pos.z * 0.031, v_world_pos.y * 0.13);
		float g = texture(glow_tex, guv).r;
		float veil = texture(glow_tex, guv * 0.47 + vec2(TIME * 0.008, -TIME * 0.006)).r;
		float veins = smoothstep(0.62, 0.80, g * 0.7 + veil * 0.3);
		float shimmer = 0.62 + 0.38 * sin(v_world_pos.x * 0.35 + v_world_pos.z * 0.22 + v_world_pos.y * 0.7 - TIME * 0.9);
		float underwater_gain = mix(0.75, 1.35, clamp(-v_world_pos.y / 40.0, 0.0, 1.0));
		float glow = veins * clamp(shimmer, 0.0, 1.0) * underwater_gain * glow_strength;
		col = mix(col, col * 0.72, clamp(glow, 0.0, 1.0));
		ALBEDO = col;
		EMISSION = glow_color * glow;
	}
}
