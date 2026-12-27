shader_type spatial;
render_mode unshaded, cull_disabled;

// One shared material for every near region and far cluster. UV2.x stores the
// original model-local vertical tint weight. UV2.y stores a Texture2DArray layer.
uniform sampler2DArray albedo_array : source_color, filter_nearest, repeat_disable;
uniform vec3 bottom_tint : source_color = vec3(0.24, 0.26, 0.30);
uniform vec3 top_tint : source_color = vec3(0.95, 0.95, 0.92);

// Per-instance fade lets near and far meshes share the same ShaderMaterial.
// Far geometry uses the inverted threshold so both representations cover
// complementary screen pixels throughout the transition.
instance uniform float sw_lod_fade = 1.0;
instance uniform float sw_lod_fade_invert = 0.0;

varying float v_height;
varying float v_texture_layer;
varying float v_alpha_scissor;

void vertex() {
	v_height = UV2.x;
	v_texture_layer = UV2.y;
	v_alpha_scissor = COLOR.a;
}

float sw_lod_dither_noise(vec2 pixel_position) {
	vec2 cell = floor(pixel_position);
	return fract(sin(dot(cell, vec2(12.9898, 78.233))) * 43758.5453);
}

void fragment() {
	float fade = clamp(sw_lod_fade, 0.0, 1.0);
	if (fade < 0.9999) {
		float noise_value = sw_lod_dither_noise(FRAGCOORD.xy);
		if (sw_lod_fade_invert < 0.5) {
			if (noise_value >= fade) {
				discard;
			}
		} else {
			if (noise_value < (1.0 - fade)) {
				discard;
			}
		}
	}

	vec4 tex = texture(albedo_array, vec3(UV, v_texture_layer));
	ALPHA = tex.a;
	ALPHA_SCISSOR_THRESHOLD = v_alpha_scissor;

	float height_weight = smoothstep(0.0, 1.0, v_height);
	vec3 gradient = mix(bottom_tint, top_tint, height_weight);
	ALBEDO = tex.rgb * gradient * COLOR.rgb;
}
