//shader_type spatial;
shader_type canvas_item;
//render_mode unshaded, depth_draw_always, cull_disabled, depth_test_disabled;

// === ВХОДНЫЕ ДАННЫЕ ===
uniform sampler2D source_texture : source_color, filter_linear, repeat_disable;

// === НАСТРОЙКИ ПРОЕКЦИИ ===
uniform int projection_mode : hint_enum("Rectilinear:0,Panini:1");
uniform float strength : hint_range(0.0, 1.0);      // Параметр D для Панини
uniform float fill : hint_range(0.0, 1.0);          // Авто-зум для обрезки углов
uniform float fov_deg : hint_range(0.0, 179.0);     // Угол обзора в градусах

// === ХРОМАТИЧЕСКАЯ АБЕРРАЦИЯ ===
uniform float ca_amount : hint_range(0.0, 1.0);
uniform float ca_spread : hint_range(0.01, 1.0);

// === ВИГНЕТКА ===
uniform float vignette_strength : hint_range(0.0, 1.0);
uniform float vignette_spread : hint_range(0.0, 1.0);

// === КАЧЕСТВО ===
uniform int max_aniso_radius : hint_range(1, 5, 1);

// === КОНСТАНТЫ ===
const float EPS = 1e-6;

// === УТИЛИТЫ ===
float gain(float x) {
	return 1.0 / (1.0 - min(x, 0.9999)) - 1.0;
}

vec3 ray_rectilinear(vec2 p) {
	return normalize(vec3(p, 1.0));
}

vec3 ray_panini(vec2 p, float d) {
	float denom = d + sqrt(1.0 + dot(p, p));
	float k = (d + 1.0) / denom;
	return normalize(vec3(p * k, 1.0));
}

vec3 get_view_ray(vec2 screen_uv, float aspect) {
	vec2 ndc = screen_uv * 2.0 - 1.0;
	ndc.x *= aspect;
	
	float half_fov_rad = radians(fov_deg) * 0.5;
	vec2 projected = ndc * tan(half_fov_rad);
	
	vec3 rect_ray = ray_rectilinear(projected);
	
	if (projection_mode == 1 && strength > 0.0) {
		return ray_panini(projected, strength);
	}
	
	return rect_ray;
}

float vignette_cos4(vec3 ray) {
	float cos_t = clamp(ray.z / length(ray), 0.0, 1.0);
	float c2 = cos_t * cos_t;
	return c2 * c2;
}

// === VERTEX ===
//void vertex() {
	//POSITION = vec4(UV * 2.0 - 1.0, 0.0, 1.0);
//}

// === FRAGMENT ===
void fragment() {
	vec2 tex_size = vec2(textureSize(source_texture, 0));
	float aspect = tex_size.x / max(tex_size.y, 1.0);
	
	vec2 screen_uv = UV;
	vec3 ray = get_view_ray(screen_uv, aspect);
	
	if (ray.z <= EPS) {
		COLOR.rgb = vec3(0.0);
		//ALBEDO = vec3(0.0);
	}
	
	vec2 source_uv = (ray.xy / ray.z) * 0.5 + 0.5;
	if (source_uv.x < 0.0 || source_uv.x > 1.0 || source_uv.y < 0.0 || source_uv.y > 1.0) {
	COLOR.rgb = vec3(0.0);}
	
	// Авто-зум (fill)
	if (fill > 0.0) {
		float zoom = 1.0 + fill * 0.3;
		source_uv = (source_uv - 0.5) * zoom + 0.5;
	}
	
	// Сэмплирование с производными для анизотропии
	vec2 dx = dFdx(source_uv);
	vec2 dy = dFdy(source_uv);
	vec3 color = textureGrad(source_texture, source_uv, dx, dy).rgb;
	
	// Хроматическая аберрация (упрощённая)
	if (ca_amount > EPS) {
		vec2 offset = (source_uv - 0.5) * ca_amount * gain(ca_spread);
		float r = texture(source_texture, source_uv + offset * vec2(1.0, 0.8)).r;
		float g = texture(source_texture, source_uv).g;
		float b = texture(source_texture, source_uv - offset * vec2(0.8, 1.0)).b;
		color = vec3(r, g, b);
	}
	
	// Вигнетка
	if (vignette_strength > EPS) {
		float v = vignette_cos4(ray);
		v = pow(v, gain(1.0 - vignette_spread));
		color *= mix(1.0, v, vignette_strength);
	}
	
	COLOR.rgb = color;
}
