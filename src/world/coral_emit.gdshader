shader_type spatial;
global uniform float aether_reflection_clip;
render_mode unshaded, cull_disabled;

uniform float energy = 1.5;
uniform float pulse_speed = 1.7;

varying vec3 v_world_pos;

void vertex() {
	v_world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	if (aether_reflection_clip > 0.5 && CAMERA_POSITION_WORLD.y < 0.0 && v_world_pos.y < 0.0) {
		discard;
	}
	vec3 cell = floor(v_world_pos * 0.085);
	float h = fract(sin(dot(cell.xz + cell.y * 0.37, vec2(12.9898, 78.233))) * 43758.5453);
	vec3 col;
	if (h < 0.36) {
		col = vec3(0.10, 0.86, 1.0);
	} else if (h < 0.68) {
		col = vec3(0.72, 0.30, 1.0);
	} else {
		col = vec3(1.0, 0.52, 0.20);
	}
	float pulse = 0.78 + 0.22 * sin(TIME * pulse_speed + v_world_pos.x * 0.25 + v_world_pos.y * 0.4 + v_world_pos.z * 0.18);
	float depth_boost = 1.0 + 0.25 * clamp(-v_world_pos.y / 60.0, 0.0, 1.0);
	ALBEDO = col * energy * pulse * depth_boost;
	EMISSION = col * energy * pulse * depth_boost * 0.6;
	ALPHA = 1.0;
}
