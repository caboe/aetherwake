shader_type spatial;
global uniform float aether_reflection_clip;
render_mode cull_disabled, diffuse_burley, specular_schlick_ggx;

uniform vec3 tint_a : source_color = vec3(0.09, 0.24, 0.18);
uniform vec3 tint_b : source_color = vec3(0.16, 0.36, 0.24);
uniform vec3 tip_glow : source_color = vec3(0.10, 0.55, 0.45);
uniform float sway_strength = 0.022;
uniform float sway_speed = 1.05;

varying vec3 v_world_pos;
varying float v_height_factor;

void vertex() {
	vec3 wp = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	v_world_pos = wp;
	float h = clamp(VERTEX.y * 0.075, 0.0, 1.4);
	v_height_factor = h;
	float phase = wp.x * 0.23 + wp.z * 0.19 + VERTEX.y * 0.22;
	VERTEX.x += sin(TIME * sway_speed + phase) * sway_strength * max(VERTEX.y, 0.0) * 1.6;
	VERTEX.z += cos(TIME * sway_speed * 0.83 + phase * 1.3) * sway_strength * max(VERTEX.y, 0.0) * 1.2;
}

void fragment() {
	if (aether_reflection_clip > 0.5 && CAMERA_POSITION_WORLD.y < 0.0 && v_world_pos.y < 0.0) {
		discard;
	}
	float blend = clamp(v_height_factor, 0.0, 1.0);
	vec3 col = mix(tint_a, tint_b, blend);
	float veins = 0.5 + 0.5 * sin(v_world_pos.y * 2.1 + v_world_pos.x * 0.5);
	ALBEDO = col * (0.85 + 0.2 * veins);
	ROUGHNESS = 0.62;
	METALLIC = 0.0;
	SPECULAR = 0.28;
	EMISSION = tip_glow * blend * blend * 0.22 * (0.7 + 0.3 * veins);
}
