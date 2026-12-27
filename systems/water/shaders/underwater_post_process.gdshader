shader_type canvas_item;
render_mode unshaded;

uniform sampler2D screen_texture : hint_screen_texture, repeat_disable, filter_linear_mipmap;

uniform vec3 absorption_tint : source_color = vec3(0.54, 0.78, 0.76);
uniform vec3 haze_color : source_color = vec3(0.012, 0.075, 0.075);
uniform vec3 shaft_color : source_color = vec3(0.42, 0.72, 0.66);

uniform float absorption_strength : hint_range(0.0, 1.0, 0.01) = 0.58;
uniform float haze_strength : hint_range(0.0, 0.5, 0.01) = 0.13;
uniform float saturation : hint_range(0.0, 1.5, 0.01) = 0.82;
uniform float distortion_strength : hint_range(0.0, 0.01, 0.0001) = 0.0016;
uniform float distortion_speed : hint_range(0.0, 1.0, 0.01) = 0.14;
uniform float distortion_scale : hint_range(2.0, 80.0, 1.0) = 18.0;
uniform float light_shafts_strength : hint_range(0.0, 0.4, 0.005) = 0.10;
uniform float vignette_strength : hint_range(0.0, 0.3, 0.01) = 0.04;

float hash21(vec2 p) {
	p = fract(p * vec2(123.34, 456.21));
	p += dot(p, p + 45.32);
	return fract(p.x * p.y);
}

float noise2(vec2 p) {
	vec2 cell = floor(p);
	vec2 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);
	float a = hash21(cell);
	float b = hash21(cell + vec2(1.0, 0.0));
	float c = hash21(cell + vec2(0.0, 1.0));
	float d = hash21(cell + vec2(1.0, 1.0));
	return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

void fragment() {
	vec2 uv = SCREEN_UV;
	float aspect = SCREEN_PIXEL_SIZE.y / max(SCREEN_PIXEL_SIZE.x, 0.000001);
	vec2 aspect_uv = uv * vec2(aspect, 1.0);
	float t = TIME * distortion_speed;

	float wave_a = noise2(aspect_uv * distortion_scale + vec2(t, -t * 0.63));
	float wave_b = noise2(aspect_uv * (distortion_scale * 1.47) + vec2(-t * 0.71, t * 0.82) + 11.3);
	vec2 distortion = vec2(wave_a - 0.5, wave_b - 0.5) * distortion_strength;
	vec2 sample_uv = clamp(uv + distortion, vec2(0.001), vec2(0.999));
	vec3 scene_color = textureLod(screen_texture, sample_uv, 0.0).rgb;

	vec3 absorbed_color = scene_color * absorption_tint;
	float luminance = dot(absorbed_color, vec3(0.2126, 0.7152, 0.0722));
	absorbed_color = mix(vec3(luminance), absorbed_color, saturation);
	vec3 result = mix(scene_color, absorbed_color, absorption_strength);
	result = mix(result, haze_color, haze_strength);

	// Broad diagonal light bands, kept subtle and screen-space only.
	float ray_noise = noise2(aspect_uv * 4.0 + vec2(0.0, -t * 0.18));
	float ray_phase = uv.x * 9.0 + uv.y * 3.2 + (ray_noise - 0.5) * 1.5 + t * 0.08;
	float ray_bands = pow(max(0.0, sin(ray_phase)), 10.0);
	float ray_mask = (1.0 - smoothstep(0.12, 0.92, uv.y)) * noise2(aspect_uv * 7.0 + t * 0.04);
	result += shaft_color * ray_bands * ray_mask * light_shafts_strength;

	vec2 centered = (uv - vec2(0.5)) * vec2(aspect, 1.0);
	float edge = smoothstep(0.32, 1.05, length(centered));
	result *= 1.0 - edge * vignette_strength;

	COLOR = vec4(result, 1.0);
}
