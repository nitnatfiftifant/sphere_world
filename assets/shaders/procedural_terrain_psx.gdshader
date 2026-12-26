shader_type spatial;
render_mode world_vertex_coords;

// Текстуры биомов (мягкая фильтрация с мипмапами для эффекта старого фото)
uniform sampler2D grass_tex : source_color, filter_linear_mipmap;
uniform sampler2D grass_mud_tex : source_color, filter_linear_mipmap;
uniform sampler2D mud_tex : source_color, filter_linear_mipmap;
uniform sampler2D road_tex : source_color, filter_linear_mipmap;
uniform sampler2D snow_ground_tex : source_color, filter_linear_mipmap;
uniform sampler2D snow_tex : source_color, filter_linear_mipmap;
uniform sampler2D swamp_tex : source_color, filter_linear_mipmap;

uniform float tex_scale : hint_range(0.05, 1.5, 0.05) = 0.6;
uniform float detail_fade_start : hint_range(10.0, 200.0, 5.0) = 65.0;
uniform float detail_fade_end : hint_range(50.0, 400.0, 10.0) = 240.0;
uniform float anti_tiling_strength : hint_range(0.0, 1.0, 0.05) = 0.85;

varying vec3 v_world_pos;
varying vec3 v_world_normal;
varying vec4 v_biome; // r=mud, g=rock, b=snow, a=swamp
varying vec2 v_extra; // x=road, y=forest_floor
varying vec2 v_extra2; // x=dry_steppe

void vertex() {
	v_world_pos = VERTEX;
	v_world_normal = NORMAL;
	v_biome = COLOR;
	v_extra = UV;
	v_extra2 = UV2;
}

vec2 hash22(vec2 p) {
	vec3 p3 = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
	p3 += dot(p3, p3.yzx + 33.33);
	return fract((p3.xx + p3.yz) * p3.zy);
}

vec2 rotate_uv_90(vec2 uv, float h) {
	vec2 c = uv - 0.5;
	if (h < 0.25) return uv;
	if (h < 0.50) return vec2(-c.y, c.x) + 0.5;
	if (h < 0.75) return vec2(-c.x, -c.y) + 0.5;
	return vec2(c.y, -c.x) + 0.5;
}

vec3 sample_stochastic(sampler2D tex, vec2 uv) {
	if (anti_tiling_strength <= 0.01) {
		return texture(tex, uv).rgb;
	}
	vec2 i = floor(uv);
	vec2 f = fract(uv);
	vec2 h1 = hash22(i);
	vec2 uv1 = rotate_uv_90(f, h1.x) + h1 * anti_tiling_strength;

	vec2 uv_s = uv + vec2(0.5);
	vec2 i2 = floor(uv_s);
	vec2 f2 = fract(uv_s);
	vec2 h2 = hash22(i2 + vec2(17.3, 41.7));
	vec2 uv2 = rotate_uv_90(f2, h2.x) + h2 * anti_tiling_strength;

	vec2 w = sin(f * 3.14159265);
	float blend = clamp(w.x * w.y, 0.0, 1.0);
	return mix(texture(tex, uv2).rgb, texture(tex, uv1).rgb, blend);
}

// Вблизи чёткие PSX-пиксели, вдали — насыщенный макро-цвет без ряби и выцветания
vec3 sample_triplanar_clean(sampler2D tex, vec3 pos, vec3 blend_w, vec3 macro_col, float far_blend) {
	float macro_var = sin(pos.x * 0.035) * cos(pos.z * 0.035) * 0.04 + sin(pos.y * 0.05) * 0.025;
	vec3 far_col = max(macro_col * (1.0 + macro_var * 2.5), vec3(0.01));
	if (far_blend >= 0.98) {
		return far_col;
	}
	vec3 cx = sample_stochastic(tex, pos.zy * tex_scale);
	vec3 cy = sample_stochastic(tex, pos.xz * tex_scale);
	vec3 cz = sample_stochastic(tex, pos.xy * tex_scale);
	vec3 near_col = cx * blend_w.x + cy * blend_w.y + cz * blend_w.z;
	return mix(near_col, far_col, far_blend);
}

