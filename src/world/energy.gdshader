shader_type spatial;
global uniform float aether_reflection_clip;
render_mode blend_add, depth_draw_never, cull_disabled, unshaded, shadows_disabled, fog_disabled;

uniform vec3 color : source_color = vec3(0.10, 0.86, 1.0);
uniform float energy = 2.2;
uniform float band_scale = 0.45;
uniform float band_speed = 1.1;
uniform float scan_speed = 2.0;
uniform float base_level = 0.45;
uniform float pulse_with_time = 1.0;

varying vec3 v_world_pos;

void vertex() {
	v_world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	if (aether_reflection_clip > 0.5 && CAMERA_POSITION_WORLD.y < 0.0 && v_world_pos.y < 0.0) {
		discard;
	}
	float wave = 0.5 + 0.5 * sin((v_world_pos.x + v_world_pos.z) * band_scale * 6.28318 + v_world_pos.y * 0.8 - TIME * band_speed * 2.0);
	float scan = 0.72 + 0.28 * sin(TIME * scan_speed + v_world_pos.y * 3.0);
	float pulse = mix(1.0, 0.82 + 0.18 * sin(TIME * 2.2), pulse_with_time);
	float brightness = (base_level + (1.0 - base_level) * smoothstep(0.25, 0.85, wave)) * scan * pulse;
	ALBEDO = color * energy * brightness;
	ALPHA = clamp(brightness, 0.0, 1.0);
	EMISSION = color * energy * brightness;
}
