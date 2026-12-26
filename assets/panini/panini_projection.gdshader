shader_type canvas_item;

// Uniform для захвата экрана (Godot 4 синтаксис)
uniform sampler2D screen_texture : hint_screen_texture, filter_linear_mipmap;

// 0.0 = обычная перспектива, 1.0 = максимальный эффект Панини
uniform float panini_amount : hint_range(0.0, 1.0) = 0.6;

// Компенсация зума: проекция Панини естественным образом "отдаляет" камеру.
// Этот параметр позволяет немного приблизить изображение, чтобы сохранить привычный FOV.
uniform float zoom_compensation : hint_range(0.8, 1.5) = 1.15;

void fragment() {
	// Преобразуем UV из [0, 1] в [-1, 1] с учетом соотношения сторон экрана
	vec2 uv = (UV - 0.5) * 2.0;
	float aspect = SCREEN_PIXEL_SIZE.y / SCREEN_PIXEL_SIZE.x;
	uv.x *= aspect;
	
	float d = panini_amount;
	vec2 p = uv; // Целевые координаты Панини
	vec2 x = uv; // Начальное приближение для перспективных координат
	
	// Фиксированная итерация для точного обратного преобразования Панини.
	// Математика: если p = x * (1 + d) / (dot(x, x) + d),
	// то x = p * (dot(x, x) + d) / (1 + d).
	// 3-4 итераций достаточно для идеальной визуальной точности на GPU.
	for (int i = 0; i < 4; i++) {
		x = p * (dot(x, x) + d) / (1.0 + d);
	}
	
	// Преобразуем обратно в [0, 1] и применяем компенсацию зума
	vec2 source_uv = (x / aspect + 1.0) * 0.5;
	source_uv = (source_uv - 0.5) * zoom_compensation + 0.5;
	
	// Если координаты вышли за пределы [0, 1], заполняем черным (или цветом фона)
	if (source_uv.x < 0.0 || source_uv.x > 1.0 || source_uv.y < 0.0 || source_uv.y > 1.0) {
		COLOR = vec4(0.0, 0.0, 0.0, 1.0);
	} else {
		COLOR = texture(screen_texture, source_uv);
	}
}
