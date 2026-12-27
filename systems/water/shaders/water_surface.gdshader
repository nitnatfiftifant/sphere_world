shader_type spatial;
render_mode blend_mix, cull_disabled, depth_draw_never, diffuse_burley, specular_schlick_ggx;

// Forward+ screen buffers. The opaque depth buffer is used for actual
// water/terrain and water/object intersection foam, not a Fresnel fake.
uniform sampler2D screen_texture : hint_screen_texture, repeat_disable, filter_linear_mipmap;
uniform sampler2D depth_texture : hint_depth_texture, repeat_disable, filter_nearest;

uniform vec4 deep_water_color : source_color = vec4(0.012, 0.095, 0.125, 1.0);
uniform vec4 shallow_water_color : source_color = vec4(0.035, 0.29, 0.31, 1.0);
uniform vec4 reflection_tint : source_color = vec4(0.38, 0.62, 0.66, 1.0);
uniform vec4 foam_color : source_color = vec4(0.78, 0.91, 0.88, 1.0);

uniform float water_opacity : hint_range(0.05, 0.98, 0.01) = 0.84;
uniform float refraction_strength : hint_range(0.0, 0.025, 0.0005) = 0.006;
uniform float refraction_mix : hint_range(0.0, 1.0, 0.01) = 0.42;
uniform float wave_scale : hint_range(0.01, 1.5, 0.01) = 0.18;
uniform float wave_speed : hint_range(0.0, 1.5, 0.01) = 0.22;
uniform float wave_normal_strength : hint_range(0.0, 3.0, 0.01) = 1.25;
uniform float wave_height : hint_range(0.0, 0.2, 0.001) = 0.055;
uniform float roughness : hint_range(0.02, 0.6, 0.01) = 0.075;
uniform float specular_strength : hint_range(0.0, 1.0, 0.01) = 0.95;
uniform float fresnel_reflection : hint_range(0.0, 1.0, 0.01) = 0.28;

uniform float shallow_depth : hint_range(0.05, 8.0, 0.05) = 2.2;
uniform float foam_inner_distance : hint_range(0.0, 1.0, 0.01) = 0.04;
uniform float foam_outer_distance : hint_range(0.05, 3.0, 0.01) = 0.72;
uniform float foam_noise_scale : hint_range(0.05, 4.0, 0.01) = 0.65;
uniform float foam_breakup : hint_range(0.0, 1.0, 0.01) = 0.62;
uniform float foam_strength : hint_range(0.0, 1.0, 0.01) = 0.9;

varying vec3 water_world_position;
varying vec3 water_world_normal;


float hash21(vec2 p) {
	p = fract(p * vec2(123.34, 456.21));
	p += dot(p, p + 45.32);
	return fract(p.x * p.y);
}


float noise2(vec2 p) {
	vec2 cell = floor(p);
	vec2 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	float a = hash21(cell);
	float b = hash21(cell + vec2(1.0, 0.0));
	float c = hash21(cell + vec2(0.0, 1.0));
	float d = hash21(cell + vec2(1.0, 1.0));
	return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}


float fbm(vec2 p) {
	float value = 0.0;
	float amplitude = 0.5;
	for (int octave = 0; octave < 4; octave++) {
		value += noise2(p) * amplitude;
		p = p * 2.03 + vec2(17.1, 9.2);
		amplitude *= 0.5;
	}
	return value;
}


float wave_field(vec2 p) {
	float t = TIME * wave_speed;
	vec2 flow_a = p * wave_scale + vec2(t * 0.73, -t * 0.39);
	vec2 flow_b = p * (wave_scale * 2.31) + vec2(-t * 0.31, t * 0.57);
	vec2 flow_c = p * (wave_scale * 4.9) + vec2(t * 0.18, t * 0.22);
	float a = fbm(flow_a);
	float b = fbm(flow_b);
	float c = fbm(flow_c);
	return ((a - 0.5) * 0.62 + (b - 0.5) * 0.28 + (c - 0.5) * 0.10) * wave_height;
}


