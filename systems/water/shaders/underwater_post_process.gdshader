shader_type canvas_item;
render_mode unshaded;

// Underwater screen treatment matched to SphereWorld's dark teal water surface.
// This is a camera post-process, not a second water-surface material.
uniform sampler2D screen_texture : hint_screen_texture, repeat_disable, filter_linear_mipmap;

uniform vec3 absorption_tint : source_color = vec3(0.62, 0.84, 0.82);
uniform vec3 haze_color : source_color = vec3(0.006, 0.052, 0.064);
uniform vec3 shaft_color : source_color = vec3(0.48, 0.72, 0.66);

uniform float absorption_strength : hint_range(0.0, 1.0, 0.01) = 0.38;
uniform float haze_strength : hint_range(0.0, 0.5, 0.01) = 0.10;
uniform float saturation : hint_range(0.0, 1.5, 0.01) = 0.88;

uniform float distortion_strength : hint_range(0.0, 0.004, 0.0001) = 0.00065;
uniform float distortion_speed : hint_range(0.0, 1.0, 0.01) = 0.10;
uniform float distortion_scale : hint_range(2.0, 80.0, 1.0) = 25.0;

// Screen-space light shaft origin. Default is just above the frame so shafts
// enter the view rather than creating a bright artificial sun spot in-frame.
uniform vec2 light_screen_uv = vec2(0.5, -0.18);
uniform float light_shafts_strength : hint_range(0.0, 0.25, 0.005) = 0.055;
uniform float light_shafts_falloff : hint_range(0.5, 5.0, 0.05) = 2.0;
uniform float light_shafts_sharpness : hint_range(2.0, 24.0, 1.0) = 10.0;
uniform float vignette_strength : hint_range(0.0, 0.3, 0.01) = 0.035;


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

	// Two broad, gently moving distortion fields. Keep this restrained: the
	// scene should still read clearly and the water boundary is handled by the
	// camera probe, not by a full-screen animated dissolve.
	float wave_a = noise2(aspect_uv * distortion_scale + vec2(t, -t * 0.63));
	float wave_b = noise2(aspect_uv * (distortion_scale * 1.63) + vec2(-t * 0.72, t * 0.84) + 13.7);
	vec2 distortion = vec2(wave_a - 0.5, wave_b - 0.5) * distortion_strength;
	vec2 sample_uv = clamp(uv + distortion, vec2(0.001), vec2(0.999));
	vec3 scene_color = textureLod(screen_texture, sample_uv, 0.0).rgb;

	// Red absorption and a muted teal shift, kept close to the surface shader's
	// deep-water palette instead of the previous bright cyan wash.
	vec3 absorbed_color = scene_color * absorption_tint;
	float luma = dot(absorbed_color, vec3(0.2126, 0.7152, 0.0722));
	absorbed_color = mix(vec3(luma), absorbed_color, saturation);
	vec3 result = mix(scene_color, absorbed_color, absorption_strength);
	result = mix(result, haze_color, haze_strength);

	// Soft stylized underwater light shafts. They add direction and depth but
	// remain subtle enough not to look like a radial screen-space lens effect.
	vec2 ray_delta = (uv - light_screen_uv) * vec2(aspect, 1.0);
	float ray_distance = length(ray_delta);
	float ray_angle = atan(ray_delta.y, ray_delta.x);
	float ray_noise = noise2(vec2(ray_angle * 2.2 + 5.1, ray_distance * 7.0 - t * 0.18));
	float ray_bands = 0.5 + 0.5 * sin(ray_angle * 17.0 + (ray_noise - 0.5) * 1.8);
	float ray_pattern = pow(max(ray_bands, 0.0), light_shafts_sharpness);
	float ray_falloff = exp(-ray_distance * light_shafts_falloff);
	float ray_mask = noise2(aspect_uv * 5.5 + vec2(0.0, -t * 0.12));
	float shafts = ray_pattern * ray_falloff * ray_mask * light_shafts_strength;
	result += shaft_color * shafts;

	vec2 centered = (uv - vec2(0.5)) * vec2(aspect, 1.0);
	float edge = smoothstep(0.32, 1.05, length(centered));
	result *= 1.0 - edge * vignette_strength;

	COLOR = vec4(result, 1.0);
}
