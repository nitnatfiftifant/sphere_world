shader_type canvas_item;

// Корректный захват экрана для Godot 4
uniform sampler2D screen_texture : hint_screen_texture, filter_linear_mipmap;

// 0.0 = обычная перспектива, 1.0 = максимальный эффект Панини
uniform float panini_amount : hint_range(0.0, 1.0) = 0.6;

// Компенсация зума: критически важна, чтобы "сжать" изображение обратно в полный экран
uniform float zoom_compensation : hint_range(0.8, 1.5) = 1.15;

void fragment() {
	// 1. Нормализуем UV в диапазон [-1, 1]
	vec2 uv = (UV - 0.5) * 2.0;
	
	// 2. Учитываем соотношение сторон, чтобы математика работала в "квадратном" пространстве
	float aspect = SCREEN_PIXEL_SIZE.y / SCREEN_PIXEL_SIZE.x;
	vec2 p = vec2(uv.x / aspect, uv.y);
	
	float r = length(p);
	float d = panini_amount;
	float R = r;
	
	// 3. Аналитическое (точное) обратное преобразование Панини.
	// Решаем квадратное уравнение вместо ненадежных циклов.
	if (r > 0.001 && d > 0.001) {
		float discriminant = (1.0 + d) * (1.0 + d) - 4.0 * d * r * r;
		if (discriminant > 0.0) {
			R = ((1.0 + d) - sqrt(discriminant)) / (2.0 * r);
		}
	}
	
	// 4. Восстанавливаем вектор с новой длиной
	vec2 u = (r > 0.001) ? (p / r) * R : p;
	
	// 5. Возвращаем соотношение сторон и переводим обратно в [0, 1]
	vec2 source_uv = vec2(u.x * aspect, u.y);
	source_uv = (source_uv + 1.0) * 0.5;
	
	// 6. Применяем компенсацию зума, чтобы заполнить весь экран
	source_uv = (source_uv - 0.5) * zoom_compensation + 0.5;
	
	// 7. Мягкий clamp предотвращает любые черные края из-за погрешностей float
	source_uv = clamp(source_uv, 0.0, 1.0);
	
	COLOR = texture(screen_texture, source_uv);
}
