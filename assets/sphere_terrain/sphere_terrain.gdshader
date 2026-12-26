shader_type spatial;
render_mode world_vertex_coords;

// SphereWorld terrain shader.
// Terrain textures are sampled in world space with triplanar projection.
// UV coordinates are intentionally not used for terrain mapping.

uniform sampler2D grass_tex : source_color, filter_nearest, repeat_enable;
uniform sampler2D rock_tex : source_color, filter_nearest, repeat_enable;
uniform sampler2D dirt_tex : source_color, filter_nearest, repeat_enable;
uniform sampler2D sand_tex : source_color, filter_nearest, repeat_enable;
uniform sampler2D snow_tex : source_color, filter_nearest, repeat_enable;

// One COLOR_0 / COLOR attribute stores the four painted weights:
// R = Grass, G = Rock, B = Dirt, A = Sand.
// If all channels are zero, grass is used as a safe fallback.

uniform float world_texture_scale : hint_range(0.001, 4.0, 0.001) = 0.28;
uniform float triplanar_sharpness : hint_range(1.0, 16.0, 0.1) = 4.0;

uniform vec3 planet_center = vec3(0.0, 0.0, 0.0);
uniform float planet_radius : hint_range(1.0, 100000.0, 1.0) = 1000.0;

// Automatic snow coverage. Snow appears near the poles and at high elevation.
uniform bool enable_snow = true;
uniform float snow_latitude_start : hint_range(0.0, 1.0, 0.01) = 0.72;
uniform float snow_latitude_end : hint_range(0.0, 1.0, 0.01) = 0.90;
uniform float snow_altitude_start : hint_range(-1000.0, 10000.0, 1.0) = 45.0;
uniform float snow_altitude_end : hint_range(-1000.0, 10000.0, 1.0) = 90.0;
uniform float snow_pole_strength : hint_range(0.0, 1.0, 0.01) = 0.9;
uniform float snow_altitude_strength : hint_range(0.0, 1.0, 0.01) = 0.75;
uniform float snow_slope_reduction : hint_range(0.0, 1.0, 0.01) = 0.65;

uniform float grass_roughness : hint_range(0.0, 1.0, 0.01) = 0.92;
uniform float rock_roughness : hint_range(0.0, 1.0, 0.01) = 0.78;
uniform float dirt_roughness : hint_range(0.0, 1.0, 0.01) = 0.88;
uniform float sand_roughness : hint_range(0.0, 1.0, 0.01) = 0.84;
uniform float snow_roughness : hint_range(0.0, 1.0, 0.01) = 0.96;
uniform float specular_amount : hint_range(0.0, 1.0, 0.01) = 0.16;

varying vec3 v_world_position;
varying vec3 v_world_normal;

void vertex() {
	// world_vertex_coords makes VERTEX and NORMAL world-space in vertex().
	v_world_position = VERTEX;
	v_world_normal = normalize(NORMAL);
}

vec3 triplanar_sample(sampler2D tex, vec3 world_position, vec3 world_normal) {
	vec3 n = normalize(world_normal);
	vec3 weights = pow(abs(n), vec3(max(triplanar_sharpness, 0.001)));
	weights /= max(weights.x + weights.y + weights.z, 0.00001);

	// All projections use the same world-space origin and scale.
	// Therefore neighboring chunks and the six former cube-net faces agree.
	vec2 uv_x = world_position.zy * world_texture_scale;
	vec2 uv_y = world_position.xz * world_texture_scale;
	vec2 uv_z = world_position.xy * world_texture_scale;

	vec3 x_sample = texture(tex, uv_x).rgb;
	vec3 y_sample = texture(tex, uv_y).rgb;
	vec3 z_sample = texture(tex, uv_z).rgb;
	return x_sample * weights.x + y_sample * weights.y + z_sample * weights.z;
}

void fragment() {
	vec3 local_world_position = v_world_position - planet_center;
	vec3 world_normal = normalize(v_world_normal);

	// The four COLOR channels are material weights, not a display tint.
	vec4 weights = clamp(COLOR, vec4(0.0), vec4(1.0));
	float weight_sum = weights.r + weights.g + weights.b + weights.a;
	if (weight_sum < 0.0001) {
		weights = vec4(1.0, 0.0, 0.0, 0.0);
	} else {
		weights /= weight_sum;
	}

	vec3 grass_color = triplanar_sample(grass_tex, local_world_position, world_normal);
	vec3 rock_color = triplanar_sample(rock_tex, local_world_position, world_normal);
	vec3 dirt_color = triplanar_sample(dirt_tex, local_world_position, world_normal);
	vec3 sand_color = triplanar_sample(sand_tex, local_world_position, world_normal);

	vec3 terrain_color = grass_color * weights.r
		+ rock_color * weights.g
		+ dirt_color * weights.b
		+ sand_color * weights.a;

	float terrain_roughness = grass_roughness * weights.r
		+ rock_roughness * weights.g
		+ dirt_roughness * weights.b
		+ sand_roughness * weights.a;

	float snow_mask = 0.0;
	if (enable_snow) {
		float radial_distance = length(local_world_position);
		vec3 radial_direction = local_world_position / max(radial_distance, 0.0001);

		float latitude = abs(radial_direction.y);
		float polar_snow = smoothstep(snow_latitude_start, max(snow_latitude_end, snow_latitude_start + 0.001), latitude);

		float elevation = radial_distance - planet_radius;
		float altitude_snow = smoothstep(snow_altitude_start, max(snow_altitude_end, snow_altitude_start + 0.001), elevation);

		// The surface normal points inward on SphereWorld. abs() makes the
		// slope test independent of the normal direction.
		float radial_alignment = abs(dot(world_normal, radial_direction));
		float steepness = 1.0 - clamp(radial_alignment, 0.0, 1.0);
		float slope_factor = 1.0 - smoothstep(0.35, 0.85, steepness) * snow_slope_reduction;

		snow_mask = max(polar_snow * snow_pole_strength, altitude_snow * snow_altitude_strength);
		snow_mask = clamp(snow_mask * slope_factor, 0.0, 1.0);
	}

	vec3 snow_color = triplanar_sample(snow_tex, local_world_position, world_normal);
	ALBEDO = mix(terrain_color, snow_color, snow_mask);
	ROUGHNESS = mix(terrain_roughness, snow_roughness, snow_mask);
	SPECULAR = specular_amount;
}