void fragment() {
	vec3 n = abs(normalize(v_world_normal));
	n = pow(n, vec3(4.0));
	vec3 blend_w = n / max(n.x + n.y + n.z, 0.0001);

	float cam_dist = distance(v_world_pos, INV_VIEW_MATRIX[3].xyz);
	float far_blend = smoothstep(detail_fade_start, detail_fade_end, cam_dist);

	// 1. Базовый луг (приглушённый, слегка выгоревший)
	vec3 col = sample_triplanar_clean(grass_tex, v_world_pos, blend_w, vec3(0.09, 0.17, 0.05), far_blend) * vec3(0.88, 0.90, 0.86);
	float rough = 0.88;

	// 2. Тёмный хвойный/мшистый лес (v_extra.y)
	float forest_floor = clamp(v_extra.y, 0.0, 1.0);
	if (forest_floor > 0.01) {
		vec3 fm_col = sample_triplanar_clean(grass_mud_tex, v_world_pos, blend_w, vec3(0.07, 0.14, 0.04), far_blend);
		col = mix(col, fm_col, forest_floor);
		rough = mix(rough, 0.80, forest_floor);
	}

	// 3. Золотистая / осенняя степь (v_extra2.x)
	float dry_steppe = clamp(v_extra2.x, 0.0, 1.0);
	if (dry_steppe > 0.01) {
		vec3 steppe_col = sample_triplanar_clean(grass_mud_tex, v_world_pos, blend_w, vec3(0.25, 0.17, 0.05), far_blend) * vec3(1.18, 0.90, 0.52);
		col = mix(col, steppe_col, dry_steppe);
		rough = mix(rough, 0.86, dry_steppe);
	}

	// 3.5 Песчано-галечный пляж (v_extra2.y)
	float beach = clamp(v_extra2.y, 0.0, 1.0);
	if (beach > 0.01) {
		vec3 beach_col = sample_triplanar_clean(road_tex, v_world_pos, blend_w, vec3(0.34, 0.28, 0.18), far_blend) * vec3(1.14, 1.04, 0.80);
		col = mix(col, beach_col, beach);
		rough = mix(rough, 0.78, beach);
	}

	// 4. Грязь / берег
	if (v_biome.r > 0.01) {
		vec3 mud_col = sample_triplanar_clean(mud_tex, v_world_pos, blend_w, vec3(0.12, 0.07, 0.04), far_blend);
		col = mix(col, mud_col, v_biome.r);
		rough = mix(rough, 0.55, v_biome.r);
	}

	// 5. Рыже-бурая тундра и болотистые низины
	if (v_biome.a > 0.01) {
		vec3 sw_col = sample_triplanar_clean(swamp_tex, v_world_pos, blend_w, vec3(0.14, 0.09, 0.06), far_blend) * vec3(1.12, 0.82, 0.68);
		col = mix(col, sw_col, v_biome.a);
		rough = mix(rough, 0.55, v_biome.a);
	}

	// 6. Скалы и предгорья (v_biome.g)
	if (v_biome.g > 0.01) {
		vec3 rock_col = sample_triplanar_clean(snow_ground_tex, v_world_pos, blend_w, vec3(0.16, 0.16, 0.17), far_blend) * vec3(0.75, 0.74, 0.78);
		col = mix(col, rock_col, v_biome.g);
		rough = mix(rough, 0.84, v_biome.g);
	}

	// 7. Дороги (v_extra.x — отчётливый тракт)
	float road_w = clamp(v_extra.x, 0.0, 1.0);
	if (road_w > 0.01) {
		vec3 road_col = sample_triplanar_clean(road_tex, v_world_pos, blend_w, vec3(0.28, 0.21, 0.13), far_blend) * vec3(1.05, 0.98, 0.88);
		col = mix(col, road_col, road_w);
		rough = mix(rough, 0.72, road_w);
	}

	// 8. Снег на высоких горах и в холодных зонах
	if (v_biome.b > 0.01) {
		vec3 snow_col = sample_triplanar_clean(snow_tex, v_world_pos, blend_w, vec3(0.72, 0.78, 0.86), far_blend);
		col = mix(col, snow_col, v_biome.b);
		rough = mix(rough, 0.92, v_biome.b);
	}

	// Мягкий рельефный AO в низинах/болотах и на крутых уступах
	float ao = 1.0 - v_biome.r * 0.12 - v_biome.a * 0.15;
	ALBEDO = col * ao;
	ROUGHNESS = rough;
	SPECULAR = mix(0.25, 0.45, 1.0 - rough);
}
