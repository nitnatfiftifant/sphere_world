shader_type canvas_item;
render_mode unshaded;

uniform sampler2D screen_texture : hint_screen_texture, repeat_disable, filter_linear_mipmap;
uniform vec3 absorption_tint : source_color = vec3(0.48, 0.82, 0.91);
uniform vec3 underwater_haze_color : source_color = vec3(0.012, 0.095, 0.13);
uniform vec3 shaft_color : source_color = vec3(0.20, 0.55, 0.62);
uniform float absorption_strength : hint_range(0.0, 1.0, 0.01) = 0.78;
uniform float haze_strength : hint_range(0.0, 1.0, 0.01) = 0.28;
uniform float distortion_strength : hint_range(0.0, 0.004, 0.0001) = 0.0007;
uniform float distortion_speed : hint_range(0.0, 1.0, 0.01) = 0.11;
uniform float saturation : hint_range(0.0, 1.5, 0.01) = 0.78;
uniform vec2 light_screen_uv = vec2(0.5, 0.18);
uniform float light_visibility : hint_range(0.0, 1.0, 0.01) = 0.0;
uniform float light_shafts_strength : hint_range(0.0, 0.5, 0.01) = 0.10;
uniform float vignette_strength : hint_range(0.0, 0.5, 0.01) = 0.07;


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
	float time_value = TIME * distortion_speed;
	float aspect = SCREEN_PIXEL_SIZE.y / max(SCREEN_PIXEL_SIZE.x, 0.000001);
	vec2 flow = uv * vec2(aspect, 1.0);
	float warp_a = noise2(flow * 32.0 + vec2(time_value, -time_value * 0.7));
	float warp_b = noise2(flow * 61.0 + vec2(-time_value * 0.6, time_value * 0.9));
	vec2 distortion = vec2(warp_a - 0.5, warp_b - 0.5) * distortion_strength;
	vec2 sample_uv = clamp(uv + distortion, vec2(0.001), vec2(0.999));
	vec3 scene_color = textureLod(screen_texture, sample_uv, 0.0).rgb;

	// Approximate Beer-Lambert absorption: red is removed most strongly,
	// followed by green. The post-process is hard-switched at the water boundary.
	vec3 absorbed = scene_color * absorption_tint;
	float luminance = dot(absorbed, vec3(0.2126, 0.7152, 0.0722));
	absorbed = mix(vec3(luminance), absorbed, saturation);
	vec3 result = mix(scene_color, absorbed, absorption_strength);
	result = mix(result, underwater_haze_color, haze_strength);

	// Stylized screen-space shafts from the projected water light source.
	// These are a visual approximation, not volumetric shadows or true ray tracing.
	vec2 to_pixel = (uv - light_screen_uv) * vec2(aspect, 1.0);
	float radial_distance = length(to_pixel);
	float angle = atan(to_pixel.y, to_pixel.x);
	float ray_noise = noise2(vec2(angle * 2.7 + 4.0, radial_distance * 8.0 - time_value * 0.2));
	float ray_pattern = 0.5 + 0.5 * sin(angle * 19.0 + (ray_noise - 0.5) * 2.4);
	ray_pattern = pow(max(ray_pattern, 0.0), 9.0);
	float ray_falloff = exp(-radial_distance * 2.7);
	float ray_mask = noise2(flow * 7.0 + vec2(0.0, -time_value * 0.16));
	float shafts = ray_pattern * ray_falloff * ray_mask * light_visibility * light_shafts_strength;
	result += shaft_color * shafts;

	vec2 centered = (uv - vec2(0.5)) * vec2(aspect, 1.0);
	float edge = smoothstep(0.30, 0.92, length(centered));
	result *= 1.0 - edge * vignette_strength;

	COLOR = vec4(result, 1.0);
}
