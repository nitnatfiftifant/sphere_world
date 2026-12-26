shader_type spatial;
render_mode world_vertex_coords;

// SphereWorld terrain shader, data contract v1.
//
// Blender export contract:
//   UV  = SW_BiomePalette
//        UV.y selects the source-biome row (0..7).
//        UV.x selects the target-biome tile (0..7) and transition step (0..1).
//   UV2 = SW_SurfaceRuntime
//        UV2.x = (Surface ID + 0.5) / 8.0. UV2.y is reserved.
//   COLOR = sw_terrain_color legacy RGBA masks:
//        R = grass, G = rock, B = dirt, A = sand.
//
// New biome material mode uses one Texture2DArray with 64 layers:
//   layer = biome_id * 8 + surface_id.
// The two biome layers are triplanar-sampled and blended using UV.
//
// Legacy mode remains available for projects that still use the old four
// independent vertex masks and four standalone textures.

// -----------------------------------------------------------------------------
// BIOME MATERIAL ARRAY
// -----------------------------------------------------------------------------

uniform bool use_biome_surface_array = false;
uniform sampler2DArray biome_surface_array : source_color, filter_linear_mipmap, repeat_enable;
uniform int biome_palette_steps : hint_range(2, 64, 1) = 16;
uniform int biome_count : hint_range(1, 8, 1) = 8;

// Texture array layout: 8 biomes x 8 surface slots = 64 layers.
// Slot order must match the Blender addon:
// 0 Base, 1 Secondary, 2 Natural Road, 3 Artificial Road,
// 4 Rock, 5 Gravel, 6 Snow/Ice, 7 Special.

// -----------------------------------------------------------------------------
// LEGACY MATERIAL FALLBACK
// -----------------------------------------------------------------------------

uniform bool use_legacy_rgba_masks = true;
uniform sampler2D grass_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D rock_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D dirt_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform sampler2D sand_tex : source_color, filter_linear_mipmap, repeat_enable;

uniform float grass_roughness : hint_range(0.0, 1.0, 0.01) = 0.92;
uniform float rock_roughness : hint_range(0.0, 1.0, 0.01) = 0.78;
uniform float dirt_roughness : hint_range(0.0, 1.0, 0.01) = 0.88;
uniform float sand_roughness : hint_range(0.0, 1.0, 0.01) = 0.84;

// -----------------------------------------------------------------------------
// SHARED TRIPLANAR / WORLD PARAMETERS
// -----------------------------------------------------------------------------

uniform float world_texture_scale : hint_range(0.001, 4.0, 0.001) = 0.122;
uniform float triplanar_sharpness : hint_range(1.0, 16.0, 0.1) = 4.0;
uniform vec3 planet_center = vec3(0.0, 0.0, 0.0);
uniform vec4 terrain_tint : source_color = vec4(1.0, 1.0, 1.0, 1.0);
uniform float terrain_roughness : hint_range(0.0, 1.0, 0.01) = 0.88;
uniform float specular_amount : hint_range(0.0, 1.0, 0.01) = 0.16;

// Debug: 0 = final material, 1 = surface slot, 2 = biome source/target blend,
// 3 = raw biome UV encoding, 4 = raw surface UV2 encoding.
uniform int debug_view : hint_range(0, 4, 1) = 0;

varying vec3 v_world_position;
varying vec3 v_world_normal;

void vertex() {
	// world_vertex_coords places VERTEX and NORMAL in world space here.
	v_world_position = VERTEX;
	v_world_normal = normalize(NORMAL);
}

vec3 triplanar_weights(vec3 world_normal) {
	vec3 n = normalize(world_normal);
	vec3 weights = pow(abs(n), vec3(max(triplanar_sharpness, 0.001)));
	return weights / max(weights.x + weights.y + weights.z, 0.00001);
}

vec2 triplanar_uv_x(vec3 p) {
	return p.zy * world_texture_scale;
}

vec2 triplanar_uv_y(vec3 p) {
	return p.xz * world_texture_scale;
}

