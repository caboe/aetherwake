shader_type spatial;
render_mode blend_mix, depth_draw_never, cull_back, diffuse_burley, specular_schlick_ggx, shadows_disabled;

#include "res://src/water/water_waves.gdshaderinc"

uniform float wave_time = 0.0;
uniform vec3 shallow_color : source_color = vec3(0.24, 0.80, 0.78);
uniform vec3 deep_color : source_color = vec3(0.016, 0.115, 0.16);
uniform vec3 sky_tint : source_color = vec3(0.58, 0.78, 0.84);
uniform vec3 foam_color : source_color = vec3(0.90, 0.98, 0.98);
uniform sampler2D depth_tex : hint_depth_texture, filter_linear, repeat_disable;
uniform sampler2D reflection_tex : source_color, filter_linear, repeat_disable;
uniform sampler2D normal_a : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D normal_b : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D foam_noise : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform float refl_enabled = 1.0;
uniform float refl_strength = 1.0;
uniform float detail_strength = 1.0;
uniform float foam_amount = 1.0;
uniform float scroll_speed = 1.0;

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

	vec2 uv_a = p * 0.045 + vec2(wave_time * 0.018, wave_time * 0.011) * scroll_speed;
	vec2 uv_b = p * 0.110 + vec2(-wave_time * 0.013, wave_time * 0.021) * scroll_speed;
	vec3 na = texture(normal_a, uv_a).xyz * 2.0 - 1.0;
	vec3 nb = texture(normal_b, uv_b).xyz * 2.0 - 1.0;
	vec2 ripple = (na.xy * 0.70 + nb.xy * 0.45) * detail_strength;
	vec3 world_n = normalize(vec3(n_wave.x + ripple.x * 0.45, 1.0, n_wave.z + ripple.y * 0.45));
	NORMAL = normalize((VIEW_MATRIX * vec4(world_n, 0.0)).xyz);

	// Reconstruct the opaque scene depth in view space to estimate water thickness.
	float raw_depth = texture(depth_tex, SCREEN_UV).r;
	vec4 ndc = vec4(SCREEN_UV * 2.0 - 1.0, raw_depth, 1.0);
	vec4 scene_view = INV_PROJECTION_MATRIX * ndc;
	scene_view /= scene_view.w;
	float water_depth = max(0.0, VERTEX.z - scene_view.z);
	float depth_f = 1.0 - exp(-water_depth * 0.055);
	vec3 body = mix(shallow_color, deep_color, depth_f);

	vec3 to_cam = CAMERA_POSITION_WORLD - v_world_pos;
	vec3 view_dir = normalize(to_cam);
	float ndv = clamp(dot(view_dir, world_n), 0.0, 1.0);
	float fresnel = 0.035 + 0.965 * pow(1.0 - ndv, 5.0);
	float alpha = clamp(mix(0.18, 0.90, depth_f) + fresnel * 0.44, 0.0, 1.0);

	// Shore and rock foam: scene is close behind the surface.
	float foam_tex = texture(foam_noise, p * 0.105 + vec2(wave_time * 0.028, -wave_time * 0.019) * scroll_speed).r;
	float foam_tex2 = texture(foam_noise, p * 0.23 - vec2(wave_time * 0.021, wave_time * 0.012) * scroll_speed).r;
	float foam_field = foam_tex * 0.65 + foam_tex2 * 0.35;
	float shore_foam = smoothstep(1.9, 0.15, water_depth) * smoothstep(0.36, 0.72, foam_field);
	float crest_foam = smoothstep(0.34, 0.45, v_wave_h) * smoothstep(0.55, 0.9, foam_field) * 0.30;
	float foam = clamp((shore_foam * 0.95 + crest_foam) * foam_amount, 0.0, 1.0);

	// The reflected camera is a proper-handed mirror of the main camera rolled by
	// 180°, so its render ends up vertically flipped compared with the actual
	// planar mirror image. Flip the screen Y when sampling; without this the
	// water would show upright towers/rocks and a boat reflection in the sky.
	vec2 refl_uv = vec2(SCREEN_UV.x, 1.0 - SCREEN_UV.y) + vec2(world_n.x * 0.030, -world_n.z * 0.050) * (1.0 - ndv);
	refl_uv = clamp(refl_uv, vec2(0.002), vec2(0.998));
	vec3 refl_col = sky_tint;
	if (refl_enabled > 0.5) {
		refl_col = texture(reflection_tex, refl_uv).rgb;
	}
	float refl_mix = fresnel * clamp(refl_strength, 0.0, 1.0) * 0.80;
	float fallback = (1.0 - refl_enabled) * fresnel * 0.30;

	vec3 col = mix(body, foam_color, foam * 0.85);
	ALBEDO = col;
	ALPHA = clamp(alpha + foam * 0.45 + refl_mix * 0.36, 0.0, 1.0);
	// Glossy reflections come from the controlled planar reflection texture; disabling
	// the raw directional-light specular here prevents a blown-out sun glint.
	ROUGHNESS = 0.18;
	METALLIC = 0.0;
	SPECULAR = 0.0;
	EMISSION = refl_col * vec3(0.90, 0.96, 1.0) * (refl_mix * 0.76) + sky_tint * fallback + foam_color * foam * 0.45;
}
