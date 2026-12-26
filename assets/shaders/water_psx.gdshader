shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_back;

uniform vec3 shallow_color : source_color = vec3(0.08, 0.42, 0.48);
uniform vec3 deep_color : source_color = vec3(0.02, 0.14, 0.24);
uniform vec3 foam_color : source_color = vec3(0.75, 0.85, 0.88);

uniform float alpha_shallow : hint_range(0.0, 1.0, 0.05) = 0.55;
uniform float alpha_deep : hint_range(0.0, 1.0, 0.05) = 0.92;
uniform float roughness : hint_range(0.0, 1.0, 0.05) = 0.25;

uniform sampler2D water_noise_1 : filter_nearest, repeat_enable;
uniform sampler2D water_noise_2 : filter_nearest, repeat_enable;
uniform sampler2D foam_texture : source_color, filter_nearest, repeat_enable;
uniform bool use_foam_texture = false;

uniform sampler2D depth_tex : hint_depth_texture, repeat_disable, filter_nearest;

uniform float uv_scale : hint_range(1.0, 512.0, 1.0) = 160.0;
uniform float pixel_density : hint_range(8.0, 128.0, 4.0) = 32.0;
uniform float time_scale : hint_range(0.0, 5.0, 0.05) = 0.35;
uniform float psx_fps_snap : hint_range(0.0, 30.0, 1.0) = 10.0;

uniform float depth_distance : hint_range(0.1, 20.0, 0.1) = 4.0;
uniform float foam_width : hint_range(0.05, 5.0, 0.05) = 0.85;
uniform float foam_intensity : hint_range(0.0, 1.0, 0.05) = 0.8;
uniform float shore_fade_distance : hint_range(0.05, 5.0, 0.05) = 0.6;
uniform float color_bands : hint_range(2.0, 16.0, 1.0) = 6.0;

vec2 snap_uv(vec2 uv, float density) {
	return floor(uv * density) / density;
}

void fragment() {
	float t = TIME * time_scale;
	if (psx_fps_snap > 0.5) {
		t = floor(t * psx_fps_snap) / psx_fps_snap;
	}

	vec2 base_uv = UV * uv_scale;
	vec2 uv1 = snap_uv(base_uv + vec2(t * 0.18, t * 0.11), pixel_density);
	vec2 uv2 = snap_uv(base_uv * 1.35 + vec2(-t * 0.14, t * 0.16), pixel_density);

	float n1 = texture(water_noise_1, uv1).r;
	float n2 = texture(water_noise_2, uv2).r;
	float wave = (n1 + n2) * 0.5;

	// Глубина под поверхностью воды
	float depth_r = textureLod(depth_tex, SCREEN_UV, 0.0).r;
	vec4 world_pos = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, depth_r, 1.0);
	world_pos.xyz /= world_pos.w;
	float depth_diff = max(0.0, VERTEX.z - world_pos.z);

	float depth_factor = clamp(depth_diff / max(depth_distance, 0.01), 0.0, 1.0);
	// Полосатый PSX-переход глубины + рябь
	float banded_depth = floor((depth_factor + (wave - 0.5) * 0.18) * color_bands) / color_bands;
	banded_depth = clamp(banded_depth, 0.0, 1.0);

	vec3 water_col = mix(shallow_color, deep_color, banded_depth);
	// Лёгкие пиксельные блики/рябь на поверхности
	float ripple_highlight = step(0.68, wave);
	water_col += vec3(0.06, 0.09, 0.10) * ripple_highlight;

	// Береговая пена (foam)
	float foam_zone = 1.0 - smoothstep(0.0, foam_width, depth_diff);
	float foam_noise = use_foam_texture ? texture(foam_texture, uv1).r : n1;
	float foam_edge = step(0.45, foam_noise + foam_zone * 0.65) * foam_zone;
	water_col = mix(water_col, foam_color, foam_edge * foam_intensity);

	float shore_alpha = smoothstep(0.0, shore_fade_distance, depth_diff);
	float base_alpha = mix(alpha_shallow, alpha_deep, depth_factor);
	float final_alpha = clamp(mix(base_alpha, 0.95, foam_edge * foam_intensity) * shore_alpha, 0.0, 1.0);

	ALBEDO = water_col;
	ROUGHNESS = roughness;
	SPECULAR = 0.25;
	ALPHA = final_alpha;
}