vec2 triplanar_uv_z(vec3 p) {
	return p.xy * world_texture_scale;
}

vec3 triplanar_sample_2d(sampler2D tex, vec3 world_position, vec3 world_normal) {
	vec3 weights = triplanar_weights(world_normal);
	vec3 x_sample = texture(tex, triplanar_uv_x(world_position)).rgb;
	vec3 y_sample = texture(tex, triplanar_uv_y(world_position)).rgb;
	vec3 z_sample = texture(tex, triplanar_uv_z(world_position)).rgb;
	return x_sample * weights.x + y_sample * weights.y + z_sample * weights.z;
}

vec3 triplanar_sample_array(
	sampler2DArray tex_array,
	vec3 world_position,
	vec3 world_normal,
	float layer_index
) {
	vec3 weights = triplanar_weights(world_normal);
	vec3 x_sample = texture(tex_array, vec3(triplanar_uv_x(world_position), layer_index)).rgb;
	vec3 y_sample = texture(tex_array, vec3(triplanar_uv_y(world_position), layer_index)).rgb;
	vec3 z_sample = texture(tex_array, vec3(triplanar_uv_z(world_position), layer_index)).rgb;
	return x_sample * weights.x + y_sample * weights.y + z_sample * weights.z;
}

void decode_biome_uv(vec2 biome_uv, out int source_biome, out int target_biome, out float blend) {
	float u = clamp(biome_uv.x, 0.0, 0.999999);
	float v = clamp(1.0 - biome_uv.y, 0.0, 0.999999);

	source_biome = int(floor(v * 8.0));
	float tile_u = u * 8.0;
	target_biome = int(floor(tile_u));

	// Blender stores transition values at the centers of the 16 samples in
	// each 16-pixel tile, avoiding filtering across adjacent matrix tiles.
	float local_u = fract(tile_u);
	float steps = float(max(biome_palette_steps, 2));
	blend = clamp((local_u * steps - 0.5) / (steps - 1.0), 0.0, 1.0);

	source_biome = clamp(source_biome, 0, max(biome_count - 1, 0));
	target_biome = clamp(target_biome, 0, max(biome_count - 1, 0));
}

int decode_surface_id(vec2 surface_uv) {
	float encoded = clamp(surface_uv.x, 0.0, 0.999999);
	return clamp(int(floor(encoded * 8.0)), 0, 7);
}

vec3 debug_surface_color(int surface_id) {
	if (surface_id == 0) return vec3(0.28, 0.62, 0.22);
	if (surface_id == 1) return vec3(0.65, 0.72, 0.30);
	if (surface_id == 2) return vec3(0.55, 0.32, 0.16);
	if (surface_id == 3) return vec3(0.30, 0.34, 0.39);
	if (surface_id == 4) return vec3(0.48, 0.50, 0.54);
	if (surface_id == 5) return vec3(0.68, 0.58, 0.42);
	if (surface_id == 6) return vec3(0.84, 0.91, 0.98);
	return vec3(0.65, 0.30, 0.78);
}

vec3 debug_biome_color(int biome_id) {
	// Stable distinct diagnostic colours, not the author's biome material colours.
	if (biome_id == 0) return vec3(0.25, 0.48, 0.20);
	if (biome_id == 1) return vec3(0.66, 0.52, 0.25);
	if (biome_id == 2) return vec3(0.34, 0.39, 0.43);
	if (biome_id == 3) return vec3(0.13, 0.29, 0.16);
	if (biome_id == 4) return vec3(0.52, 0.58, 0.31);
	if (biome_id == 5) return vec3(0.46, 0.31, 0.22);
	if (biome_id == 6) return vec3(0.54, 0.62, 0.67);
	return vec3(0.72, 0.72, 0.68);
}

