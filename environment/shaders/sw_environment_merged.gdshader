shader_type spatial;
render_mode unshaded, cull_disabled;

// One shared material for every region. UV2.x stores the original model-local
// vertical tint weight. UV2.y stores an integer Texture2DArray layer index.
uniform sampler2DArray albedo_array : source_color, filter_nearest, repeat_disable;
uniform vec3 bottom_tint : source_color = vec3(0.24, 0.26, 0.30);
uniform vec3 top_tint : source_color = vec3(0.95, 0.95, 0.92);

varying float v_height;
varying float v_texture_layer;
varying float v_alpha_scissor;

void vertex() {
	v_height = UV2.x;
	v_texture_layer = UV2.y;
	v_alpha_scissor = COLOR.a;
}

void fragment() {
	vec4 tex = texture(albedo_array, vec3(UV, v_texture_layer));
	ALPHA = tex.a;
	ALPHA_SCISSOR_THRESHOLD = v_alpha_scissor;

	float height_weight = smoothstep(0.0, 1.0, v_height);
	vec3 gradient = mix(bottom_tint, top_tint, height_weight);
	ALBEDO = tex.rgb * gradient * COLOR.rgb;
}
