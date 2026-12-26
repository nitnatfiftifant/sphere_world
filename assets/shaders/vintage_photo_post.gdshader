shader_type canvas_item;

uniform sampler2D SCREEN_TEXTURE : hint_screen_texture, filter_linear;

uniform float grain_strength : hint_range(0.0, 0.15, 0.005) = 0.032;
uniform float chromatic_aberration : hint_range(0.0, 0.01, 0.0005) = 0.0018;
uniform float vignette_strength : hint_range(0.0, 1.0, 0.05) = 0.38;
uniform float vignette_radius : hint_range(0.2, 2.0, 0.05) = 1.15;

// Локальная цветокоррекция (обновляется из LocalGradingController по биому игрока)
uniform float saturation : hint_range(0.2, 1.5, 0.02) = 0.84;
uniform float contrast : hint_range(0.7, 1.5, 0.02) = 1.08;
uniform vec3 shadow_tint : source_color = vec3(0.04, 0.05, 0.07);
uniform vec3 highlight_tint : source_color = vec3(1.02, 0.99, 0.93);
uniform vec3 local_tint : source_color = vec3(1.0, 1.0, 1.0);

float hash12(vec2 p) {
	vec3 p3 = fract(vec3(p.xyx) * 0.1031);
	p3 += dot(p3, p3.yzx + 33.33);
	return fract((p3.x + p3.y) * p3.z);
}

void fragment() {
	vec2 uv = SCREEN_UV;
	vec3 col;
	if (chromatic_aberration > 0.0001) {
		vec2 off = (uv - 0.5) * chromatic_aberration;
		col.r = texture(SCREEN_TEXTURE, uv + off).r;
		col.g = texture(SCREEN_TEXTURE, uv).g;
		col.b = texture(SCREEN_TEXTURE, uv - off).b;
	} else {
		col = texture(SCREEN_TEXTURE, uv).rgb;
	}

	// Лёгкая плёночная S-кривая контраста и локальный сдвиг цвета
	col = clamp((col - 0.5) * contrast + 0.5, 0.0, 1.0);
	float luma = dot(col, vec3(0.299, 0.587, 0.114));
	col = mix(vec3(luma), col, saturation);

	// Тонирование теней (слегка приподнятый холодный чёрный) и светов (тёплая бумага)
	col = mix(shadow_tint, highlight_tint, col);
	col *= local_tint;

	// Мягкая виньетка старого объектива
	if (vignette_strength > 0.0) {
		float dist = distance(uv, vec2(0.5));
		float vig = 1.0 - vignette_strength * smoothstep(vignette_radius * 0.42, vignette_radius, dist);
		col *= clamp(vig, 0.0, 1.0);
	}

	// Тонкое плёночное зерно
	if (grain_strength > 0.0001) {
		float n = hash12(FRAGCOORD.xy + fract(TIME * 13.37) * 512.0) - 0.5;
		col += vec3(n * grain_strength);
	}

	COLOR = vec4(clamp(col, 0.0, 1.0), 1.0);
}
