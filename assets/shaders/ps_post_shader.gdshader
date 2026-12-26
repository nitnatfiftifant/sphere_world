shader_type canvas_item;

uniform sampler2D SCREEN_TEXTURE : hint_screen_texture, filter_nearest;

// Разрешение по вертикали (ширина подстраивается под соотношение сторон для квадратных пикселей)
uniform int resolution_y : hint_range(120, 540, 10) = 240;
uniform int color_bit_depth : hint_range(2, 8, 1) = 5; // 5 бит = 32 уровня на канал (PS1 15-bit RGB555)
uniform float dither_strength : hint_range(0.0, 2.0, 0.05) = 1.0;

// Лёгкая хроматическая аберрация и виньетка
uniform float chromatic_aberration : hint_range(0.0, 0.02, 0.001) = 0.002;
uniform float vignette_strength : hint_range(0.0, 1.0, 0.05) = 0.45;
uniform float vignette_radius : hint_range(0.2, 2.0, 0.05) = 1.1;

// Матрица Байера 4x4 для аутентичного PS1-дитеринга без мельтешения
float bayer4x4(ivec2 p) {
	const float m[16] = float[16](
		 0.0 / 16.0,  8.0 / 16.0,  2.0 / 16.0, 10.0 / 16.0,
		12.0 / 16.0,  4.0 / 16.0, 14.0 / 16.0,  6.0 / 16.0,
		 3.0 / 16.0, 11.0 / 16.0,  1.0 / 16.0,  9.0 / 16.0,
		15.0 / 16.0,  7.0 / 16.0, 13.0 / 16.0,  5.0 / 16.0
	);
	int idx = (p.y & 3) * 4 + (p.x & 3);
	return m[idx] - 0.5;
}

void fragment() {
	float aspect = SCREEN_PIXEL_SIZE.y / max(SCREEN_PIXEL_SIZE.x, 0.00001);
	vec2 virt_res = vec2(float(resolution_y) * aspect, float(resolution_y));
	vec2 px = 1.0 / virt_res;
	vec2 uv = (floor(SCREEN_UV * virt_res) + 0.5) * px;

	vec3 col;
	if (chromatic_aberration > 0.0001) {
		vec2 offset = (uv - 0.5) * chromatic_aberration;
		col.r = texture(SCREEN_TEXTURE, uv + offset).r;
		col.g = texture(SCREEN_TEXTURE, uv).g;
		col.b = texture(SCREEN_TEXTURE, uv - offset).b;
	} else {
		col = texture(SCREEN_TEXTURE, uv).rgb;
	}

	// Виньетка до квантования, чтобы переходы в тень дитерились естественно
	if (vignette_strength > 0.0) {
		float dist = distance(SCREEN_UV, vec2(0.5));
		float vignette = 1.0 - vignette_strength * smoothstep(vignette_radius * 0.45, vignette_radius, dist);
		col *= clamp(vignette, 0.0, 1.0);
	}

	// Упорядоченный дитеринг Байера + квантование цвета
	float levels = pow(2.0, float(color_bit_depth)) - 1.0;
	ivec2 pix_coord = ivec2(floor(SCREEN_UV * virt_res));
	float dither = bayer4x4(pix_coord) * (dither_strength / levels);
	col = clamp(floor((col + dither) * levels + 0.5) / levels, 0.0, 1.0);

	COLOR = vec4(col, 1.0);
}
