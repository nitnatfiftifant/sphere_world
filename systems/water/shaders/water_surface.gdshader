shader_type spatial;
render_mode blend_mix, depth_draw_always, cull_disabled, diffuse_burley, specular_schlick_ggx;

// Adapted from Renka's Stylized Forest Water Shader (MIT, 2026).
// SphereWorld changes: no global-Y assumptions, no planar vertex displacement,
// local-normal depth/foam/caustic projection. Screen/depth reads make this a
// transparent-pass material in Godot; SSR is not available for this shader.

group_uniforms Colors;
uniform vec4 shallow_color : source_color = vec4(0.055, 0.25, 0.29, 0.16);
uniform vec4 deep_color : source_color = vec4(0.006, 0.055, 0.075, 0.90);
uniform float depth_distance : hint_range(0.1, 80.0, 0.1) = 12.0;
uniform float beer_factor : hint_range(0.1, 5.0, 0.1) = 1.25;

group_uniforms Refraction_and_Caustics;
uniform float refraction_strength : hint_range(0.0, 0.5, 0.005) = 0.12;
uniform vec3 caustic_color : source_color = vec3(0.58, 0.88, 0.82);
uniform float caustic_strength : hint_range(0.0, 3.0, 0.05) = 0.9;
uniform float caustic_scale : hint_range(0.001, 4.0, 0.001) = 0.18;
uniform float caustic_speed : hint_range(0.01, 1.0, 0.01) = 0.12;
uniform float caustic_fade_depth : hint_range(0.5, 100.0, 0.5) = 24.0;

group_uniforms Foam;
uniform vec4 foam_color : source_color = vec4(0.76, 0.91, 0.88, 0.82);
uniform float foam_distance : hint_range(0.01, 8.0, 0.01) = 0.8;
uniform float foam_scale : hint_range(0.5, 30.0, 0.5) = 6.0;
uniform float foam_speed : hint_range(0.01, 2.0, 0.01) = 0.08;
uniform sampler2D foam_noise_texture : hint_default_white, filter_linear_mipmap, repeat_enable;

group_uniforms Surface_Waves;
uniform vec2 wave_speed = vec2(0.025, 0.018);
uniform float wave_scale : hint_range(0.5, 30.0, 0.5) = 4.5;
uniform sampler2D wave_noise_texture : hint_normal, filter_linear_mipmap, repeat_enable;
uniform float normal_strength : hint_range(0.0, 2.0, 0.05) = 0.55;

group_uniforms Surface_PBR;
uniform float roughness : hint_range(0.0, 1.0, 0.01) = 0.055;
uniform float metallic : hint_range(0.0, 1.0, 0.05) = 0.0;
uniform float specular_strength : hint_range(0.0, 1.0, 0.05) = 0.78;
uniform float fresnel_power : hint_range(0.5, 8.0, 0.1) = 3.2;
uniform vec3 fresnel_color : source_color = vec3(0.40, 0.67, 0.69);

uniform sampler2D depth_texture : hint_depth_texture, repeat_disable, filter_nearest;
uniform sampler2D screen_texture : hint_screen_texture, repeat_disable, filter_linear_mipmap;

varying vec3 surface_world_position_v;
varying vec3 surface_world_normal_v;
varying vec3 surface_axis_x_world_v;
varying vec3 surface_axis_z_world_v;
varying vec2 surface_uv_v;


vec3 reconstruct_view_pos(vec2 uv, float raw_depth, mat4 inverse_projection) {
	vec4 clip_position = vec4(uv * 2.0 - 1.0, raw_depth, 1.0);
	vec4 view_position = inverse_projection * clip_position;
	float safe_w = abs(view_position.w) < 0.000001 ? 0.000001 : view_position.w;
	return view_position.xyz / safe_w;
}


vec2 hash2(vec2 p) {
	return fract(sin(vec2(dot(p, vec2(127.1, 311.7)), dot(p, vec2(269.5, 183.3)))) * 43758.5453);
}


float voronoi_caustics(vec2 uv, float time_value) {
	vec2 cell = floor(uv);
	vec2 local_uv = fract(uv);
	float nearest_distance = 1.0;
	float second_distance = 1.0;
	for (int y = -1; y <= 1; y++) {
		for (int x = -1; x <= 1; x++) {
			vec2 neighbour = vec2(float(x), float(y));
			vec2 point = hash2(cell + neighbour);
			point = 0.5 + 0.5 * sin(time_value + 6.2831 * point);
			float distance_to_point = length(neighbour + point - local_uv);
			if (distance_to_point < nearest_distance) {
				second_distance = nearest_distance;
				nearest_distance = distance_to_point;
			} else if (distance_to_point < second_distance) {
				second_distance = distance_to_point;
			}
		}
	}
	float edge_distance = second_distance - nearest_distance;
	return pow(clamp(1.0 - edge_distance * 2.2, 0.0, 1.0), 3.0);
}


