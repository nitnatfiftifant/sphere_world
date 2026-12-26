shader_type spatial;
render_mode cull_disabled, depth_draw_opaque;

uniform float fade_start : hint_range(10.0, 80.0, 1.0) = 32.0;
uniform float fade_end : hint_range(15.0, 100.0, 1.0) = 46.0;
uniform float wind_strength : hint_range(0.0, 0.5, 0.02) = 0.14;
uniform float wind_speed : hint_range(0.2, 5.0, 0.1) = 1.6;

varying vec3 v_tint;
varying float v_height_t;
varying float v_dist;

void vertex() {
	v_tint = INSTANCE_CUSTOM.rgb;
	v_height_t = clamp(VERTEX.y, 0.0, 1.0);
	vec3 world_origin = (MODEL_MATRIX * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
	v_dist = distance(world_origin, INV_VIEW_MATRIX[3].xyz);

	// Плавное затухание высоты травы на границе радиуса стриминга
	float dist_scale = 1.0 - smoothstep(fade_start, fade_end, v_dist);
	VERTEX *= dist_scale;

	// Покачивание верхних вершин на ветру
	float phase = TIME * wind_speed + world_origin.x * 0.35 + world_origin.y * 0.25 + world_origin.z * 0.35;
	float sway = sin(phase) * 0.65 + cos(phase * 1.7 + 1.1) * 0.35;
	VERTEX.x += sway * wind_strength * v_height_t * v_height_t;
	VERTEX.z += cos(phase * 0.85) * wind_strength * 0.6 * v_height_t * v_height_t;

	// Мягкая нормаль вверх (к центру сферы)
	NORMAL = normalize((MODEL_MATRIX * vec4(0.0, 1.0, 0.0, 0.0)).xyz);
}

void fragment() {
	if (v_dist > fade_end) {
		discard;
	}
	// Тёмный корень и более светлый кончик для естественного объёма
	float ao = mix(0.32, 1.08, v_height_t);
	ALBEDO = v_tint * ao;
	ROUGHNESS = 0.85;
	SPECULAR = 0.15;
}