float linear_scene_depth(vec2 uv) {
	float raw_depth = textureLod(depth_texture, uv, 0.0).r;
	// Godot 4.x uses reverse-Z in Forward+: zero is the far/clear value.
	if (raw_depth <= 0.000001) {
		return 100000.0;
	}
	vec4 view_position = INV_PROJECTION_MATRIX * vec4(uv * 2.0 - 1.0, raw_depth, 1.0);
	return max(-view_position.z / view_position.w, 0.0);
}


void vertex() {
	water_world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	water_world_normal = normalize(MODEL_NORMAL_MATRIX * NORMAL);
}


void fragment() {
	vec3 base_normal = normalize(water_world_normal);
	vec3 reference_axis = abs(base_normal.y) < 0.94
		? vec3(0.0, 1.0, 0.0)
		: vec3(1.0, 0.0, 0.0);
	vec3 tangent = normalize(cross(reference_axis, base_normal));
	vec3 bitangent = normalize(cross(base_normal, tangent));
	vec2 water_coords = vec2(dot(water_world_position, tangent), dot(water_world_position, bitangent));

	// Derivatives of a multi-scale moving noise field produce smooth, non-banded
	// water normals. No UVs or hand-authored normal maps are required.
	float derivative_step = 0.08;
	float height_u = (wave_field(water_coords + vec2(derivative_step, 0.0))
		- wave_field(water_coords - vec2(derivative_step, 0.0))) / (2.0 * derivative_step);
	float height_v = (wave_field(water_coords + vec2(0.0, derivative_step))
		- wave_field(water_coords - vec2(0.0, derivative_step))) / (2.0 * derivative_step);
	vec3 normal_world = normalize(
		base_normal
		- tangent * height_u * wave_normal_strength
		- bitangent * height_v * wave_normal_strength
	);
	vec3 normal_view = normalize((VIEW_MATRIX * vec4(normal_world, 0.0)).xyz);
	if (dot(normal_view, VIEW) < 0.0) {
		normal_view = -normal_view;
	}
	NORMAL = normal_view;

	float view_depth = max(-VERTEX.z, 0.001);
	float scene_depth = linear_scene_depth(SCREEN_UV);
	float thickness = max(scene_depth - view_depth, 0.0);
	float shallow = 1.0 - smoothstep(0.0, shallow_depth, thickness);

	float facing = clamp(dot(normalize(normal_view), normalize(VIEW)), 0.0, 1.0);
	float fresnel = pow(1.0 - facing, 5.0);

	// Refraction uses the opaque scene behind the water. Its strength is reduced
	// in deep water so the surface does not look like a warped glass sheet.
	vec2 refracted_uv = clamp(
		SCREEN_UV + normal_view.xy * refraction_strength * (0.25 + 0.75 * fresnel),
		vec2(0.001),
		vec2(0.999)
	);
	vec3 refracted_scene = textureLod(screen_texture, refracted_uv, 0.0).rgb;
	float refract_amount = refraction_mix * (1.0 - exp(-thickness * 0.55));
	vec3 base_water = mix(deep_water_color.rgb, shallow_water_color.rgb, shallow);
	vec3 surface_color = mix(base_water, refracted_scene, clamp(refract_amount, 0.0, 0.55));
	vec3 edge_reflection = reflection_tint.rgb * fresnel * fresnel_reflection;
	
	// Contact foam is based on the depth difference between the water surface
	// and opaque terrain/objects behind it. It is not derived from Fresnel.
	float contact_band = 1.0 - smoothstep(foam_inner_distance, foam_outer_distance, thickness);
	float foam_noise = fbm(water_coords * foam_noise_scale + vec2(TIME * 0.025, -TIME * 0.018));
	float foam_threshold = mix(0.36, 0.66, foam_breakup);
	float foam_pattern = smoothstep(foam_threshold - 0.10, foam_threshold + 0.10, foam_noise);
	float contact_foam = clamp(contact_band * foam_pattern * foam_strength, 0.0, 1.0);

	ALBEDO = mix(surface_color + edge_reflection, foam_color.rgb, contact_foam);
	METALLIC = 0.0;
	ROUGHNESS = mix(roughness, min(0.42, roughness + 0.16), foam_noise * 0.25);
	SPECULAR = specular_strength;
	ALPHA = mix(water_opacity, 0.97, contact_foam);
}