void vertex() {
	surface_world_position_v = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	surface_world_normal_v = normalize(MODEL_NORMAL_MATRIX * NORMAL);
	surface_axis_x_world_v = normalize(MODEL_MATRIX[0].xyz);
	surface_axis_z_world_v = normalize(MODEL_MATRIX[2].xyz);
	surface_uv_v = UV;
	// Deliberately no per-axis vertex displacement: this mesh can follow a curved planet.
}


void fragment() {
	vec3 surface_world_position = surface_world_position_v;
	vec3 surface_normal_world = normalize(surface_world_normal_v);
	vec3 camera_world_position = (INV_VIEW_MATRIX * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
	vec3 view_to_camera_world = normalize(camera_world_position - surface_world_position);
	if (dot(surface_normal_world, view_to_camera_world) < 0.0) {
		surface_normal_world = -surface_normal_world;
	}

	// Construct a tangent frame from the authored object's own axes, projected
	// onto this fragment's local tangent plane. This is not world-up dependent.
	vec3 tangent_world = surface_axis_x_world_v - surface_normal_world * dot(surface_axis_x_world_v, surface_normal_world);
	if (length(tangent_world) < 0.001) {
		tangent_world = surface_axis_z_world_v - surface_normal_world * dot(surface_axis_z_world_v, surface_normal_world);
	}
	tangent_world = normalize(tangent_world);
	vec3 bitangent_world = normalize(cross(surface_normal_world, tangent_world));

	// Two scrolling normal layers provide small and large surface detail.
	vec2 wave_uv_a = surface_uv_v * wave_scale + TIME * wave_speed;
	vec2 wave_uv_b = surface_uv_v * (wave_scale * 1.37) - TIME * (wave_speed * 0.73) + vec2(0.37, 0.61);
	vec3 wave_normal_a = texture(wave_noise_texture, wave_uv_a).rgb * 2.0 - 1.0;
	vec3 wave_normal_b = texture(wave_noise_texture, wave_uv_b).rgb * 2.0 - 1.0;
	vec3 wave_normal_tangent = normalize(mix(wave_normal_a, wave_normal_b, 0.5));
	vec3 perturbed_normal_world = normalize(
		surface_normal_world
		+ tangent_world * wave_normal_tangent.x * normal_strength
		+ bitangent_world * wave_normal_tangent.y * normal_strength
	);
	vec3 normal_delta_view = (VIEW_MATRIX * vec4(perturbed_normal_world - surface_normal_world, 0.0)).xyz;

	// Sample opaque scene depth. Forward+ uses reverse-Z: zero is the far plane.
	float raw_depth = textureLod(depth_texture, SCREEN_UV, 0.0).r;
	float has_scene_geometry = step(0.000001, raw_depth);
	vec3 scene_view_position = has_scene_geometry > 0.5
		? reconstruct_view_pos(SCREEN_UV, raw_depth, INV_PROJECTION_MATRIX)
		: vec3(VERTEX.xy, VERTEX.z - depth_distance * 3.0);
	vec3 scene_world_position = (INV_VIEW_MATRIX * vec4(scene_view_position, 1.0)).xyz;
	float scene_is_behind_water = step(scene_view_position.z, VERTEX.z - 0.001);
	float valid_scene_sample = has_scene_geometry * scene_is_behind_water;

	vec3 surface_to_scene = scene_world_position - surface_world_position;
	float normal_depth = max(dot(-surface_to_scene, surface_normal_world), 0.0);
	float ray_depth = max(VERTEX.z - scene_view_position.z, 0.0);
	float water_depth = mix(depth_distance * 2.0, mix(normal_depth, ray_depth, 0.28), valid_scene_sample);

	// Refraction is depth-aware and distance-scaled. If the warped sample hits
	// foreground geometry, it falls back to the unwarped screen pixel.
	float camera_distance = max(-VERTEX.z, 0.5);
	float refraction_depth_scale = clamp(water_depth / 0.75, 0.0, 1.0);
	vec2 refraction_offset = normal_delta_view.xy * refraction_strength * refraction_depth_scale / camera_distance;
	vec2 refracted_uv = clamp(SCREEN_UV + refraction_offset, vec2(0.001), vec2(0.999));
	float refracted_raw_depth = textureLod(depth_texture, refracted_uv, 0.0).r;
	float refracted_has_geometry = step(0.000001, refracted_raw_depth);
	vec3 refracted_view_position = refracted_has_geometry > 0.5
		? reconstruct_view_pos(refracted_uv, refracted_raw_depth, INV_PROJECTION_MATRIX)
		: scene_view_position;
	float refracted_is_behind = step(refracted_view_position.z, VERTEX.z - 0.001);
	float use_refracted_sample = refracted_has_geometry * refracted_is_behind;
	vec3 refracted_world_position = (INV_VIEW_MATRIX * vec4(refracted_view_position, 1.0)).xyz;
	refracted_uv = mix(SCREEN_UV, refracted_uv, use_refracted_sample);
	vec3 final_bottom_world_position = mix(scene_world_position, refracted_world_position, use_refracted_sample);
	float refracted_normal_depth = max(dot(surface_world_position - final_bottom_world_position, surface_normal_world), 0.0);
	float refracted_ray_depth = max(VERTEX.z - refracted_view_position.z, 0.0);
	float final_water_depth = mix(
		water_depth,
		mix(refracted_normal_depth, refracted_ray_depth, 0.28),
		use_refracted_sample
	);
	final_water_depth = mix(final_water_depth, depth_distance * 2.0, 1.0 - has_scene_geometry);

	// Beer-Lambert absorption: shallow water keeps the bottom visible; depth
	// gradually replaces it with the darker water tint.
	float normalized_depth = clamp(final_water_depth / depth_distance, 0.0, 1.0);
	float absorption = 1.0 - exp(-normalized_depth * beer_factor * 2.5);
	vec4 water_tint = mix(shallow_color, deep_color, absorption);
	vec3 refracted_scene = textureLod(screen_texture, refracted_uv, 0.0).rgb;

	// Caustics are projected in the local tangent frame, so the pattern follows
	// curved water surfaces instead of assuming global XZ is the floor plane.
	vec3 bottom_dx = dFdx(final_bottom_world_position);
	vec3 bottom_dy = dFdy(final_bottom_world_position);
	vec3 bottom_normal_world = normalize(cross(bottom_dx, bottom_dy));
	float floor_alignment = clamp(abs(dot(bottom_normal_world, surface_normal_world)), 0.0, 1.0);
	float floor_mask = smoothstep(0.12, 0.82, floor_alignment);
	vec2 caustic_uv = vec2(
		dot(final_bottom_world_position, tangent_world),
		dot(final_bottom_world_position, bitangent_world)
	) * caustic_scale;
	caustic_uv += wave_normal_tangent.xy * 0.12;
	float caustic_a = voronoi_caustics(caustic_uv, TIME * caustic_speed * 6.0);
	float caustic_b = voronoi_caustics(caustic_uv * 1.4 + vec2(2.3, 1.7), -TIME * caustic_speed * 4.5);
	float caustics = (caustic_a + caustic_b * 0.6) * floor_mask;
	float caustic_depth_mask = smoothstep(0.05, 0.35, final_water_depth)
		* (1.0 - smoothstep(caustic_fade_depth * 0.55, caustic_fade_depth, final_water_depth));
	vec3 caustic_light = caustic_color * caustics * caustic_strength * caustic_depth_mask;
	vec3 underwater_scene = refracted_scene + caustic_light * refracted_scene;
	vec3 final_water_color = mix(underwater_scene, water_tint.rgb, water_tint.a);

	// Contact foam is driven by actual opaque-scene depth along the local water
	// normal, not by Fresnel. Pattern scale is measured in world units, not UV islands.
	float shore_factor = 1.0 - smoothstep(0.0, foam_distance, final_water_depth);
	vec2 surface_world_uv = vec2(
		dot(surface_world_position, tangent_world),
		dot(surface_world_position, bitangent_world)
	) * (foam_scale * 0.15);
	vec2 foam_uv_a = surface_world_uv + vec2(TIME * foam_speed, TIME * foam_speed * 0.6);
	vec2 foam_uv_b = surface_world_uv * 1.6 - vec2(TIME * foam_speed * 0.5, TIME * foam_speed);
	float foam_noise = (texture(foam_noise_texture, foam_uv_a).r + texture(foam_noise_texture, foam_uv_b).r) * 0.5;
	float foam_mask = smoothstep(0.35, 0.85, shore_factor * (0.55 + 0.65 * foam_noise));
	foam_mask *= shore_factor * foam_color.a;

	float fresnel = pow(1.0 - clamp(dot(perturbed_normal_world, view_to_camera_world), 0.0, 1.0), fresnel_power);
	final_water_color = mix(final_water_color, fresnel_color, fresnel * 0.35);

	ALBEDO = mix(final_water_color, foam_color.rgb, clamp(foam_mask, 0.0, 1.0));
	NORMAL = normalize((VIEW_MATRIX * vec4(perturbed_normal_world, 0.0)).xyz);
	ROUGHNESS = mix(roughness, 0.68, foam_mask);
	METALLIC = metallic;
	SPECULAR = specular_strength;
	ALPHA = 1.0;
}
