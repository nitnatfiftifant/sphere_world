bl_info = {
    "name": "SphereWorld",
    "author": "SphereWorld",
    "version": (0, 3, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Reversible spherical cube-net editor with packed RGBA terrain masks",
    "category": "Add Mesh",
}

import bpy
import bmesh
import math
from mathutils import Vector
from bpy.props import FloatProperty, IntProperty, BoolProperty, PointerProperty, StringProperty


# -----------------------------------------------------------------------------
# CONSTANTS
# -----------------------------------------------------------------------------

ROOT_FLAG = "sw_is_planet_root"
ROLE_KEY = "sw_role"
FACE_KEY = "sw_face_index"
ID_ATTRIBUTE = "sw_vertex_id"
BASE_POSITION_ATTRIBUTE = "sw_base_position"
BASE_FLAT_POSITION_ATTRIBUTE = "sw_base_flat_position"
FRAME_X_ATTRIBUTE = "sw_frame_x"
FRAME_Y_ATTRIBUTE = "sw_frame_y"
FRAME_N_ATTRIBUTE = "sw_frame_n"
FLAT_CHART_ATTRIBUTE = "sw_flat_chart_face"

MASK_ATTRIBUTE = "sw_terrain_color"
BASE_MASK_ATTRIBUTE = "sw_base_terrain_color"
MASK_PROXY_ATTRIBUTE = "sw_mask_paint_proxy"
SNOW_LEGACY_ATTRIBUTE = "sw_legacy_snow_mask"
BASE_SNOW_LEGACY_ATTRIBUTE = "sw_base_legacy_snow_mask"
MASK_CHANNELS = {"grass": 0, "rock": 1, "dirt": 2, "sand": 3}
MASK_NAMES = tuple(MASK_CHANNELS.keys())
LEGACY_MASK_NAMES = ("grass", "rock", "dirt", "sand", "snow")
DEFAULT_MASK_COLOR = (1.0, 0.0, 0.0, 0.0)  # Grass is the initial surface.
SCULPT_MODES = {"SCULPT", "PAINT_VERTEX", "VERTEX_PAINT"}

# name, fixed axis, fixed sign, U axis, V axis, net origin, net U, net V
FACE_DEFS = (
    ("+Z", 2,  1, 0, 1, ( 0.0,  0.0), ( 1.0, 0.0), (0.0,  1.0)),
    ("+X", 0,  1, 1, 2, ( 2.0,  0.0), ( 0.0, 1.0), (-1.0, 0.0)),
    ("-X", 0, -1, 1, 2, (-2.0,  0.0), ( 0.0, 1.0), ( 1.0, 0.0)),
    ("+Y", 1,  1, 0, 2, ( 0.0,  2.0), ( 1.0, 0.0), ( 0.0,-1.0)),
    ("-Y", 1, -1, 0, 2, ( 0.0, -2.0), ( 1.0, 0.0), ( 0.0, 1.0)),
    ("-Z", 2, -1, 0, 1, ( 4.0,  0.0), (-1.0, 0.0), ( 0.0, 1.0)),
)

_tracked_sculpt_object_name = None
_paint_session = None


def get_settings(context):
    return context.scene.swpb_settings


def _position_epsilon(radius):
    return max(1.0e-5, abs(radius) * 1.0e-7)


# -----------------------------------------------------------------------------
# REVERSIBLE FLAT-NET / SPHERE MAPPING
# -----------------------------------------------------------------------------

def _make_chart_frame(base_position, face_index, radius):
    if radius <= 0.0:
        raise ValueError("Planet radius must be positive")
    if face_index < 0 or face_index >= len(FACE_DEFS):
        raise ValueError(f"Invalid chart face index: {face_index}")

    base_position = Vector(base_position)
    radial_length = base_position.length
    if radial_length <= 1.0e-8:
        raise ValueError("Reference vertex is too close to the planet centre")

    name, fixed_axis, sign, u_axis, v_axis, _origin, u_basis, v_basis = FACE_DEFS[face_index]
    normal = base_position / radial_length
    denominator = normal[fixed_axis] * float(sign)
    if denominator <= 1.0e-8:
        raise ValueError(f"Reference vertex does not belong to the {name} chart")

    u = normal[u_axis] / denominator
    v = normal[v_axis] / denominator
    cube_length = math.sqrt(1.0 + u * u + v * v)

    axis_u = Vector((0.0, 0.0, 0.0))
    axis_v = Vector((0.0, 0.0, 0.0))
    axis_u[u_axis] = 1.0
    axis_v[v_axis] = 1.0
    derivative_u = (axis_u - normal * normal[u_axis]) / cube_length
    derivative_v = (axis_v - normal * normal[v_axis]) / cube_length

    scale = radial_length / float(radius)
    frame_x = (derivative_u * u_basis[0] + derivative_v * v_basis[0]) * scale
    frame_y = (derivative_u * u_basis[1] + derivative_v * v_basis[1]) * scale
    frame_n = normal

    gram_xx = frame_x.dot(frame_x)
    gram_xy = frame_x.dot(frame_y)
    gram_yy = frame_y.dot(frame_y)
    determinant = gram_xx * gram_yy - gram_xy * gram_xy
    if determinant <= 1.0e-12:
        raise ValueError(f"Degenerate flat chart frame at a vertex of {name}")
    return frame_x, frame_y, frame_n


def flat_to_sphere(flat_co, base_flat_co, base_position, frame_x, frame_y, frame_n):
    delta = Vector(flat_co) - Vector(base_flat_co)
    return (Vector(base_position) + Vector(frame_x) * delta.x
            + Vector(frame_y) * delta.y + Vector(frame_n) * delta.z)


def sphere_to_flat(sphere_co, base_flat_co, base_position, frame_x, frame_y, frame_n):
    delta = Vector(sphere_co) - Vector(base_position)
    frame_x = Vector(frame_x)
    frame_y = Vector(frame_y)
    frame_n = Vector(frame_n).normalized()
    delta_n = delta.dot(frame_n)
    tangent_delta = delta - frame_n * delta_n

    gram_xx = frame_x.dot(frame_x)
    gram_xy = frame_x.dot(frame_y)
    gram_yy = frame_y.dot(frame_y)
    rhs_x = frame_x.dot(tangent_delta)
    rhs_y = frame_y.dot(tangent_delta)
    determinant = gram_xx * gram_yy - gram_xy * gram_xy
    if determinant <= 1.0e-12:
        raise ValueError("Stored flat chart frame is degenerate")

    delta_x = (rhs_x * gram_yy - rhs_y * gram_xy) / determinant
    delta_y = (rhs_y * gram_xx - rhs_x * gram_xy) / determinant
    return Vector(base_flat_co) + Vector((delta_x, delta_y, delta_n))


def _legacy_sphere_to_flat(sphere_co, face_index, radius):
    radial_distance = sphere_co.length
    if radial_distance <= 1.0e-6:
        raise ValueError("A sphere vertex is too close to the planet centre")
    name, fixed_axis, sign, u_axis, v_axis, origin, u_basis, v_basis = FACE_DEFS[face_index]
    direction = sphere_co / radial_distance
    denominator = direction[fixed_axis] * float(sign)
    if denominator <= 1.0e-5:
        raise ValueError(f"Cannot migrate the saved baseline for the {name} chart")
    u = direction[u_axis] / denominator
    v = direction[v_axis] / denominator
    net = Vector(origin) + Vector(u_basis) * u + Vector(v_basis) * v
    return Vector((net.x * radius, net.y * radius, radial_distance - radius))


# -----------------------------------------------------------------------------
# MESH ATTRIBUTE HELPERS AND LEGACY MASK MIGRATION
# -----------------------------------------------------------------------------

def _new_point_attribute(mesh, name, data_type):
    existing = mesh.attributes.get(name)
    if existing is not None:
        mesh.attributes.remove(existing)
    return mesh.attributes.new(name=name, type=data_type, domain="POINT")


def _new_color_attribute(mesh, name):
    existing = mesh.color_attributes.get(name)
    if existing is not None:
        mesh.color_attributes.remove(existing)
    return mesh.color_attributes.new(name=name, type="FLOAT_COLOR", domain="POINT")


def _set_active_color(mesh, attr):
    if attr is None:
        return
    try:
        mesh.color_attributes.active_color_index = list(mesh.color_attributes).index(attr)
    except Exception:
        try:
            mesh.color_attributes.active_color = attr
        except Exception:
            pass


def _color_distance(a, b):
    return max(abs(float(a[i]) - float(b[i])) for i in range(4))


def _average_vectors(values):
    if not values:
        return Vector((0.0, 0.0, 0.0))
    total = Vector((0.0, 0.0, 0.0))
    for value in values:
        total += value
    return total / float(len(values))


def _average_colors(values):
    if not values:
        return DEFAULT_MASK_COLOR
    totals = [0.0, 0.0, 0.0, 0.0]
    for color in values:
        for channel in range(4):
            totals[channel] += float(color[channel])
    count = float(len(values))
    return tuple(value / count for value in totals)


def _get_mask_attribute(mesh):
    return mesh.color_attributes.get(MASK_ATTRIBUTE)


def _get_base_mask_attribute(mesh):
    return mesh.color_attributes.get(BASE_MASK_ATTRIBUTE)


def _get_snow_legacy_attribute(mesh):
    return mesh.attributes.get(SNOW_LEGACY_ATTRIBUTE)


def _get_base_snow_legacy_attribute(mesh):
    return mesh.attributes.get(BASE_SNOW_LEGACY_ATTRIBUTE)


def _ensure_mask_attributes(mesh):
    """Ensure one packed RGBA color plus an optional legacy snow scalar.

    Old v0.2.2 files used five independent FLOAT_COLOR attributes and stored each
    painted mask in that attribute's red channel. Four masks are packed into
    RGBA. The old snow mask is preserved as a non-color scalar attribute because
    snow is now generated by the Godot shader and is not one of the four paint
    channels.
    """
    current = _get_mask_attribute(mesh)
    baseline = _get_base_mask_attribute(mesh)
    snow = _get_snow_legacy_attribute(mesh)
    base_snow = _get_base_snow_legacy_attribute(mesh)

    legacy_current = {name: mesh.color_attributes.get(f"sw_mask_{name}")
                      for name in LEGACY_MASK_NAMES}
    legacy_base = {name: mesh.color_attributes.get(f"sw_base_mask_{name}")
                   for name in LEGACY_MASK_NAMES}

    if current is None:
        current = _new_color_attribute(mesh, MASK_ATTRIBUTE)
        baseline = _new_color_attribute(mesh, BASE_MASK_ATTRIBUTE)
        has_legacy = any(legacy_current.values())
        for index in range(len(mesh.vertices)):
            packed = list((0.0, 0.0, 0.0, 0.0) if has_legacy else DEFAULT_MASK_COLOR)
            packed_base = list(packed)
            for name, channel in MASK_CHANNELS.items():
                old = legacy_current.get(name)
                old_base = legacy_base.get(name)
                if old is not None and index < len(old.data):
                    packed[channel] = float(old.data[index].color[0])
                if old_base is not None and index < len(old_base.data):
                    packed_base[channel] = float(old_base.data[index].color[0])
                else:
                    packed_base[channel] = packed[channel]
            current.data[index].color = tuple(packed)
            baseline.data[index].color = tuple(packed_base)

        old_snow = legacy_current.get("snow")
        old_snow_base = legacy_base.get("snow")
        if old_snow is not None:
            snow = mesh.attributes.get(SNOW_LEGACY_ATTRIBUTE)
            if snow is None:
                snow = mesh.attributes.new(name=SNOW_LEGACY_ATTRIBUTE, type="FLOAT", domain="POINT")
            if base_snow is None:
                base_snow = mesh.attributes.new(name=BASE_SNOW_LEGACY_ATTRIBUTE, type="FLOAT", domain="POINT")
            for index in range(len(mesh.vertices)):
                value = float(old_snow.data[index].color[0]) if index < len(old_snow.data) else 0.0
                base_value = (float(old_snow_base.data[index].color[0])
                              if old_snow_base is not None and index < len(old_snow_base.data)
                              else value)
                snow.data[index].value = value
                base_snow.data[index].value = base_value

        # Remove the old five color layers after their data has been migrated.
        for attr in list(mesh.color_attributes):
            if attr.name.startswith("sw_mask_") or attr.name.startswith("sw_base_mask_"):
                if attr.name not in {MASK_ATTRIBUTE, BASE_MASK_ATTRIBUTE}:
                    mesh.color_attributes.remove(attr)

    elif baseline is None:
        baseline = _new_color_attribute(mesh, BASE_MASK_ATTRIBUTE)
        for index in range(len(mesh.vertices)):
            baseline.data[index].color = tuple(current.data[index].color)

    if snow is None:
        snow = mesh.attributes.new(name=SNOW_LEGACY_ATTRIBUTE, type="FLOAT", domain="POINT")
        for item in snow.data:
            item.value = 0.0
    if base_snow is None:
        base_snow = mesh.attributes.new(name=BASE_SNOW_LEGACY_ATTRIBUTE, type="FLOAT", domain="POINT")
        for index in range(len(mesh.vertices)):
            base_snow.data[index].value = snow.data[index].value

    if (len(current.data) != len(mesh.vertices) or len(baseline.data) != len(mesh.vertices)
            or len(snow.data) != len(mesh.vertices) or len(base_snow.data) != len(mesh.vertices)):
        raise RuntimeError(f"Packed material mask point count mismatch on {mesh.name}")
    _set_active_color(mesh, current)
    return current, baseline, snow, base_snow


def _write_mesh_attributes(mesh, vertex_ids, base_positions, mask_values=None,
                           chart_faces=None, snow_values=None):
    id_attr = _new_point_attribute(mesh, ID_ATTRIBUTE, "INT")
    base_attr = _new_point_attribute(mesh, BASE_POSITION_ATTRIBUTE, "FLOAT_VECTOR")
    for index, vertex_id in enumerate(vertex_ids):
        id_attr.data[index].value = int(vertex_id)
        base_attr.data[index].vector = base_positions[index]

    if chart_faces is not None:
        chart_attr = _new_point_attribute(mesh, FLAT_CHART_ATTRIBUTE, "INT")
        for index, chart_face in enumerate(chart_faces):
            chart_attr.data[index].value = int(chart_face)

    count = len(vertex_ids)
    if mask_values is None:
        mask_values = [DEFAULT_MASK_COLOR] * count
    if snow_values is None:
        snow_values = [0.0] * count

    mask_attr = _new_color_attribute(mesh, MASK_ATTRIBUTE)
    base_mask_attr = _new_color_attribute(mesh, BASE_MASK_ATTRIBUTE)
    snow_attr = _new_point_attribute(mesh, SNOW_LEGACY_ATTRIBUTE, "FLOAT")
    base_snow_attr = _new_point_attribute(mesh, BASE_SNOW_LEGACY_ATTRIBUTE, "FLOAT")
    for index in range(count):
        color = tuple(float(v) for v in mask_values[index])
        mask_attr.data[index].color = color
        base_mask_attr.data[index].color = color
        snow_value = float(snow_values[index])
        snow_attr.data[index].value = snow_value
        base_snow_attr.data[index].value = snow_value
    _set_active_color(mesh, mask_attr)


def _get_id_attribute(mesh):
    return mesh.attributes.get(ID_ATTRIBUTE)


def _get_base_position_attribute(mesh):
    return mesh.attributes.get(BASE_POSITION_ATTRIBUTE)


def _get_base_flat_position_attribute(mesh):
    return mesh.attributes.get(BASE_FLAT_POSITION_ATTRIBUTE)


def _ensure_vector_attribute(mesh, name):
    attr = mesh.attributes.get(name)
    if attr is None:
        attr = mesh.attributes.new(name=name, type="FLOAT_VECTOR", domain="POINT")
    if len(attr.data) != len(mesh.vertices):
        raise RuntimeError(f"Attribute {name} has an invalid point count on {mesh.name}")
    return attr


def _ensure_region_mapping_attributes(root, region):
    mesh = region.data
    radius = float(root.get("sw_radius", 1000.0))
    id_attr = _get_id_attribute(mesh)
    base_attr = _get_base_position_attribute(mesh)
    chart_attr = mesh.attributes.get(FLAT_CHART_ATTRIBUTE)
    if id_attr is None or base_attr is None or chart_attr is None:
        raise RuntimeError(f"Missing vertex identity/base/chart data on {region.name}")
    if (len(id_attr.data) != len(mesh.vertices) or len(base_attr.data) != len(mesh.vertices)
            or len(chart_attr.data) != len(mesh.vertices)):
        raise RuntimeError(f"Vertex data count mismatch on {region.name}")

    base_flat_attr = _ensure_vector_attribute(mesh, BASE_FLAT_POSITION_ATTRIBUTE)
    frame_x_attr = _ensure_vector_attribute(mesh, FRAME_X_ATTRIBUTE)
    frame_y_attr = _ensure_vector_attribute(mesh, FRAME_Y_ATTRIBUTE)
    frame_n_attr = _ensure_vector_attribute(mesh, FRAME_N_ATTRIBUTE)

    if not mesh.get("sw_mapping_frame_v1", False):
        for index in range(len(mesh.vertices)):
            face_index = int(chart_attr.data[index].value)
            baseline = Vector(base_attr.data[index].vector)
            base_flat = _legacy_sphere_to_flat(baseline, face_index, radius)
            frame_x, frame_y, frame_n = _make_chart_frame(baseline, face_index, radius)
            base_flat_attr.data[index].vector = base_flat
            frame_x_attr.data[index].vector = frame_x
            frame_y_attr.data[index].vector = frame_y
            frame_n_attr.data[index].vector = frame_n
        mesh["sw_mapping_frame_v1"] = True
        mesh.update()

    return base_flat_attr, frame_x_attr, frame_y_attr, frame_n_attr


# -----------------------------------------------------------------------------
# NORMALS, OBJECT DISCOVERY, AND SELECTION
# -----------------------------------------------------------------------------

def _orient_mesh(mesh, inward_normals, spherical):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if not bm.faces:
            return
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        if spherical:
            score = 0.0
            for face in bm.faces:
                center = face.calc_center_median()
                if center.length_squared > 1.0e-16:
                    score += face.normal.dot(center.normalized())
            reverse = (score > 0.0) if inward_normals else (score < 0.0)
        else:
            score = sum(face.normal.z for face in bm.faces)
            reverse = (score > 0.0) if inward_normals else (score < 0.0)
        if reverse:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    for polygon in mesh.polygons:
        polygon.use_smooth = True


def find_planet_root_from_object(obj):
    current = obj
    while current is not None:
        if current.get(ROOT_FLAG, False):
            return current
        current = current.parent
    return None


def find_planet_root(context):
    active = context.active_object
    root = find_planet_root_from_object(active) if active else None
    if root is not None:
        return root
    for selected in context.selected_objects:
        root = find_planet_root_from_object(selected)
        if root is not None:
            return root
    return None


def get_flat_regions(root):
    return [child for child in root.children
            if child.type == "MESH" and child.get(ROLE_KEY) == "flat_region"]


def get_sphere_preview(root):
    for child in root.children:
        if child.type == "MESH" and child.get(ROLE_KEY) == "sphere_preview":
            return child
    return None


def _select_object(context, obj):
    if obj is None:
        return
    for selected in list(context.selected_objects):
        selected.select_set(False)
    obj.hide_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def _set_hidden(obj, hidden):
    obj.hide_set(bool(hidden))
    obj.hide_render = bool(hidden)


def _ensure_object_mode(context):
    if context.object is not None and context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            return False
    return True


# -----------------------------------------------------------------------------
# AUTOMATIC SINGLE-CHANNEL VERTEX PAINT
# -----------------------------------------------------------------------------

def _start_mask_paint(context, obj, mask_name):
    global _paint_session
    if mask_name not in MASK_CHANNELS:
        raise ValueError(f"Unknown material mask: {mask_name}")
    if obj is None or obj.type != "MESH":
        raise RuntimeError("Select a SphereWorld mesh region or sphere preview first")

    if _paint_session is not None:
        old_obj = bpy.data.objects.get(_paint_session["object_name"])
        if old_obj is not None:
            _finish_mask_paint(old_obj)
            if not _ensure_object_mode(context):
                raise RuntimeError("Could not leave the previous Vertex Paint session")
            _auto_commit_object(old_obj)
        _paint_session = None

    if context.mode in SCULPT_MODES:
        _auto_commit_object(obj)
    if not _ensure_object_mode(context):
        raise RuntimeError("Could not leave the current mode")

    root = find_planet_root_from_object(obj)
    if root is None:
        raise RuntimeError("The selected mesh is not part of a SphereWorld planet")

    mask_attr, _base_attr, _snow, _base_snow = _ensure_mask_attributes(obj.data)
    proxy = obj.data.color_attributes.get(MASK_PROXY_ATTRIBUTE)
    if proxy is not None:
        obj.data.color_attributes.remove(proxy)
    proxy = _new_color_attribute(obj.data, MASK_PROXY_ATTRIBUTE)
    channel = MASK_CHANNELS[mask_name]
    for index in range(len(obj.data.vertices)):
        value = max(0.0, min(1.0, float(mask_attr.data[index].color[channel])))
        proxy.data[index].color = (value, value, value, 1.0)

    _set_active_color(obj.data, proxy)
    _select_object(context, obj)
    _paint_session = {
        "object_name": obj.name,
        "channel": channel,
        "mask_name": mask_name,
        "proxy_name": MASK_PROXY_ATTRIBUTE,
    }
    root["sw_active_mask"] = mask_name
    root["sw_status"] = (
        f"Painting {mask_name}. Paint white to increase the mask and black to reduce it. "
        "The channel is merged automatically when you leave Vertex Paint."
    )

    # Use neutral grayscale brush colors so the proxy remains a single-channel value.
    paint = getattr(context.tool_settings, "vertex_paint", None)
    brush = getattr(paint, "brush", None) if paint else None
    if brush is not None:
        try:
            brush.color = (1.0, 1.0, 1.0)
        except Exception:
            pass
        try:
            brush.secondary_color = (0.0, 0.0, 0.0)
        except Exception:
            pass

    bpy.ops.object.mode_set(mode="VERTEX_PAINT")


def _finish_mask_paint(obj):
    global _paint_session
    if _paint_session is None or obj is None:
        return False
    if obj.name != _paint_session.get("object_name"):
        return False

    mesh = obj.data
    channel = int(_paint_session["channel"])
    proxy_name = _paint_session["proxy_name"]
    mask_attr, _base_attr, _snow, _base_snow = _ensure_mask_attributes(mesh)
    proxy = mesh.color_attributes.get(proxy_name)
    if proxy is not None and len(proxy.data) == len(mesh.vertices):
        for index in range(len(mesh.vertices)):
            color = list(mask_attr.data[index].color)
            value = max(0.0, min(1.0, float(proxy.data[index].color[0])))
            color[channel] = value
            mask_attr.data[index].color = tuple(color)
        mesh.color_attributes.remove(proxy)
        mesh.update()
    _set_active_color(mesh, mask_attr)
    _paint_session = None
    return True


def _auto_commit_object(obj):
    if obj is None:
        return
    _finish_mask_paint(obj)
    root = find_planet_root_from_object(obj)
    if root is None:
        return
    role = obj.get(ROLE_KEY, "")
    try:
        if role == "sphere_preview":
            commit_sphere_sculpt_to_flat(root)
        elif role == "flat_region":
            sync_flat_regions(root)
    except Exception as exc:
        root["sw_status"] = f"Automatic sync failed: {exc}"
        print(f"[SphereWorld] {root['sw_status']}")


def auto_commit_timer():
    global _tracked_sculpt_object_name, _paint_session
    try:
        context = bpy.context
        mode = getattr(context, "mode", "")
        active = getattr(context, "active_object", None)

        if _paint_session is not None:
            session_obj = bpy.data.objects.get(_paint_session["object_name"])
            if session_obj is None:
                _paint_session = None
            elif mode in {"PAINT_VERTEX", "VERTEX_PAINT"} and active == session_obj:
                _tracked_sculpt_object_name = session_obj.name
                return 0.1
            else:
                _finish_mask_paint(session_obj)
                _auto_commit_object(session_obj)
                _tracked_sculpt_object_name = None

        if mode in SCULPT_MODES and active is not None:
            role = active.get(ROLE_KEY, "")
            if role in {"flat_region", "sphere_preview"}:
                if (_tracked_sculpt_object_name is not None
                        and _tracked_sculpt_object_name != active.name):
                    previous = bpy.data.objects.get(_tracked_sculpt_object_name)
                    _auto_commit_object(previous)
                _tracked_sculpt_object_name = active.name
        elif _tracked_sculpt_object_name is not None:
            previous = bpy.data.objects.get(_tracked_sculpt_object_name)
            _auto_commit_object(previous)
            _tracked_sculpt_object_name = None
    except Exception as exc:
        print(f"[SphereWorld] Auto-commit timer error: {exc}")
    return 0.1


# -----------------------------------------------------------------------------
# FLAT STATE COLLECTION AND SEAM SYNCHRONIZATION
# -----------------------------------------------------------------------------

def _collect_flat_state(root):
    radius = float(root.get("sw_radius", 1000.0))
    epsilon = _position_epsilon(radius)
    regions = get_flat_regions(root)
    records = {}

    for region in regions:
        mesh = region.data
        id_attr = _get_id_attribute(mesh)
        base_attr = _get_base_position_attribute(mesh)
        chart_attr = mesh.attributes.get(FLAT_CHART_ATTRIBUTE)
        base_flat, frame_x, frame_y, frame_n = _ensure_region_mapping_attributes(root, region)
        mask_attr, base_mask_attr, snow_attr, base_snow_attr = _ensure_mask_attributes(mesh)
        if id_attr is None or base_attr is None or chart_attr is None:
            raise RuntimeError(f"Missing vertex identity data on {region.name}")

        for index, vertex in enumerate(mesh.vertices):
            vertex_id = int(id_attr.data[index].value)
            baseline = Vector(base_attr.data[index].vector)
            candidate = flat_to_sphere(
                vertex.co, base_flat.data[index].vector, baseline,
                frame_x.data[index].vector, frame_y.data[index].vector, frame_n.data[index].vector,
            )
            current_color = tuple(mask_attr.data[index].color)
            baseline_color = tuple(base_mask_attr.data[index].color)
            current_snow = float(snow_attr.data[index].value)
            baseline_snow = float(base_snow_attr.data[index].value)

            record = records.setdefault(vertex_id, {
                "baseline_positions": [], "changed_positions": [],
                "baseline_masks": [], "changed_masks": [],
                "baseline_snow": [], "changed_snow": [],
            })
            record["baseline_positions"].append(baseline)
            if (candidate - baseline).length > epsilon:
                record["changed_positions"].append(candidate)
            record["baseline_masks"].append(baseline_color)
            if _color_distance(current_color, baseline_color) > 1.0e-5:
                record["changed_masks"].append(current_color)
            record["baseline_snow"].append(baseline_snow)
            if abs(current_snow - baseline_snow) > 1.0e-5:
                record["changed_snow"].append(current_snow)

    canonical = {}
    for vertex_id, record in records.items():
        if not record["baseline_positions"]:
            continue
        baseline_position = record["baseline_positions"][0]
        changed_positions = record["changed_positions"]
        chosen_position = (_average_vectors(changed_positions)
                           if changed_positions else baseline_position.copy())
        baseline_color = record["baseline_masks"][0] if record["baseline_masks"] else DEFAULT_MASK_COLOR
        changed_colors = record["changed_masks"]
        chosen_color = _average_colors(changed_colors) if changed_colors else tuple(baseline_color)
        baseline_snow = record["baseline_snow"][0] if record["baseline_snow"] else 0.0
        chosen_snow = (sum(record["changed_snow"]) / len(record["changed_snow"])
                       if record["changed_snow"] else baseline_snow)
        canonical[vertex_id] = {
            "position": chosen_position,
            "mask": chosen_color,
            "snow": chosen_snow,
            "position_changed": bool(changed_positions),
            "mask_changed": bool(changed_colors),
            "snow_changed": bool(record["changed_snow"]),
        }
    return canonical


def sync_flat_regions(root):
    if root is None:
        raise RuntimeError("No SphereWorld planet is selected")
    regions = get_flat_regions(root)
    if len(regions) != 6:
        raise RuntimeError("Expected six flat regions")
    canonical = _collect_flat_state(root)
    pending = {}

    for region in regions:
        mesh = region.data
        id_attr = _get_id_attribute(mesh)
        base_attr = _get_base_position_attribute(mesh)
        base_flat, frame_x, frame_y, frame_n = _ensure_region_mapping_attributes(root, region)
        mask_attr, base_mask_attr, snow_attr, base_snow_attr = _ensure_mask_attributes(mesh)
        coords, positions, colors, snows = [], [], [], []
        for index, item in enumerate(id_attr.data):
            vertex_id = int(item.value)
            data = canonical.get(vertex_id)
            if data is None:
                raise RuntimeError(f"Unknown shared vertex ID {vertex_id}")
            coords.append(sphere_to_flat(
                data["position"], base_flat.data[index].vector, base_attr.data[index].vector,
                frame_x.data[index].vector, frame_y.data[index].vector, frame_n.data[index].vector,
            ))
            positions.append(data["position"])
            colors.append(data["mask"])
            snows.append(data["snow"])
        pending[region.name] = (coords, positions, colors, snows,
                                base_attr, base_flat, mask_attr, base_mask_attr, snow_attr, base_snow_attr)

    changed_ids = sum(1 for data in canonical.values()
                      if data["position_changed"] or data["mask_changed"] or data["snow_changed"])
    for region in regions:
        mesh = region.data
        coords, positions, colors, snows, base_attr, base_flat, mask_attr, base_mask_attr, snow_attr, base_snow_attr = pending[region.name]
        for index, vertex in enumerate(mesh.vertices):
            vertex.co = coords[index]
            base_attr.data[index].vector = positions[index]
            base_flat.data[index].vector = coords[index]
            mask_attr.data[index].color = colors[index]
            base_mask_attr.data[index].color = colors[index]
            snow_attr.data[index].value = snows[index]
            base_snow_attr.data[index].value = snows[index]
        mesh.update()
    root["sw_status"] = f"Regions synchronized. Updated shared points: {changed_ids}."
    return changed_ids


# -----------------------------------------------------------------------------
# SPHERE MESH BUILD / COMMIT
# -----------------------------------------------------------------------------

def _validate_closed_manifold(mesh, resolution):
    expected_vertices = 6 * resolution * resolution + 2
    expected_faces = 6 * resolution * resolution
    expected_edges = 12 * resolution * resolution
    if len(mesh.vertices) != expected_vertices:
        raise RuntimeError(f"Sphere vertex count mismatch: {len(mesh.vertices)} instead of {expected_vertices}")
    if len(mesh.polygons) != expected_faces:
        raise RuntimeError(f"Sphere face count mismatch: {len(mesh.polygons)} instead of {expected_faces}")
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bad_edges = [edge for edge in bm.edges if len(edge.link_faces) != 2]
        if bad_edges:
            raise RuntimeError(f"Sphere is not closed: {len(bad_edges)} edge(s) are not manifold")
        if len(bm.edges) != expected_edges:
            raise RuntimeError(f"Sphere edge count mismatch: {len(bm.edges)} instead of {expected_edges}")
    finally:
        bm.free()


def build_sphere_mesh(root):
    sync_flat_regions(root)
    canonical = _collect_flat_state(root)
    if not canonical:
        raise RuntimeError("No region vertex data found")
    regions = get_flat_regions(root)
    if len(regions) != 6:
        raise RuntimeError("Expected six flat regions")

    vertex_ids = sorted(canonical.keys())
    id_to_index = {vertex_id: index for index, vertex_id in enumerate(vertex_ids)}
    vertices = [tuple(canonical[vertex_id]["position"]) for vertex_id in vertex_ids]
    mask_values = [canonical[vertex_id]["mask"] for vertex_id in vertex_ids]
    snow_values = [canonical[vertex_id]["snow"] for vertex_id in vertex_ids]
    faces = []
    for region in regions:
        id_attr = _get_id_attribute(region.data)
        for polygon in region.data.polygons:
            faces.append(tuple(id_to_index[int(id_attr.data[i].value)] for i in polygon.vertices))

    sphere_mesh = bpy.data.meshes.new("SphereWorld_SphereMesh")
    try:
        sphere_mesh.from_pydata(vertices, [], faces)
        sphere_mesh.update()
        _orient_mesh(sphere_mesh, bool(root.get("sw_inward_normals", True)), spherical=True)
        _validate_closed_manifold(sphere_mesh, int(root.get("sw_resolution", 128)))
        _write_mesh_attributes(
            sphere_mesh, vertex_ids, vertices, mask_values=mask_values, snow_values=snow_values,
        )
        return sphere_mesh
    except Exception:
        if sphere_mesh.users == 0:
            bpy.data.meshes.remove(sphere_mesh)
        raise


def commit_sphere_sculpt_to_flat(root):
    preview = get_sphere_preview(root)
    if preview is None:
        return 0

    radius = float(root.get("sw_radius", 1000.0))
    epsilon = _position_epsilon(radius)
    mesh = preview.data
    id_attr = _get_id_attribute(mesh)
    base_attr = _get_base_position_attribute(mesh)
    if id_attr is None or base_attr is None:
        raise RuntimeError("Sphere preview lost vertex IDs. Remesh/Dyntopo topology changes are not supported.")
    if len(id_attr.data) != len(mesh.vertices) or len(base_attr.data) != len(mesh.vertices):
        raise RuntimeError("Sphere preview vertex identity data is incomplete")

    mask_attr, base_mask_attr, snow_attr, base_snow_attr = _ensure_mask_attributes(mesh)
    expected = set()
    for region in get_flat_regions(root):
        ids = _get_id_attribute(region.data)
        if ids is None:
            raise RuntimeError(f"Missing vertex IDs on {region.name}")
        expected.update(int(item.value) for item in ids.data)

    ids = [int(item.value) for item in id_attr.data]
    if len(set(ids)) != len(ids) or set(ids) != expected:
        raise RuntimeError("Sphere preview topology or vertex IDs changed. Flat regions were left untouched.")

    positions_by_id, masks_by_id, snow_by_id = {}, {}, {}
    changed_count = 0
    for index, vertex_id in enumerate(ids):
        baseline_position = Vector(base_attr.data[index].vector)
        current_position = Vector(mesh.vertices[index].co)
        if (current_position - baseline_position).length > epsilon:
            positions_by_id[vertex_id] = current_position
            changed_count += 1
        else:
            positions_by_id[vertex_id] = baseline_position

        current_mask = tuple(mask_attr.data[index].color)
        baseline_mask = tuple(base_mask_attr.data[index].color)
        masks_by_id[vertex_id] = current_mask if _color_distance(current_mask, baseline_mask) > 1.0e-5 else baseline_mask
        current_snow = float(snow_attr.data[index].value)
        baseline_snow = float(base_snow_attr.data[index].value)
        snow_by_id[vertex_id] = current_snow if abs(current_snow - baseline_snow) > 1.0e-5 else baseline_snow

    pending = {}
    for region in get_flat_regions(root):
        region_mesh = region.data
        region_ids = _get_id_attribute(region_mesh)
        region_base = _get_base_position_attribute(region_mesh)
        base_flat, frame_x, frame_y, frame_n = _ensure_region_mapping_attributes(root, region)
        converted = []
        for index, item in enumerate(region_ids.data):
            vertex_id = int(item.value)
            converted.append(sphere_to_flat(
                positions_by_id[vertex_id], base_flat.data[index].vector, region_base.data[index].vector,
                frame_x.data[index].vector, frame_y.data[index].vector, frame_n.data[index].vector,
            ))
        pending[region.name] = converted

    for region in get_flat_regions(root):
        region_mesh = region.data
        region_ids = _get_id_attribute(region_mesh)
        region_base = _get_base_position_attribute(region_mesh)
        region_base_flat = _get_base_flat_position_attribute(region_mesh)
        region_mask, region_base_mask, region_snow, region_base_snow = _ensure_mask_attributes(region_mesh)
        converted = pending[region.name]
        for index, vertex in enumerate(region_mesh.vertices):
            vertex_id = int(region_ids.data[index].value)
            vertex.co = converted[index]
            region_base.data[index].vector = positions_by_id[vertex_id]
            region_base_flat.data[index].vector = converted[index]
            region_mask.data[index].color = masks_by_id[vertex_id]
            region_base_mask.data[index].color = masks_by_id[vertex_id]
            region_snow.data[index].value = snow_by_id[vertex_id]
            region_base_snow.data[index].value = snow_by_id[vertex_id]
        region_mesh.update()

    for index, vertex_id in enumerate(ids):
        base_attr.data[index].vector = positions_by_id[vertex_id]
        mask_attr.data[index].color = masks_by_id[vertex_id]
        base_mask_attr.data[index].color = masks_by_id[vertex_id]
        snow_attr.data[index].value = snow_by_id[vertex_id]
        base_snow_attr.data[index].value = snow_by_id[vertex_id]
    mesh.update()
    root["sw_status"] = f"Sphere sculpt committed automatically. Updated vertices: {changed_count}."
    return changed_count


# -----------------------------------------------------------------------------
# FLAT REGION CREATION AND DISPLAY MODE
# -----------------------------------------------------------------------------

def _create_region_object(collection, root, face_index, radius, resolution,
                           inward_normals, global_lookup, canonical_positions, chart_owner):
    face_name, fixed_axis, sign, u_axis, v_axis, *_ = FACE_DEFS[face_index]
    vertices, vertex_ids, base_positions, chart_faces, faces, grid = [], [], [], [], [], []

    for j in range(resolution + 1):
        row = []
        cube_v = -resolution + 2 * j
        v = cube_v / float(resolution)
        for i in range(resolution + 1):
            cube_u = -resolution + 2 * i
            u = cube_u / float(resolution)
            coords = [0, 0, 0]
            coords[fixed_axis] = sign * resolution
            coords[u_axis] = cube_u
            coords[v_axis] = cube_v
            key = tuple(coords)
            vertex_id = global_lookup.get(key)
            if vertex_id is None:
                vertex_id = len(global_lookup)
                global_lookup[key] = vertex_id
                cube = [0.0, 0.0, 0.0]
                cube[fixed_axis] = float(sign)
                cube[u_axis] = u
                cube[v_axis] = v
                canonical_positions[vertex_id] = Vector(cube).normalized() * radius

            _, _, _, _, _, origin, u_basis, v_basis = FACE_DEFS[face_index]
            net = Vector(origin) + Vector(u_basis) * u + Vector(v_basis) * v
            net_key = (vertex_id, int(round(net.x * resolution)), int(round(net.y * resolution)))
            chart_face = chart_owner.setdefault(net_key, face_index)
            vertices.append((net.x * radius, net.y * radius, 0.0))
            vertex_ids.append(vertex_id)
            base_positions.append(tuple(canonical_positions[vertex_id]))
            chart_faces.append(chart_face)
            row.append(len(vertices) - 1)
        grid.append(row)

    for j in range(resolution):
        for i in range(resolution):
            a, b = grid[j][i], grid[j][i + 1]
            c, d = grid[j + 1][i + 1], grid[j + 1][i]
            faces.append((a, b, c, d))

    mesh = bpy.data.meshes.new(f"SW_{face_name}_FlatMesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    _orient_mesh(mesh, inward_normals, spherical=False)
    _write_mesh_attributes(mesh, vertex_ids, base_positions, chart_faces=chart_faces)

    base_flat = _new_point_attribute(mesh, BASE_FLAT_POSITION_ATTRIBUTE, "FLOAT_VECTOR")
    frame_x = _new_point_attribute(mesh, FRAME_X_ATTRIBUTE, "FLOAT_VECTOR")
    frame_y = _new_point_attribute(mesh, FRAME_Y_ATTRIBUTE, "FLOAT_VECTOR")
    frame_n = _new_point_attribute(mesh, FRAME_N_ATTRIBUTE, "FLOAT_VECTOR")
    for index, flat_position in enumerate(vertices):
        base_flat.data[index].vector = flat_position
        fx, fy, fn = _make_chart_frame(canonical_positions[vertex_ids[index]], chart_faces[index], radius)
        frame_x.data[index].vector = fx
        frame_y.data[index].vector = fy
        frame_n.data[index].vector = fn
    mesh["sw_mapping_frame_v1"] = True

    obj = bpy.data.objects.new(f"SW_Region_{face_name}", mesh)
    collection.objects.link(obj)
    obj.parent = root
    obj[ROLE_KEY] = "flat_region"
    obj[FACE_KEY] = face_index
    obj["sw_region_name"] = face_name
    obj.lock_location = (True, True, True)
    obj.lock_rotation = (True, True, True)
    obj.lock_scale = (True, True, True)
    return obj


def _set_planet_visibility(root, mode):
    flat_visible = mode == "FLAT"
    for region in get_flat_regions(root):
        _set_hidden(region, not flat_visible)
    preview = get_sphere_preview(root)
    if preview is not None:
        _set_hidden(preview, flat_visible)
    root["sw_mode"] = mode


# -----------------------------------------------------------------------------
# SETTINGS AND OPERATORS
# -----------------------------------------------------------------------------

class SWPB_Settings(bpy.types.PropertyGroup):
    radius: FloatProperty(name="Planet Radius", default=1000.0, min=0.1, max=1000000.0, precision=2)
    resolution: IntProperty(name="Segments Per Side", default=128, min=2, max=256)
    inward_normals: BoolProperty(name="Inward Normals", default=True)


class SWPB_OT_CreatePlanet(bpy.types.Operator):
    bl_idname = "swpb.create_planet"
    bl_label = "Create SphereWorld"
    bl_description = "Create one editable planet with six synchronized flat regions"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        settings = get_settings(context)
        radius = float(settings.radius)
        resolution = int(settings.resolution)
        inward_normals = bool(settings.inward_normals)
        if radius <= 0.0:
            self.report({"ERROR"}, "Planet radius must be greater than zero")
            return {"CANCELLED"}

        collection = bpy.data.collections.new("SphereWorld_Planet")
        context.scene.collection.children.link(collection)
        root = bpy.data.objects.new("SphereWorld", None)
        collection.objects.link(root)
        root.empty_display_type = "SPHERE"
        root.empty_display_size = max(radius * 0.025, 1.0)
        root.show_name = True
        root[ROOT_FLAG] = True
        root["sw_radius"] = radius
        root["sw_resolution"] = resolution
        root["sw_inward_normals"] = inward_normals
        root["sw_mode"] = "FLAT"
        root["sw_status"] = "Flat Net created. Full 3D sculpt offsets and RGBA material masks are synchronized automatically."

        global_lookup, canonical_positions, chart_owner = {}, {}, {}
        created_objects = [root]
        try:
            for face_index in range(6):
                region = _create_region_object(
                    collection, root, face_index, radius, resolution,
                    inward_normals, global_lookup, canonical_positions, chart_owner,
                )
                created_objects.append(region)
            expected_vertices = 6 * resolution * resolution + 2
            if len(global_lookup) != expected_vertices:
                raise RuntimeError(f"Topology check failed: expected {expected_vertices} unique vertices, got {len(global_lookup)}")
        except Exception as exc:
            for obj in reversed(created_objects):
                if obj.name in bpy.data.objects:
                    bpy.data.objects.remove(obj, do_unlink=True)
            if collection.name in bpy.data.collections:
                bpy.data.collections.remove(collection)
            self.report({"ERROR"}, f"Planet creation failed: {exc}")
            return {"CANCELLED"}

        _set_planet_visibility(root, "FLAT")
        _select_object(context, get_flat_regions(root)[0])
        self.report({"INFO"}, f"Created six regions: {len(global_lookup):,} unique vertices, {6 * resolution * resolution:,} quads")
        return {"FINISHED"}


class SWPB_OT_ShowSphere(bpy.types.Operator):
    bl_idname = "swpb.show_sphere"
    bl_label = "Show Sphere"
    bl_description = "Fold the flat cube net into one welded spherical mesh"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return find_planet_root(context) is not None

    def execute(self, context):
        root = find_planet_root(context)
        active = context.active_object
        if context.mode in SCULPT_MODES and active is not None:
            _auto_commit_object(active)
        if not _ensure_object_mode(context):
            self.report({"ERROR"}, "Could not leave the current mode")
            return {"CANCELLED"}
        try:
            preview = get_sphere_preview(root)
            if preview is not None and active == preview:
                commit_sphere_sculpt_to_flat(root)
            sync_flat_regions(root)
            new_mesh = build_sphere_mesh(root)
            if preview is None:
                preview = bpy.data.objects.new("SphereWorld_Sphere", new_mesh)
                root.users_collection[0].objects.link(preview)
                preview.parent = root
                preview[ROLE_KEY] = "sphere_preview"
                preview.lock_location = (True, True, True)
                preview.lock_rotation = (True, True, True)
                preview.lock_scale = (True, True, True)
            else:
                old_mesh = preview.data
                preview.data = new_mesh
                if old_mesh.users == 0:
                    bpy.data.meshes.remove(old_mesh)
            _set_planet_visibility(root, "SPHERE")
            _select_object(context, preview)
            root["sw_status"] = "Sphere preview rebuilt from shared vertex data."
        except Exception as exc:
            self.report({"ERROR"}, f"Could not fold planet: {exc}")
            root["sw_status"] = f"Fold failed: {exc}"
            return {"CANCELLED"}
        self.report({"INFO"}, "Sphere view ready. Sculpt and mask changes commit automatically on exit.")
        return {"FINISHED"}


class SWPB_OT_ShowFlat(bpy.types.Operator):
    bl_idname = "swpb.show_flat"
    bl_label = "Show Flat Net"
    bl_description = "Unfold the sphere back into six editable regions"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return find_planet_root(context) is not None

    def execute(self, context):
        root = find_planet_root(context)
        active = context.active_object
        if context.mode in SCULPT_MODES and active is not None:
            _auto_commit_object(active)
        if not _ensure_object_mode(context):
            self.report({"ERROR"}, "Could not leave the current mode")
            return {"CANCELLED"}
        try:
            if get_sphere_preview(root) is not None:
                commit_sphere_sculpt_to_flat(root)
            _set_planet_visibility(root, "FLAT")
            regions = get_flat_regions(root)
            if not regions:
                raise RuntimeError("No flat regions found")
            _select_object(context, regions[0])
            root["sw_status"] = "Flat Net restored from canonical 3D positions and packed RGBA masks."
        except Exception as exc:
            self.report({"ERROR"}, f"Could not unfold planet: {exc}")
            root["sw_status"] = f"Unfold failed: {exc}"
            return {"CANCELLED"}
        self.report({"INFO"}, "Flat Net ready. Full 3D offsets and mask channels were preserved.")
        return {"FINISHED"}


class SWPB_OT_SyncSeams(bpy.types.Operator):
    bl_idname = "swpb.sync_seams"
    bl_label = "Sync Regions"
    bl_description = "Synchronize shared vertex positions and material masks between regions"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return find_planet_root(context) is not None

    def execute(self, context):
        root = find_planet_root(context)
        active = context.active_object
        if context.mode in SCULPT_MODES and active is not None:
            _auto_commit_object(active)
        if not _ensure_object_mode(context):
            self.report({"ERROR"}, "Could not leave the current mode")
            return {"CANCELLED"}
        try:
            changed = (commit_sphere_sculpt_to_flat(root)
                       if active is not None and active.get(ROLE_KEY) == "sphere_preview"
                       else sync_flat_regions(root))
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            root["sw_status"] = f"Sync failed: {exc}"
            return {"CANCELLED"}
        self.report({"INFO"}, f"Regions synchronized. Updated points: {changed}.")
        return {"FINISHED"}


class SWPB_OT_ActivateMask(bpy.types.Operator):
    bl_idname = "swpb.activate_mask"
    bl_label = "Paint Mask Channel"
    bl_description = "Start single-channel Vertex Paint; merge back into the shared RGBA color on exit"
    bl_options = {"REGISTER", "UNDO"}

    mask_name: StringProperty(default="grass")

    @classmethod
    def poll(cls, context):
        return find_planet_root(context) is not None and context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        try:
            _start_mask_paint(context, context.active_object, self.mask_name)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Painting {self.mask_name}. Channel merges automatically when you leave Vertex Paint.")
        return {"FINISHED"}


class SWPB_OT_PrepareExport(bpy.types.Operator):
    bl_idname = "swpb.prepare_export"
    bl_label = "Prepare Sphere for Godot"
    bl_description = "Commit edits, build the welded sphere, and activate the single RGBA terrain color for glTF export"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return find_planet_root(context) is not None

    def execute(self, context):
        root = find_planet_root(context)
        result = bpy.ops.swpb.show_sphere()
        if "CANCELLED" in result:
            self.report({"ERROR"}, "Could not build the sphere preview")
            return {"CANCELLED"}
        preview = get_sphere_preview(root)
        if preview is None:
            self.report({"ERROR"}, "Sphere preview was not created")
            return {"CANCELLED"}
        mask_attr, _base_attr, _snow, _base_snow = _ensure_mask_attributes(preview.data)
        proxy = preview.data.color_attributes.get(MASK_PROXY_ATTRIBUTE)
        if proxy is not None:
            preview.data.color_attributes.remove(proxy)
        _set_active_color(preview.data, mask_attr)
        _select_object(context, preview)
        root["sw_status"] = (
            "Ready for glTF export: the welded Sphere preview is selected and "
            "sw_terrain_color is the active COLOR_0 source."
        )
        self.report({"INFO"}, "Sphere prepared. Export the selected mesh as glTF/GLB with Vertex Colors enabled.")
        return {"FINISHED"}


class SWPB_OT_AddCollisionSuffix(bpy.types.Operator):
    bl_idname = "swpb.add_collision_suffix"
    bl_label = "Add -col"
    bl_description = "Append -col to selected object names for collision export tagging"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        changed = 0
        for obj in list(context.selected_objects):
            if obj.type == "MESH" and not obj.name.lower().endswith("-col"):
                obj.name = f"{obj.name}-col"
                changed += 1
        self.report({"INFO"}, f"Added -col to {changed} object(s)")
        return {"FINISHED"}


class SWPB_OT_RemoveCollisionSuffix(bpy.types.Operator):
    bl_idname = "swpb.remove_collision_suffix"
    bl_label = "Remove -col"
    bl_description = "Remove a trailing -col collision export tag from selected object names"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        changed = 0
        for obj in list(context.selected_objects):
            if obj.type == "MESH" and obj.name.lower().endswith("-col"):
                obj.name = obj.name[:-4]
                changed += 1
        self.report({"INFO"}, f"Removed -col from {changed} object(s)")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# UI
# -----------------------------------------------------------------------------

class SWPB_PT_MainPanel(bpy.types.Panel):
    bl_label = "SphereWorld"
    bl_idname = "SWPB_PT_main_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):
        layout = self.layout
        settings = get_settings(context)
        root = find_planet_root(context)
        if root is None:
            box = layout.box()
            box.label(text="Planet Settings", icon="SPHERE")
            box.prop(settings, "radius")
            box.prop(settings, "resolution")
            box.prop(settings, "inward_normals")
            box.label(text=f"Sphere quads: {6 * settings.resolution ** 2:,}")
            box.operator("swpb.create_planet", text="Create SphereWorld", icon="ADD")
            return

        info = layout.box()
        info.label(text="Active Planet", icon="WORLD")
        info.label(text=f"Radius: {root.get('sw_radius', 0.0):g}")
        info.label(text=f"Resolution: {root.get('sw_resolution', 0)}")
        info.label(text=f"Mode: {root.get('sw_mode', 'FLAT')}")
        row = layout.row(align=True)
        row.operator("swpb.show_flat", text="Flat Net")
        row.operator("swpb.show_sphere", text="Sphere")
        layout.operator("swpb.sync_seams", text="Sync Regions", icon="FILE_REFRESH")
        layout.operator("swpb.prepare_export", text="Prepare Sphere for Godot", icon="EXPORT")

        masks = layout.box()
        masks.label(text="One RGBA Material Color")
        masks.label(text="Choose a channel, then paint grayscale values.")
        masks.label(text="White increases the mask; black reduces it.")
        for mask_name in MASK_NAMES:
            op = masks.operator(
                "swpb.activate_mask", text=f"Paint {mask_name.capitalize()}",
                depress=(root.get("sw_active_mask", "") == mask_name),
            )
            op.mask_name = mask_name

        status = root.get("sw_status", "")
        if status:
            status_box = layout.box()
            status_box.label(text="Status", icon="INFO")
            for start in range(0, len(status), 48):
                status_box.label(text=status[start:start + 48])

        collision = layout.box()
        collision.label(text="Godot Collision Tag")
        row = collision.row(align=True)
        row.operator("swpb.add_collision_suffix", text="Add -col")
        row.operator("swpb.remove_collision_suffix", text="Remove -col")
        collision.label(text="Naming tag only; collision mesh generation is not included.")


# -----------------------------------------------------------------------------
# REGISTRATION
# -----------------------------------------------------------------------------

CLASSES = (
    SWPB_Settings,
    SWPB_OT_CreatePlanet,
    SWPB_OT_ShowSphere,
    SWPB_OT_ShowFlat,
    SWPB_OT_SyncSeams,
    SWPB_OT_ActivateMask,
    SWPB_OT_PrepareExport,
    SWPB_OT_AddCollisionSuffix,
    SWPB_OT_RemoveCollisionSuffix,
    SWPB_PT_MainPanel,
)


def register():
    # Keep registration safe in Blender's restricted registration context.
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.swpb_settings = PointerProperty(type=SWPB_Settings)
    if not bpy.app.timers.is_registered(auto_commit_timer):
        bpy.app.timers.register(auto_commit_timer, first_interval=0.1, persistent=True)


def unregister():
    global _tracked_sculpt_object_name, _paint_session
    if bpy.app.timers.is_registered(auto_commit_timer):
        bpy.app.timers.unregister(auto_commit_timer)
    _tracked_sculpt_object_name = None
    _paint_session = None
    if hasattr(bpy.types.Scene, "swpb_settings"):
        del bpy.types.Scene.swpb_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
