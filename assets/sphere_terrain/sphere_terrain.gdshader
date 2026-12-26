shader_type spatial;
render_mode world_vertex_coords;

// === МАСКИ ===
uniform sampler2D masks_01 : source_color;
uniform sampler2D masks_02 : source_color;

// === ГРУППА 1: Базовый ландшафт (masks_01) ===
uniform sampler2D grass_tex : source_color, filter_nearest;
uniform sampler2D grass_mud_tex : source_color, filter_nearest;
uniform sampler2D mud_tex : source_color, filter_nearest;
uniform sampler2D road_tex : source_color, filter_nearest;

// === ГРУППА 2: Сезонные эффекты (masks_02) ===
uniform sampler2D snow_ground_tex : source_color, filter_nearest;
uniform sampler2D snow_tex : source_color, filter_nearest;
uniform sampler2D swamp_tex : source_color, filter_nearest;

// === НАСТРОЙКИ ===
uniform float tiling : hint_range(0.1, 2400, 0.1) = 10.0;
uniform float far_tiling_scale : hint_range(0.05, 0.5, 0.01) = 0.18;
uniform float detail_fade_start : hint_range(10.0, 300.0, 5.0) = 45.0;
uniform float detail_fade_end : hint_range(50.0, 800.0, 10.0) = 220.0;
uniform float anti_tiling_strength : hint_range(0.0, 1.0, 0.05) = 1.0;

varying vec3 v_world_pos;

void vertex() {
	v_world_pos = VERTEX;
}

vec2 hash22(vec2 p) {
	vec3 p3 = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
	p3 += dot(p3, p3.yzx + 33.33);
	return fract((p3.xx + p3.yz) * p3.zy);
}

// Поворот UV на кратные 90 градусов сохраняет чёткость пикселей (filter_nearest)
vec2 rotate_uv_90(vec2 uv, float h) {
	vec2 c = uv - 0.5;
	if (h < 0.25) return uv;
	if (h < 0.50) return vec2(-c.y, c.x) + 0.5;
	if (h < 0.75) return vec2(-c.x, -c.y) + 0.5;
	return vec2(c.y, -c.x) + 0.5;
}

// Стохастическое смешивание двух перекрывающихся слоёв тайлов (убирает регулярную сетку)
vec3 sample_stochastic(sampler2D tex, vec2 uv) {
	if (anti_tiling_strength <= 0.01) {
		return texture(tex, uv).rgb;
	}

	vec2 i = floor(uv);
	vec2 f = fract(uv);

	// Первый слой: случайный сдвиг и поворот каждого тайла на 90*k
	vec2 h1 = hash22(i);
	vec2 uv1 = rotate_uv_90(f, h1.x) + h1 * anti_tiling_strength;

	// Второй слой: сдвинутая на пол-тайла сетка для маскировки швов
	vec2 uv_shifted = uv + vec2(0.5, 0.5);
	vec2 i2 = floor(uv_shifted);
	vec2 f2 = fract(uv_shifted);
	vec2 h2 = hash22(i2 + vec2(17.3, 41.7));
	vec2 uv2 = rotate_uv_90(f2, h2.x) + h2 * anti_tiling_strength;

	// Плавная маска в центре первого тайла (1 в центре, 0 на границах)
	vec2 w = sin(f * 3.14159265);
	float blend = clamp(w.x * w.y, 0.0, 1.0);

	vec3 c1 = texture(tex, uv1).rgb;
	vec3 c2 = texture(tex, uv2).rgb;
	return mix(c2, c1, blend);
}

vec3 sample_terrain_tex(sampler2D tex, vec2 uv_near, vec2 uv_far, float far_blend) {
	vec3 near_col = sample_stochastic(tex, uv_near);
	vec3 far_col = sample_stochastic(tex, uv_far);
	return mix(near_col, far_col, far_blend);
}

void fragment() {
	vec2 uv_near = UV * tiling;
	vec2 uv_far = UV * (tiling * far_tiling_scale);

	float cam_dist = distance(v_world_pos, INV_VIEW_MATRIX[3].xyz);
	float far_blend = smoothstep(detail_fade_start, detail_fade_end, cam_dist) * 0.65;

	vec4 m1 = texture(masks_01, UV); // R=grass_mix, G=mud, B=road
	vec4 m2 = texture(masks_02, UV); // A=gate, R=snow_ground, G=snow, B=swamp

	// === ГРУППА 1: Базовый ландшафт ===
	vec3 col = sample_terrain_tex(grass_tex, uv_near, uv_far, far_blend);
	float rough = 0.88;

	if (m1.r > 0.01) {
		col = mix(col, sample_terrain_tex(grass_mud_tex, uv_near, uv_far, far_blend), m1.r);
		rough = mix(rough, 0.78, m1.r);
	}
	if (m1.g > 0.01) {
		col = mix(col, sample_terrain_tex(mud_tex, uv_near, uv_far, far_blend), m1.g);
		rough = mix(rough, 0.45, m1.g);
	}
	if (m1.b > 0.01) {
		col = mix(col, sample_terrain_tex(road_tex, uv_near, uv_far, far_blend), m1.b);
		rough = mix(rough, 0.72, m1.b);
	}

	// === ГРУППА 2: Биомы (активны при m2.a > 0) ===
	float gate = m2.a;
	if (gate > 0.01) {
		if (m2.r > 0.01) {
			col = mix(col, sample_terrain_tex(snow_ground_tex, uv_near, uv_far, far_blend), m2.r * gate);
			rough = mix(rough, 0.82, m2.r * gate);
		}
		if (m2.g > 0.01) {
			col = mix(col, sample_terrain_tex(snow_tex, uv_near, uv_far, far_blend), m2.g * gate);
			rough = mix(rough, 0.92, m2.g * gate);
		}
		if (m2.b > 0.01) {
			col = mix(col, sample_terrain_tex(swamp_tex, uv_near, uv_far, far_blend), m2.b * gate);
			rough = mix(rough, 0.35, m2.b * gate);
		}
	}

	ALBEDO = col;
	ROUGHNESS = rough;
	SPECULAR = mix(0.25, 0.55, 1.0 - rough);
}
