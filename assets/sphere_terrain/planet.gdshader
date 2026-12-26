// InvertedPlanetShader.gdshader
// Шейдер для инвертированной планеты: игрок внутри сферы
shader_type spatial;
render_mode cull_front, world_vertex_coords;

// ============================================================================
// === БАЗОВЫЕ ФУНКЦИИ ========================================================
// ============================================================================

bool solveQuadratic(float a, float b, float c, inout float x0, inout float x1) 
{
	float discr = b * b - 4.0 * a * c;
	if(discr < 0.0) return false;
	else if(abs(discr) < 0.0001) x0 = x1 = -0.5 * b / a;
	else 
	{  
		float q = (abs(b) > 0.0001) ? -0.5 * (b + sqrt(discr)) : -0.5 * (b - sqrt(discr));
		x0 = q / a;
		x1 = c / q; 
	}
	if(x0 > x1) { float tmp = x1; x1 = x0; x0 = tmp; }    
	return true;
}

float raySphereIntersect(vec3 origin, vec3 normal, vec3 center, float radius)
{
	float t0, t1;
	vec3 L = origin - center;
	float a = dot(normal, normal);
	float b = 2.0 * dot(normal, L);
	float c = dot(L, L) - radius * radius;
	if(!solveQuadratic(a, b, c, t0, t1)) return -1.0;
	if(t0 < 0.0) { if(t1 < 0.0) return -1.0; t0 = t1; }
	return t0;
}

vec2 uvOnSphere(vec3 dir)
{
	float uvX = (atan(dir.y, length(vec2(dir.x, dir.z))) / PI) + 0.5;
	float uvY = ((atan(dir.x, dir.z) + PI) / TAU);
	return vec2(uvX, uvY);
}

float pseudoNoise(vec2 uv, float scale, float time) {
	vec2 p = uv * scale + time;
	return sin(p.x * 3.1416) * cos(p.y * 2.718) * 0.5 + 0.5;
}

float terrainNoise(vec3 dir, float scale, float detail, float time) {
	vec2 uv = uvOnSphere(dir) * scale;
	float n = pseudoNoise(uv, 1.0, time * 0.1);
	n += pseudoNoise(uv * 2.3, 0.5, time * 0.15) * 0.5;
	n += pseudoNoise(uv * 4.7, 0.25, time * 0.2) * 0.25;
	return n / (1.0 + 0.5 + 0.25);
}

float cloudMask(vec3 dir, float scale, float coverage, float time, float distortion) {
	vec2 uv = uvOnSphere(dir) * scale;
	for(float i = 1.0; i < 6.0; i += 1.0) {
		uv.x += distortion * sin(i * uv.y + time * 0.3);
		uv.y += distortion * cos(i * uv.x + time * 0.2);
	}
	float noise = pseudoNoise(uv, 1.0, time);
	return smoothstep(1.0 - coverage, 1.0 - coverage + 0.2, noise);
}

vec3 whorley(vec2 uv, float time, vec2 distortion)
{
	for(float i = 1.0; i < 10.0; i += 1.0) {
		uv.x += distortion.x * sin(i * uv.y + time);
		uv.y += distortion.y * cos(i * uv.x + time * 0.2);
	}
	return normalize(vec3(
		cos(uv.x + uv.y + 2.0),
		sin(uv.x + uv.y + 2.2),
		sin(uv.x + uv.y + 1.0) + cos(uv.x + uv.y + 1.5)
	));
}

vec3 whorleyOnSphere(vec3 dir, float time, vec2 scale, vec2 distortion)
{
	float delta = (dot(-normalize(dir * vec3(1,0,1)), vec3(0,0,1)) + 1.0) / 2.0;
	vec3 wosA = whorley(uvOnSphere(dir) * scale, time, distortion);
	vec3 wosB = whorley(uvOnSphere(-dir) * scale, time, distortion);
	return normalize(mix(wosA, wosB, delta));
}

vec3 transform(mat4 mtx, vec3 vec) { return (mtx * vec4(vec, 1.0)).rgb - mtx[3].rgb; }

float fresnelFunc(float val, vec3 normal, vec3 view, float str) {
	return clamp(mix(val, 0.0, dot(normal, view) * str), 0.0, 1.0);
}

vec3 atmosphereEffect(vec3 normal, vec3 view, vec3 color, float intensity, float power, float rimWidth) {
	float fres = pow(1.0 - max(0.0, dot(normal, view)), power);
	fres = smoothstep(0.0, rimWidth, fres);
	return color * fres * intensity;
}

float polarMask(vec3 dir, float size, float softness) {
	float latitude = abs(dir.y);
	return smoothstep(1.0 - size - softness, 1.0 - size, latitude);
}

float waterSpecular(vec3 normal, vec3 view, vec3 lightDir, float smoothness) {
	vec3 halfVec = normalize(view + lightDir);
	return pow(max(0.0, dot(normal, halfVec)), smoothness);
}

// ============================================================================
// === ПАРАМЕТРЫ (Godot 4.x: группы через комментарии с двоеточием) ==========
// ============================================================================

// Base Settings:
uniform float radius : hint_range(10, 2000) = 256.0;
uniform float animationSpeed : hint_range(0, 2) = 0.25;
uniform float distortionStrength : hint_range(0, 1) = 0.3;

// Planet Type:
uniform bool isTerrestrial = true;

// Ocean:
uniform vec3 oceanDeepColor : source_color = vec3(0.02, 0.08, 0.25);
uniform vec3 oceanShallowColor : source_color = vec3(0.05, 0.25, 0.45);
uniform float oceanSpecular : hint_range(0, 2) = 0.8;
uniform float oceanSmoothness : hint_range(1, 128) = 64.0;

