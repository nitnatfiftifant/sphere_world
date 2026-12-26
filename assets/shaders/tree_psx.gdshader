shader_type spatial;
render_mode unshaded, cull_disabled;

uniform sampler2D albedo_tex : source_color, filter_nearest;
uniform float alpha_scissor : hint_range(0.0, 1.0) = 0.25;

uniform vec3 bottom_tint : source_color = vec3(0.24, 0.26, 0.30);
uniform vec3 top_tint : source_color = vec3(0.95, 0.95, 0.92);
uniform float gradient_min_y = 0.0;
uniform float gradient_max_y = 12.0;

varying float v_local_y;

void vertex() {
	v_local_y = VERTEX.y;
}

void fragment() {
	vec4 tex = texture(albedo_tex, UV);
	ALPHA = tex.a;
	ALPHA_SCISSOR_THRESHOLD = alpha_scissor;

	float t = smoothstep(gradient_min_y, max(gradient_max_y, gradient_min_y + 0.01), v_local_y);
	vec3 grad = mix(bottom_tint, top_tint, t);

	ALBEDO = tex.rgb * grad;
}
