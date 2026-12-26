shader_type spatial;
render_mode unshaded, cull_back;

uniform vec3 core_void_color : source_color = vec3(0.01, 0.0, 0.03);
uniform vec3 magic_deep_color : source_color = vec3(0.28, 0.05, 0.65);
uniform vec3 magic_cyan_color : source_color = vec3(0.15, 0.85, 0.95);
uniform vec3 plasma_color : source_color = vec3(1.0, 0.35, 0.12);
uniform vec3 inner_fire_color : source_color = vec3(1.0, 0.96, 0.78);

uniform float spike_amplitude : hint_range(0.0, 18.0, 0.5) = 9.5;
uniform float twist_amount : hint_range(0.0, 4.0, 0.1) = 1.6;
uniform float speed : hint_range(0.0, 4.0, 0.1) = 0.85;
uniform float psx_fps_snap : hint_range(0.0, 30.0, 1.0) = 14.0;
uniform float color_bands : hint_range(3.0, 16.0, 1.0) = 8.0;
uniform float emission_boost : hint_range(1.0, 6.0, 0.2) = 2.8;

varying vec3 v_dir;
varying float v_disp;

float hash31(vec3 p) {
	p = fract(p * 0.1031);
	p += dot(p, p.yzx + 33.33);
	return fract((p.x + p.y) * p.z);
}

vec3 hash33(vec3 p) {
	p = vec3(
		dot(p, vec3(127.1, 311.7, 74.7)),
		dot(p, vec3(269.5, 183.3, 246.1)),
		dot(p, vec3(113.5, 271.9, 124.6))
	);
	return fract(sin(p) * 43758.5453123);
}

float noise3d(vec3 p) {
	vec3 i = floor(p);
	vec3 f = fract(p);
	f = f * f * (3.0 - 2.0 * f);

	float n000 = hash31(i + vec3(0.0, 0.0, 0.0));
	float n100 = hash31(i + vec3(1.0, 0.0, 0.0));
	float n010 = hash31(i + vec3(0.0, 1.0, 0.0));
	float n110 = hash31(i + vec3(1.0, 1.0, 0.0));
	float n001 = hash31(i + vec3(0.0, 0.0, 1.0));
	float n101 = hash31(i + vec3(1.0, 0.0, 1.0));
	float n011 = hash31(i + vec3(0.0, 1.0, 1.0));
	float n111 = hash31(i + vec3(1.0, 1.0, 1.0));

	float nx00 = mix(n000, n100, f.x);
	float nx10 = mix(n010, n110, f.x);
	float nx01 = mix(n001, n101, f.x);
	float nx11 = mix(n011, n111, f.x);

	return mix(mix(nx00, nx10, f.y), mix(nx01, nx11, f.y), f.z);
}

float fbm(vec3 p) {
	float v = 0.0;
	float a = 0.5;
	for (int i = 0; i < 3; i++) {
		v += a * noise3d(p);
		p = p * 2.07 + vec3(1.7, 9.2, 4.3);
		a *= 0.5;
	}
	return v;
}

// 3D Вороной для энергетических трещин/жил сингулярности
float voronoi_edge(vec3 p) {
	vec3 i = floor(p);
	vec3 f = fract(p);
	float d1 = 8.0;
	float d2 = 8.0;
	for (int z = -1; z <= 1; z++) {
		for (int y = -1; y <= 1; y++) {
			for (int x = -1; x <= 1; x++) {
				vec3 g = vec3(float(x), float(y), float(z));
				vec3 o = hash33(i + g);
				vec3 r = g + o - f;
				float d = dot(r, r);
				if (d < d1) {
					d2 = d1;
					d1 = d;
				} else if (d < d2) {
					d2 = d;
				}
			}
		}
	}
	return sqrt(d2) - sqrt(d1);
}

void vertex() {
	float t = TIME * speed;
	if (psx_fps_snap > 0.5) {
		t = floor(t * psx_fps_snap) / psx_fps_snap;
	}

	vec3 dir = normalize(VERTEX);

	// Скручивание пространства вокруг оси Y
	float tw = dir.y * twist_amount + sin(t * 0.7) * 0.6;
	float cs = cos(tw);
	float sn = sin(tw);
	vec3 twisted = dir;
	twisted.xz = mat2(vec2(cs, -sn), vec2(sn, cs)) * dir.xz;

	// Пульсирующие магические протуберанцы + волны сингулярности
	float n1 = fbm(twisted * 2.6 + vec3(t * 0.45, -t * 0.35, t * 0.3));
	float n2 = fbm(twisted * 5.2 - vec3(t * 0.6, t * 0.25, -t * 0.5));
	float spikes = pow(clamp(n1 * 0.8 + n2 * 0.45, 0.0, 1.2), 2.4);
	float breath = sin(t * 1.4 + dir.y * 4.0) * 0.15;

	float disp = (spikes - 0.28 + breath) * spike_amplitude;
	VERTEX += NORMAL * disp;

	v_dir = twisted;
	v_disp = clamp(spikes, 0.0, 1.0);
}

void fragment() {
	float t = TIME * speed;
	if (psx_fps_snap > 0.5) {
		t = floor(t * psx_fps_snap) / psx_fps_snap;
	}

	float ndotv = clamp(dot(normalize(NORMAL), normalize(VIEW)), 0.0, 1.0);
	float rim = 1.0 - ndotv;

	// Магические трещины (жилы энергии)
	float v_edge = voronoi_edge(v_dir * 3.8 + vec3(0.0, t * 0.3, 0.0));
	float veins = 1.0 - smoothstep(0.02, 0.18, v_edge);

	// Перелив спектра материи/магии
	float swirl = fbm(v_dir * 4.5 + vec3(t * 0.5, -t * 0.4, 0.0));
	float energy = clamp(v_disp * 0.75 + swirl * 0.5 + rim * 0.35, 0.0, 1.0);
	float q_energy = floor(energy * color_bands) / color_bands;

	// База: тёмное ядро -> фиолетовая магия -> оранжевая плазма -> белое золото на пиках протуберанцев
	vec3 col = mix(core_void_color, magic_deep_color, smoothstep(0.08, 0.42, q_energy));
	col = mix(col, plasma_color, smoothstep(0.38, 0.72, q_energy));
	col = mix(col, inner_fire_color, smoothstep(0.68, 0.95, q_energy));

	// Бирюзовые/фиолетовые эфирные жилы и корона по краю
	col = mix(col, magic_cyan_color, veins * (0.45 + rim * 0.55));
	col += magic_cyan_color * pow(rim, 3.0) * 0.9;
	col += inner_fire_color * veins * v_disp * 0.8;

	ALBEDO = col * emission_boost;
}
