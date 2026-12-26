shader_type spatial;
render_mode world_vertex_coords, cull_back;

const float WATER_RADIUS = 502.5;

uniform float shell_t : hint_range(0.0, 1.0) = 0.2;
uniform float grass_height : hint_range(0.1, 1.5) = 0.55;
uniform float snow_height : hint_range(0.1, 1.0) = 0.36;
uniform float max_shell_dist : hint_range(20.0, 120.0) = 55.0;
uniform float blade_density : hint_range(4.0, 40.0) = 18.0;

varying vec3 v_world_pos;
varying vec3 v_world_normal;
varying vec4 v_biome;
varying vec2 v_extra;
varying vec2 v_extra2;
varying float v_is_grass;
varying float v_is_snow;
varying float v_dist;

vec2 hash22(vec2 p) {
	vec3 p3 = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
	p3 += dot(p3, p3.yzx + 33.33);
	return fract((p3.xx + p3.yz) * p3.zy);
}

void vertex() {
	v_world_pos = VERTEX;
	v_world_normal = NORMAL;
	v_biome = COLOR;
	v_extra = UV;
	v_extra2 = UV2;

	float r = length(VERTEX);
	vec3 up_dir = -VERTEX / max(r, 0.001);
	v_dist = distance(VERTEX, INV_VIEW_MATRIX[3].xyz);

	float water_fade = 1.0 - smoothstep(WATER_RADIUS - 2.0, WATER_RADIUS - 0.6, r);
	float dist_fade = 1.0 - smoothstep(max_shell_dist * 0.62, max_shell_dist, v_dist);

	float is_snow = smoothstep(0.18, 0.55, COLOR.b) * water_fade;
	float is_grass = (1.0 - smoothstep(0.25, 0.62, COLOR.g))
		* (1.0 - smoothstep(0.35, 0.72, COLOR.r))
		* (1.0 - smoothstep(0.10, 0.42, UV.x))
		* (1.0 - smoothstep(0.25, 0.65, UV2.y))
		* (1.0 - is_snow)
		* water_fade;

	v_is_grass = is_grass;
	v_is_snow = is_snow;

	float h = max(is_grass * grass_height, is_snow * snow_height) * dist_fade;
	if (h > 0.003) {
		VERTEX += up_dir * (shell_t * h);
		if (is_grass > 0.05) {
			vec3 ref = abs(up_dir.y) < 0.9 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0);
			vec3 tan_w = normalize(cross(up_dir, ref));
			float wave = sin(TIME * 2.1 + v_world_pos.x * 0.24 + v_world_pos.y * 0.18 + v_world_pos.z * 0.24);
			VERTEX += tan_w * (wave * shell_t * shell_t * 0.18 * is_grass * dist_fade);
		}
	}
}

void fragment() {
	float coverage = max(v_is_grass, v_is_snow);
	if (v_dist > max_shell_dist || coverage < 0.05) {
		discard;
	}

	// Бесшовная трипланарная проекция координат травинок
	vec3 an = abs(normalize(v_world_normal));
	vec2 proj = v_world_pos.xz;
	if (an.x >= an.y && an.x >= an.z) {
		proj = v_world_pos.zy;
	} else if (an.z >= an.x && an.z >= an.y) {
		proj = v_world_pos.xy;
	}

	vec2 uv_cell = proj * blade_density;
	vec2 id = floor(uv_cell);
	vec2 f = fract(uv_cell) - 0.5;
	vec2 h = hash22(id);
	vec2 jitter = (h - 0.5) * 0.45;
	float d_center = length(f - jitter);

	if (v_is_snow >= v_is_grass) {
		// Объёмный пушистый снег
		float snow_h = 0.35 + h.x * 0.65;
		float puff = snow_h - d_center * 0.85;
		if (puff < shell_t * 0.92) {
			discard;
		}
		float snow_shade = mix(0.76, 1.04, shell_t);
		ALBEDO = vec3(0.78, 0.84, 0.90) * snow_shade;
		ROUGHNESS = 0.92;
		SPECULAR = 0.2;
	} else {
		// Густая объёмная трава в стиле Zelda (тёмный корень -> светлые кончики на ветру)
		float blade_h = (0.30 + h.y * 0.70) * v_is_grass;
		float blade = blade_h - d_center * 1.45;
		if (blade < shell_t * 0.88) {
			discard;
		}
		vec3 grass_col = vec3(0.14, 0.24, 0.07);
		// Тёмный лес / подстилка
		grass_col = mix(grass_col, vec3(0.09, 0.17, 0.05), clamp(v_extra.y, 0.0, 1.0));
		// Сухая степь / ковыль
		grass_col = mix(grass_col, vec3(0.28, 0.21, 0.08), clamp(v_extra2.x, 0.0, 1.0));
		// Рыжая тундра
		grass_col = mix(grass_col, vec3(0.20, 0.12, 0.07), clamp(v_biome.a, 0.0, 1.0));

		float ao = mix(0.42, 1.18, shell_t);
		ALBEDO = grass_col * ao;
		ROUGHNESS = 0.84;
		SPECULAR = 0.18;
	}
}