// Terrain:
uniform vec3 landLowColor : source_color = vec3(0.15, 0.45, 0.12);
uniform vec3 landHighColor : source_color = vec3(0.55, 0.42, 0.25);
uniform vec3 snowColor : source_color = vec3(0.92, 0.95, 0.98);
uniform float snowThreshold : hint_range(0, 1) = 0.75;
uniform float terrainScale : hint_range(1, 100) = 18.0;
uniform float terrainDetail : hint_range(1, 5) = 3.0;

// Clouds:
uniform bool enableClouds = true;
uniform vec3 cloudColor : source_color = vec3(0.95, 0.95, 0.98);
uniform float cloudCoverage : hint_range(0, 1) = 0.5;
uniform float cloudScale : hint_range(1, 100) = 22.0;
uniform float cloudSpeed : hint_range(0, 1) = 0.15;
uniform float cloudOpacity : hint_range(0, 1) = 0.7;
uniform float cloudDistortion : hint_range(0, 1) = 0.25;

// Atmosphere:
uniform bool enableAtmosphere = true;
uniform vec3 atmosphereColor : source_color = vec3(0.35, 0.65, 1.0);
uniform float atmosphereIntensity : hint_range(0, 3) = 1.2;
uniform float atmosphereFresnelPower : hint_range(1, 10) = 3.0;
uniform float atmosphereRimWidth : hint_range(0.01, 1) = 0.15;

// Polar Caps:
uniform bool enablePolarCaps = true;
uniform float polarCapSize : hint_range(0, 1) = 0.25;
uniform float polarCapSoftness : hint_range(0.01, 0.5) = 0.15;

// Rim Glow:
uniform float rimRetraction : hint_range(0, 10) = 4.0;
uniform float rimBrightness : hint_range(0, 5) = 1.0;
uniform vec3 rimColor : source_color = vec3(0.7, 0.5, 0.3);

// ============================================================================
// === FRAGMENT ===============================================================
// ============================================================================

void fragment() 
{
	ALPHA_SCISSOR_THRESHOLD = 0.5;
	
	vec3 rayDir = normalize(transform(INV_VIEW_MATRIX, -VIEW));
	float t = raySphereIntersect(CAMERA_POSITION_WORLD - NODE_POSITION_WORLD, rayDir, vec3(0), radius);
	
	if(t > 0.0)
	{
		vec3 worldPos = CAMERA_POSITION_WORLD + (rayDir * t);
		vec3 dir = normalize(worldPos - NODE_POSITION_WORLD);
		
		// 🔥 Нормаль внутрь сферы (к центру)
		NORMAL = transform(VIEW_MATRIX, -dir);
		vec3 viewDir = normalize(VIEW);
		
		vec4 clipPos = PROJECTION_MATRIX * VIEW_MATRIX * vec4(worldPos, 1);
		DEPTH = clipPos.z / clipPos.w;
		
		vec3 localDir = transform(inverse(MODEL_MATRIX), dir);
		float time = TIME * animationSpeed;
		vec3 lightDir = normalize(vec3(1.0, 0.5, 0.3));
		
		vec3 finalColor = vec3(0.0);
		
		if(isTerrestrial)
		{
			// === 🌍 ЗЕМНАЯ ПЛАНЕТА ===
			float height = terrainNoise(localDir, terrainScale, terrainDetail, time);
			vec3 landColor = mix(landLowColor, landHighColor, smoothstep(0.3, 0.9, height));
			float snowMask = step(snowThreshold, height) * polarMask(localDir, polarCapSize, polarCapSoftness);
			landColor = mix(landColor, snowColor, snowMask);
			
			float oceanMask = smoothstep(0.45, 0.35, height);
			vec3 baseColor = mix(oceanDeepColor, oceanShallowColor, height * 0.5);
			baseColor = mix(baseColor, landColor, 1.0 - oceanMask);
			
			if(enableClouds) {
				float clouds = cloudMask(localDir, cloudScale, cloudCoverage, time + cloudSpeed * TIME, cloudDistortion);
				clouds *= (1.0 - oceanMask * 0.3);
				baseColor = mix(baseColor, cloudColor, clouds * cloudOpacity);
			}
			
			if(enablePolarCaps) {
				float polar = polarMask(localDir, polarCapSize, polarCapSoftness);
				polar *= smoothstep(0.6, 1.0, height);
				baseColor = mix(baseColor, snowColor, polar * 0.9);
			}
			
			float spec = waterSpecular(-dir, viewDir, lightDir, oceanSmoothness);
			spec *= oceanMask;
			baseColor += vec3(0.9, 0.95, 1.0) * spec * oceanSpecular * 0.5;
			
			finalColor = baseColor;
		}
		else
		{
			// === 🪐 ГАЗОВЫЙ ГИГАНТ ===
			finalColor = whorleyOnSphere(-localDir, time, vec2(20, 5), vec2(distortionStrength));
		}
		
		ALBEDO = finalColor;
		
		if(enableAtmosphere) {
			vec3 atm = atmosphereEffect(-dir, viewDir, atmosphereColor, atmosphereIntensity, atmosphereFresnelPower, atmosphereRimWidth);
			EMISSION = atm + fresnelFunc(0.25, NORMAL, VIEW, rimRetraction) * rimColor * rimBrightness;
		} else {
			EMISSION = fresnelFunc(0.25, NORMAL, VIEW, rimRetraction) * rimColor * rimBrightness;
		}
		
		ALPHA = 1.0;
	}
	else 
	{
		ALPHA = 0.0;
	}
}