vec3 sample_biome_surface(
	vec3 world_position,
	vec3 world_normal,
	int source_biome,
	int target_biome,
	int surface_id,
	float biome_blend
) {
	float source_layer = float(source_biome * 8 + surface_id);
	float target_layer = float(target_biome * 8 + surface_id);
	vec3 source_sample = triplanar_sample_array(
		biome_surface_array, world_position, world_normal, source_layer
	);
	vec3 target_sample = triplanar_sample_array(
		biome_surface_array, world_position, world_normal, target_layer
	);
	return mix(source_sample, target_sample, biome_blend);
}

vec3 sample_legacy_surface(vec3 world_position, vec3 world_normal, vec4 weights) {
	vec4 material_weights = clamp(weights, vec4(0.0), vec4(1.0));
	float sum_weights = dot(material_weights, vec4(1.0));
	if (sum_weights < 0.0001) {
		material_weights = vec4(1.0, 0.0, 0.0, 0.0);
	} else {
		material_weights /= sum_weights;
	}

	vec3 grass_color = triplanar_sample_2d(grass_tex, world_position, world_normal);
	vec3 rock_color = triplanar_sample_2d(rock_tex, world_position, world_normal);
	vec3 dirt_color = triplanar_sample_2d(dirt_tex, world_position, world_normal);
	vec3 sand_color = triplanar_sample_2d(sand_tex, world_position, world_normal);

	return grass_color * material_weights.r
		+ rock_color * material_weights.g
		+ dirt_color * material_weights.b
		+ sand_color * material_weights.a;
}

void fragment() {
	vec3 local_world_position = v_world_position - planet_center;
	vec3 world_normal = normalize(v_world_normal);

	int source_biome;
	int target_biome;
	float biome_blend;
	decode_biome_uv(UV, source_biome, target_biome, biome_blend);
	int surface_id = decode_surface_id(UV2);

	vec3 final_color = vec3(0.0);
	float final_roughness = 1.0;
	bool is_debug_view = debug_view != 0;

	// Fragment processors cannot use early return in Godot Shader Language.
	// Resolve debug output first, then use the regular material path only
	// when debug_view is disabled.
	if (debug_view == 1) {
		final_color = debug_surface_color(surface_id);
	} else if (debug_view == 2) {
		vec3 source_debug = debug_biome_color(source_biome);
		vec3 target_debug = debug_biome_color(target_biome);
		final_color = mix(source_debug, target_debug, biome_blend);
	} else if (debug_view == 3) {
		final_color = vec3(UV.x, UV.y, biome_blend);
	} else if (debug_view == 4) {
		final_color = vec3(UV2.x, UV2.y, 0.0);
	} else {
		if (use_biome_surface_array) {
			// Pick the surface slot from UV2, sample both biome layers,
			// and blend the two triplanar results using the biome transition.
			final_color = sample_biome_surface(
				local_world_position,
				world_normal,
				source_biome,
				target_biome,
				surface_id,
				biome_blend
			);
			final_roughness = terrain_roughness;
		} else if (use_legacy_rgba_masks) {
			// Compatibility path for legacy COLOR_0 RGBA material masks.
			vec4 legacy_weights = clamp(COLOR, vec4(0.0), vec4(1.0));
			float legacy_sum = dot(legacy_weights, vec4(1.0));
			if (legacy_sum < 0.0001) {
				legacy_weights = vec4(1.0, 0.0, 0.0, 0.0);
			} else {
				legacy_weights /= legacy_sum;
			}

			final_color = sample_legacy_surface(
				local_world_position,
				world_normal,
				legacy_weights
			);
			final_roughness = grass_roughness * legacy_weights.r
				+ rock_roughness * legacy_weights.g
				+ dirt_roughness * legacy_weights.b
				+ sand_roughness * legacy_weights.a;
		} else {
			// Safe fallback until a biome array or legacy masks are assigned.
			final_color = triplanar_sample_2d(
				grass_tex,
				local_world_position,
				world_normal
			);
			final_roughness = grass_roughness;
		}
	}

	ALBEDO = is_debug_view ? final_color : final_color * terrain_tint.rgb;
	ROUGHNESS = clamp(final_roughness, 0.0, 1.0);
	SPECULAR = specular_amount;
}
