shader_type spatial;
render_mode blend_mix, depth_draw_always, cull_back, diffuse_burley, specular_schlick_ggx, shadows_disabled;

uniform vec3 tint : source_color = vec3(0.03, 0.09, 0.12);
uniform vec3 sheen : source_color = vec3(0.35, 0.72, 0.82);
uniform float base_alpha = 0.72;
uniform float fresnel_power = 3.0;
uniform float fresnel_alpha = 0.26;
uniform float roughness = 0.05;
uniform float metallic = 0.35;
uniform float sheen_strength = 0.32;
uniform float inner_glow = 0.10;

void fragment() {
	float ndv = clamp(dot(normalize(NORMAL), normalize(VIEW)), 0.0, 1.0);
	float fres = pow(1.0 - ndv, fresnel_power);
	ALBEDO = tint;
	ALPHA = clamp(base_alpha + fres * fresnel_alpha, 0.0, 1.0);
	ROUGHNESS = roughness;
	METALLIC = metallic;
	SPECULAR = 0.8;
	EMISSION = sheen * (fres * sheen_strength + inner_glow);
}
