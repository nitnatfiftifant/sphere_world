shader_type canvas_item;

uniform sampler2D SCREEN_TEXTURE : hint_screen_texture, filter_nearest;

uniform float submerge_amount : hint_range(0.0, 1.0, 0.01) = 0.0;
uniform vec3 tint_color : source_color = vec3(0.08, 0.38, 0.45);
uniform float tint_strength : hint_range(0.0, 1.0, 0.05) = 0.6;
uniform float wave_amplitude : hint_range(0.0, 0.03, 0.001) = 0.009;
uniform float wave_frequency : hint_range(2.0, 40.0, 1.0) = 14.0;
uniform float wave_speed : hint_range(0.0, 5.0, 0.1) = 1.6;
uniform float psx_fps_snap : hint_range(0.0, 30.0, 1.0) = 12.0;
uniform float caustic_strength : hint_range(0.0, 0.5, 0.02) = 0.16;
uniform float vignette_strength : hint_range(0.0, 1.0, 0.05) = 0.65;

void fragment() {
	float s = clamp(submerge_amount, 0.0, 1.0);
	if (s <= 0.001) {
		COLOR = texture(SCREEN_TEXTURE, SCREEN_UV);
	} else {
		float t = TIME * wave_speed;
		if (psx_fps_snap > 0.5) {
			t = floor(t * psx_fps_snap) / psx_fps_snap;
		}

		// Плавное нарастание волнового искажения с глубиной погружения
		float amp = wave_amplitude * s;
		vec2 uv = SCREEN_UV;
		uv.x += sin(uv.y * wave_frequency + t * 2.1) * amp;
		uv.y += cos(uv.x * wave_frequency * 0.8 + t * 1.7) * (amp * 0.6);
		uv = clamp(uv, vec2(0.001), vec2(0.999));

		vec3 raw_col = texture(SCREEN_TEXTURE, SCREEN_UV).rgb;
		vec3 col = texture(SCREEN_TEXTURE, uv).rgb;

		// Подводная глубина и тинт
		vec3 tinted = mix(col, col * tint_color * 1.6 + tint_color * 0.22, tint_strength * s);

		// Пиксельные каустики сверху
		vec2 c_uv = floor(uv * vec2(64.0, 36.0)) / vec2(64.0, 36.0);
		float c_wave = sin(c_uv.x * 18.0 + t * 1.5) * cos(c_uv.y * 14.0 - t * 1.2);
		float caustic = step(0.65, c_wave) * (1.0 - uv.y) * caustic_strength * s;
		tinted += vec3(0.35, 0.85, 0.90) * caustic;

		// Глубокая подводная виньетка
		float dist = distance(SCREEN_UV, vec2(0.5));
		float vig = 1.0 - (vignette_strength * s) * smoothstep(0.35, 0.95, dist);
		tinted *= clamp(vig, 0.0, 1.0);

		COLOR = vec4(mix(raw_col, tinted, s), 1.0);
	}
}
