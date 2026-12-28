shader_type canvas_item;

// Basic Pannini inverse projection.
// The controller expands the source Camera3D FOV so the complete warped
// rectangle is sampled from valid source pixels. The values in level.tscn
// (panini_amount and zoom_compensation) can remain unchanged.

uniform sampler2D screen_texture : hint_screen_texture, repeat_disable, filter_linear;
uniform float panini_amount : hint_range(0.0, 1.0) = 0.331;
uniform float zoom_compensation : hint_range(0.5, 2.0, 0.01) = 1.5;
uniform float target_vertical_fov_degrees : hint_range(10.0, 150.0, 0.1) = 100.0;

void fragment() {
	float aspect = SCREEN_PIXEL_SIZE.y / max(SCREEN_PIXEL_SIZE.x, 0.000001);
	float d = max(panini_amount, 0.0);
	float zoom = max(zoom_compensation, 0.001);

	// This is the intended output FOV. zoom_compensation widens that view,
	// rather than pushing UVs outside the source image and clamping them.
	float target_tan_v = tan(radians(target_vertical_fov_degrees) * 0.5) * zoom;
	float target_tan_h = target_tan_v * aspect;

	// Compute the horizontal edge angle of the target perspective view.
	float cos_edge = inversesqrt(1.0 + target_tan_h * target_tan_h);
	float sin_edge = target_tan_h * cos_edge;
	float edge_scale = (d + 1.0) / max(d + cos_edge, 0.000001);

	// Plane-space limits of the Panini output rectangle.
	float h_limit = edge_scale * sin_edge;
	float v_limit = target_tan_v;
	float h = (SCREEN_UV.x * 2.0 - 1.0) * h_limit;
	float v = (SCREEN_UV.y * 2.0 - 1.0) * v_limit;

	// Inverse horizontal Panini mapping (the quadratic solution from the
	// original Pannini projection paper).
	float k = (h * h) / ((d + 1.0) * (d + 1.0));
	float discriminant = k * k * d * d - (k + 1.0) * (k * d * d - 1.0);
	discriminant = max(discriminant, 0.0);
	float cos_phi = clamp((-k * d + sqrt(discriminant)) / (k + 1.0), -1.0, 1.0);
	float scale = (d + 1.0) / max(d + cos_phi, 0.000001);
	float phi = atan(h, scale * cos_phi);
	float theta = atan(v / scale);

	// The input camera must render a wider rectilinear frustum than the final
	// Panini view. Its vertical tangent is derived from the same edge geometry
	// and is kept in sync by panini_projection_controller.gd.
	float source_tan_v = target_tan_v / max(edge_scale * cos_edge, 0.000001);
	float source_tan_h = source_tan_v * aspect;
	float source_x = tan(phi) / max(source_tan_h, 0.000001);
	float source_y = tan(theta) / max(cos(phi) * source_tan_v, 0.000001);

	vec2 source_uv = vec2(source_x, source_y) * 0.5 + 0.5;
	source_uv = clamp(source_uv, vec2(0.001), vec2(0.999));

	// Explicit LOD 0 avoids implicit mip selection from the nonlinear UV warp.
	COLOR = textureLod(screen_texture, source_uv, 0.0);
}
