shader_type spatial;
render_mode world_vertex_coords;

// SphereWorld global Surface ID material shader.
// Blender export contract:
//   UV0  = unchanged authoring UVs (scatter masks / optional authoring tools).
//   UV2.x = (primary Surface ID + 0.5) / 64.
//   UV2.y = (target Surface ID + 0.5) / 64 in Blender UV space; glTF flips V.
//   COLOR.r = blend weight from primary to target.
// Texture2DArray layer index is the global Surface ID (0..63), not Biome*8+ID.

uniform sampler2DArray surface_texture_array : source_color, filter_linear_mipmap, repeat_enable;
uniform float world_texture_scale : hint_range(0.001, 4.0, 0.001) = 1.095;
uniform float triplanar_sharpness : hint_range(1.0, 16.0, 0.1) = 4.0;
uniform int surface_count : hint_range(1, 64, 1) = 64;
uniform vec3 planet_center = vec3(0.0, 0.0, 0.0);
uniform vec4 terrain_tint : source_color = vec4(1.0, 1.0, 1.0, 1.0);
uniform float terrain_roughness : hint_range(0.0, 1.0, 0.01) = 0.88;
uniform float specular_amount : hint_range(0.0, 1.0, 0.01) = 0.16;
// 0 = final material, 1 = primary ID, 2 = target ID, 3 = blend weight,
// 4 = primary texture sample, 5 = target texture sample.
uniform int debug_view : hint_range(0, 5, 1) = 0;

varying vec3 v_world_position;
varying vec3 v_world_normal;

void vertex() {
	v_world_position = VERTEX;
	v_world_normal = normalize(NORMAL);
}

vec3 triplanar_weights(vec3 world_normal) {
	vec3 n = normalize(world_normal);
	vec3 weights = pow(abs(n), vec3(max(triplanar_sharpness, 0.001)));
	return weights / max(weights.x + weights.y + weights.z, 0.00001);
}

vec3 triplanar_sample_surface(float layer_index, vec3 world_position, vec3 world_normal) {
	vec3 weights = triplanar_weights(world_normal);
	vec3 x_sample = texture(surface_texture_array, vec3(world_position.zy * world_texture_scale, layer_index)).rgb;
	vec3 y_sample = texture(surface_texture_array, vec3(world_position.xz * world_texture_scale, layer_index)).rgb;
	vec3 z_sample = texture(surface_texture_array, vec3(world_position.xy * world_texture_scale, layer_index)).rgb;
	return x_sample * weights.x + y_sample * weights.y + z_sample * weights.z;
}

int decode_primary_surface(vec2 uv2) {
	float encoded = clamp(uv2.x, 0.0, 0.999999);
	return clamp(int(floor(encoded * 64.0)), 0, max(surface_count - 1, 0));
}

int decode_target_surface(vec2 uv2) {
	// Blender's glTF V coordinate is inverted on import; restore Blender-space V.
	float encoded = clamp(1.0 - uv2.y, 0.0, 0.999999);
	return clamp(int(floor(encoded * 64.0)), 0, max(surface_count - 1, 0));
}

vec3 debug_id_color(int id) {
	float hue = fract(float(id) * 0.61803398875);
	vec3 rgb = abs(fract(hue + vec3(0.0, 0.6666667, 0.3333333)) * 6.0 - 3.0);
	return mix(vec3(1.0), clamp(rgb - 1.0, 0.0, 1.0), 0.65);
}

void fragment() {
	vec3 world_position = v_world_position - planet_center;
	vec3 world_normal = normalize(v_world_normal);
	int primary_id = decode_primary_surface(UV2);
	int target_id = decode_target_surface(UV2);
	float blend_weight = clamp(COLOR.r, 0.0, 1.0);

	vec3 final_color;
	if (debug_view == 1) {
		final_color = debug_id_color(primary_id);
	} else if (debug_view == 2) {
		final_color = debug_id_color(target_id);
	} else if (debug_view == 3) {
		final_color = vec3(blend_weight, blend_weight, blend_weight);
	} else if (debug_view == 4) {
		final_color = triplanar_sample_surface(float(primary_id), world_position, world_normal);
	} else if (debug_view == 5) {
		final_color = triplanar_sample_surface(float(target_id), world_position, world_normal);
	} else {
		vec3 primary_sample = triplanar_sample_surface(float(primary_id), world_position, world_normal);
		if (primary_id == target_id || blend_weight <= 0.0001) {
			final_color = primary_sample;
		} else {
			vec3 target_sample = triplanar_sample_surface(float(target_id), world_position, world_normal);
			final_color = mix(primary_sample, target_sample, blend_weight);
		}
	}

	ALBEDO = debug_view == 0 ? final_color * terrain_tint.rgb : final_color;
	ROUGHNESS = terrain_roughness;
	SPECULAR = specular_amount;
}
