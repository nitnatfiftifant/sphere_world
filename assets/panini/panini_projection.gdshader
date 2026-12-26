shader_type canvas_item;

uniform sampler2D screen_texture : hint_screen_texture, filter_linear_mipmap;
uniform float panini_amount : hint_range(0.0, 1.0) = 0.6;
uniform float zoom_compensation : hint_range(0.8, 1.5) = 1.15;

void fragment() {
	// 1. Нормализуем UV в диапазон [-1, 1]
	vec2 p = (UV - 0.5) * 2.0;
	
	// 2. Соотношение сторон (ширина / высота)
	float aspect = SCREEN_PIXEL_SIZE.y / SCREEN_PIXEL_SIZE.x;
	
	// 3. Приводим прямоугольник экрана к идеальному квадрату [-1, 1]
	// Это гарантирует, что математика Панини не будет искажать одну из осей
	float max_dim = max(aspect, 1.0);
	p *= vec2(aspect, 1.0) / max_dim;
	
	float r2 = dot(p, p);
	float d = panini_amount;
	vec2 u = p;
	
	// 4. Аналитическое обратное преобразование Панини (без циклов, 100% точность)
	if (r2 > 1e-6 && d > 1e-6) {
		float r = sqrt(r2);
		float discriminant = (1.0 + d) * (1.0 + d) - 4.0 * d * r2;
		
		if (discriminant > 0.0) {
			float r_persp = ((1.0 + d) - sqrt(discriminant)) / (2.0 * r);
			u = p * (r_persp / r);
		}
	}
	
	// 5. Возвращаем исходное соотношение сторон (растягиваем квадрат обратно в прямоугольник)
	u *= max_dim / vec2(aspect, 1.0);
	
	// 6. Переводим обратно в диапазон UV [0, 1]
	vec2 source_uv = u * 0.5 + 0.5;
	
	// 7. Компенсация зума (масштабирование от центра экрана)
	source_uv = (source_uv - 0.5) * zoom_compensation + 0.5;
	
	// 8. Жесткий clamp предотвращает любые черные края из-за погрешностей float
	source_uv = clamp(source_uv, 0.0, 1.0);
	
	COLOR = texture(screen_texture, source_uv);
}
