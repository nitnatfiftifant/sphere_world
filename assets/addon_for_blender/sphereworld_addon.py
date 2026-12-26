bl_info = {
    "name": "SphereWorld",
    "author": "SphereWorld",
    "version": (0, 2, 2),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Editable cube-net planet with reversible full-3D sculpt transfer",
    "category": "Add Mesh",
}

import bpy
import bmesh
import math
from mathutils import Vector
from bpy.props import (
    FloatProperty,
    IntProperty,
    BoolProperty,
    PointerProperty,
    StringProperty,
)


# ============================================================================
# CONSTANTS AND CUBE-NET LAYOUT
# ============================================================================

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
MASK_NAMES = ("grass", "rock", "dirt", "sand", "snow")
SCULPT_MODES = {"SCULPT", "PAINT_VERTEX", "VERTEX_PAINT"}

# Each face tuple contains:
# name, fixed axis, fixed sign, U axis, V axis,
# 2D net origin, 2D U basis, 2D V basis.
# The six squares form a connected cube net:
#                 +Y
#          -X     +Z     +X     -Z
#                 -Y
FACE_DEFS = (
    ("+Z", 2,  1, 0, 1, ( 0.0,  0.0), ( 1.0, 0.0), (0.0,  1.0)),
    ("+X", 0,  1, 1, 2, ( 2.0,  0.0), ( 0.0, 1.0), ( -1.0, 0.0)),
    ("-X", 0, -1, 1, 2, (-2.0,  0.0), ( 0.0, 1.0), (  1.0, 0.0)),
    ("+Y", 1,  1, 0, 2, ( 0.0,  2.0), ( 1.0, 0.0), (  0.0,-1.0)),
    ("-Y", 1, -1, 0, 2, ( 0.0, -2.0), ( 1.0, 0.0), (  0.0, 1.0)),
    ("-Z", 2, -1, 0, 1, ( 4.0,  0.0), (-1.0, 0.0), (  0.0, 1.0)),
)


def _mask_attribute_name(mask_name):
    return f"sw_mask_{mask_name}"


def _mask_baseline_name(mask_name):
    return f"sw_base_mask_{mask_name}"


def _position_epsilon(radius):
    # Blender mesh coordinates are stored as floats. The tolerance prevents
    # round-trip floating-point noise from being mistaken for a sculpt stroke.
    return max(1.0e-5, abs(radius) * 1.0e-7)


def get_settings(context):
    return context.scene.swpb_settings


# ============================================================================
# EXACT REVERSIBLE PROJECTION
# ============================================================================


def _face_to_cube_vector(face_index, u, v):
    name, fixed_axis, sign, u_axis, v_axis, *_ = FACE_DEFS[face_index]
    coords = [0.0, 0.0, 0.0]
    coords[fixed_axis] = float(sign)
    coords[u_axis] = float(u)
    coords[v_axis] = float(v)
    return Vector(coords)


def _make_chart_frame(base_position, face_index, radius):
    """Build a fixed, invertible local frame for one flat chart vertex.

    The two in-plane axes are the derivatives of the original cube-face
    projection at the vertex. The third axis is the radial direction. Keeping
    this frame fixed means large tangential sculpt offsets remain representable
    even when the moved point crosses the original cube-face hemisphere.
    """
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
        raise ValueError(
            f"Reference vertex does not belong to the {name} chart. "
            "The saved base data may be corrupted."
        )

    u = normal[u_axis] / denominator
    v = normal[v_axis] / denominator
    cube_length = math.sqrt(1.0 + u * u + v * v)

    axis_u = Vector((0.0, 0.0, 0.0))
    axis_v = Vector((0.0, 0.0, 0.0))
    axis_u[u_axis] = 1.0
    axis_v[v_axis] = 1.0

    # Derivative of normalize((sign, u, v)) with respect to u and v.
    derivative_u = (axis_u - normal * normal[u_axis]) / cube_length
    derivative_v = (axis_v - normal * normal[v_axis]) / cube_length

    # Convert the cube-face u/v axes to the unfolded net's X/Y axes.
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


def flat_to_sphere(flat_co, base_flat_co, base_position,
                   frame_x, frame_y, frame_n):
    """Map a flat-chart displacement to its exact 3D affine counterpart.

    This is deliberately displacement-based, not a repeated projection of the
    already deformed point. Every one of the three displacement components is
    retained, including tangential motion beyond a cube-face hemisphere.
    """
    flat_co = Vector(flat_co)
    base_flat_co = Vector(base_flat_co)
    base_position = Vector(base_position)
    delta = flat_co - base_flat_co
    return (
        base_position
        + Vector(frame_x) * delta.x
        + Vector(frame_y) * delta.y
        + Vector(frame_n) * delta.z
    )


def sphere_to_flat(sphere_co, base_flat_co, base_position,
                   frame_x, frame_y, frame_n):
    """Inverse of flat_to_sphere, without a face-hemisphere restriction."""
    sphere_co = Vector(sphere_co)
    base_flat_co = Vector(base_flat_co)
    base_position = Vector(base_position)
    frame_x = Vector(frame_x)
    frame_y = Vector(frame_y)
    frame_n = Vector(frame_n).normalized()

    delta = sphere_co - base_position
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

    return base_flat_co + Vector((delta_x, delta_y, delta_n))


def _legacy_sphere_to_flat(sphere_co, face_index, radius):
    """Read/migrate baseline positions written by SphereWorld v0.2.0."""
    radial_distance = sphere_co.length
    if radial_distance <= 1.0e-6:
        raise ValueError("A sphere vertex is too close to the planet centre")

    name, fixed_axis, sign, u_axis, v_axis, origin, u_basis, v_basis = FACE_DEFS[face_index]
    direction = sphere_co / radial_distance
    denominator = direction[fixed_axis] * float(sign)
    if denominator <= 1.0e-5:
        raise ValueError(
            f"Cannot migrate the saved baseline for the {name} chart: "
            "its reference position is outside that chart."
        )
    u = direction[u_axis] / denominator
    v = direction[v_axis] / denominator
    net = Vector(origin) + Vector(u_basis) * u + Vector(v_basis) * v
    return Vector((net.x * radius, net.y * radius, radial_distance - radius))


# ============================================================================
# MESH ATTRIBUTE HELPERS
# ============================================================================


def _new_point_attribute(mesh, name, data_type):
    existing = mesh.attributes.get(name)
    if existing is not None:
        mesh.attributes.remove(existing)
    return mesh.attributes.new(name=name, type=data_type, domain="POINT")


def _write_mesh_attributes(mesh, vertex_ids, base_positions, mask_values=None, chart_faces=None):
    id_attr = _new_point_attribute(mesh, ID_ATTRIBUTE, "INT")
    base_attr = _new_point_attribute(mesh, BASE_POSITION_ATTRIBUTE, "FLOAT_VECTOR")

    for index, vertex_id in enumerate(vertex_ids):
        id_attr.data[index].value = int(vertex_id)
        base_attr.data[index].vector = base_positions[index]

    if chart_faces is not None:
        chart_attr = _new_point_attribute(mesh, FLAT_CHART_ATTRIBUTE, "INT")
        for index, chart_face in enumerate(chart_faces):
            chart_attr.data[index].value = int(chart_face)

    if mask_values is None:
        mask_values = {name: [(0.0, 0.0, 0.0, 1.0)] * len(vertex_ids)
                       for name in MASK_NAMES}

    for mask_name in MASK_NAMES:
        current_name = _mask_attribute_name(mask_name)
        baseline_name = _mask_baseline_name(mask_name)

        for attr_name in (current_name, baseline_name):
            old = mesh.color_attributes.get(attr_name)
            if old is not None:
                mesh.color_attributes.remove(old)

        current_attr = mesh.color_attributes.new(
            name=current_name,
            type="FLOAT_COLOR",
            domain="POINT",
        )
        baseline_attr = mesh.color_attributes.new(
            name=baseline_name,
            type="FLOAT_COLOR",
            domain="POINT",
        )

        values = mask_values.get(mask_name)
        if values is None:
            values = [(0.0, 0.0, 0.0, 1.0)] * len(vertex_ids)

        for index, color in enumerate(values):
            rgba = (float(color[0]), float(color[1]), float(color[2]), float(color[3]))
            current_attr.data[index].color = rgba
            baseline_attr.data[index].color = rgba


def _get_id_attribute(mesh):
    return mesh.attributes.get(ID_ATTRIBUTE)


def _get_base_position_attribute(mesh):
    return mesh.attributes.get(BASE_POSITION_ATTRIBUTE)


def _get_base_flat_position_attribute(mesh):
    return mesh.attributes.get(BASE_FLAT_POSITION_ATTRIBUTE)


def _get_frame_attribute(mesh, name):
    return mesh.attributes.get(name)


def _ensure_vector_attribute(mesh, name):
    attr = mesh.attributes.get(name)
    if attr is None:
        attr = mesh.attributes.new(name=name, type="FLOAT_VECTOR", domain="POINT")
    if len(attr.data) != len(mesh.vertices):
        raise RuntimeError(f"Attribute {name} has an invalid point count on {mesh.name}")
    return attr


def _ensure_region_mapping_attributes(root, region):
    """Add the displacement mapping to v0.2.0 regions without altering their shape."""
    mesh = region.data
    radius = float(root.get("sw_radius", 1000.0))
    face_index = int(region.get(FACE_KEY, -1))
    id_attr = _get_id_attribute(mesh)
    base_attr = _get_base_position_attribute(mesh)
    chart_attr = mesh.attributes.get(FLAT_CHART_ATTRIBUTE)
    if id_attr is None or base_attr is None:
        raise RuntimeError(f"Missing vertex identity/base position data on {region.name}")
    if chart_attr is None:
        raise RuntimeError(f"Missing chart-face data on {region.name}")
    if (len(id_attr.data) != len(mesh.vertices)
            or len(base_attr.data) != len(mesh.vertices)
            or len(chart_attr.data) != len(mesh.vertices)):
        raise RuntimeError(f"Vertex data count mismatch on {region.name}")

    base_flat_attr = _ensure_vector_attribute(mesh, BASE_FLAT_POSITION_ATTRIBUTE)
    frame_x_attr = _ensure_vector_attribute(mesh, FRAME_X_ATTRIBUTE)
    frame_y_attr = _ensure_vector_attribute(mesh, FRAME_Y_ATTRIBUTE)
    frame_n_attr = _ensure_vector_attribute(mesh, FRAME_N_ATTRIBUTE)

    # New attributes are initialized to zero. A per-object custom property
    # records whether the fixed frame has already been initialized.
    if not mesh.get("sw_mapping_frame_v1", False):
        for index, vertex in enumerate(mesh.vertices):
            chart_face = int(chart_attr.data[index].value)
            baseline = Vector(base_attr.data[index].vector)
            base_flat = _legacy_sphere_to_flat(baseline, chart_face, radius)
            frame_x, frame_y, frame_n = _make_chart_frame(
                baseline, chart_face, radius
            )
            base_flat_attr.data[index].vector = base_flat
            frame_x_attr.data[index].vector = frame_x
            frame_y_attr.data[index].vector = frame_y
            frame_n_attr.data[index].vector = frame_n
        mesh["sw_mapping_frame_v1"] = True
        mesh.update()

    return base_flat_attr, frame_x_attr, frame_y_attr, frame_n_attr


def _get_mask_attribute(mesh, mask_name):
    return mesh.color_attributes.get(_mask_attribute_name(mask_name))


def _get_mask_baseline_attribute(mesh, mask_name):
    return mesh.color_attributes.get(_mask_baseline_name(mask_name))


def _color_distance(a, b):
    return max(abs(float(a[i]) - float(b[i])) for i in range(4))


def _average_vectors(values):
    if not values:
        return Vector((0.0, 0.0, 0.0))
    result = Vector((0.0, 0.0, 0.0))
    for value in values:
        result += value
    return result / float(len(values))


def _average_colors(values):
    if not values:
        return (0.0, 0.0, 0.0, 1.0)
    totals = [0.0, 0.0, 0.0, 0.0]
    for color in values:
        for channel in range(4):
            totals[channel] += float(color[channel])
    count = float(len(values))
    return tuple(value / count for value in totals)


# ============================================================================
# NORMALS AND MESH FINALIZATION
# ============================================================================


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
            should_reverse = (score > 0.0) if inward_normals else (score < 0.0)
        else:
            score = sum(face.normal.z for face in bm.faces)
            should_reverse = (score > 0.0) if inward_normals else (score < 0.0)

        if should_reverse:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))

        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.update()
    for polygon in mesh.polygons:
        polygon.use_smooth = True


# ============================================================================
# PLANET OBJECT / REGION DISCOVERY
# ============================================================================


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


# ============================================================================
# FLAT REGION DATA COLLECTION AND SEAM SYNCHRONIZATION
# ============================================================================


def _collect_flat_state(root):
    """Read all six regions and produce one canonical record per shared ID.

    A region's flat coordinates are converted to full sphere-space positions.
    Comparing each candidate with its last committed baseline tells us which
    copy was actually edited. Changed copies win; simultaneous edits are
    averaged. Unchanged copies never overwrite a changed neighbour.
    """
    radius = float(root.get("sw_radius", 1000.0))
    epsilon = _position_epsilon(radius)
    regions = get_flat_regions(root)
    records = {}

    for region in regions:
        mesh = region.data
        face_index = int(region.get(FACE_KEY, -1))
        if face_index < 0 or face_index >= len(FACE_DEFS):
            raise RuntimeError(f"Invalid face index on {region.name}")

        id_attr = _get_id_attribute(mesh)
        base_attr = _get_base_position_attribute(mesh)
        chart_attr = mesh.attributes.get(FLAT_CHART_ATTRIBUTE)
        base_flat_attr, frame_x_attr, frame_y_attr, frame_n_attr = \
            _ensure_region_mapping_attributes(root, region)
        if id_attr is None or base_attr is None or chart_attr is None:
            raise RuntimeError(f"Missing vertex identity/chart data on {region.name}")
        if (len(id_attr.data) != len(mesh.vertices)
                or len(base_attr.data) != len(mesh.vertices)
                or len(chart_attr.data) != len(mesh.vertices)):
            raise RuntimeError(f"Vertex data count mismatch on {region.name}")

        mask_attrs = {}
        base_mask_attrs = {}
        for mask_name in MASK_NAMES:
            mask_attrs[mask_name] = _get_mask_attribute(mesh, mask_name)
            base_mask_attrs[mask_name] = _get_mask_baseline_attribute(mesh, mask_name)

        for index, vertex in enumerate(mesh.vertices):
            vertex_id = int(id_attr.data[index].value)
            chart_face = int(chart_attr.data[index].value)
            baseline = Vector(base_attr.data[index].vector)
            baseline_flat = Vector(base_flat_attr.data[index].vector)
            candidate = flat_to_sphere(
                vertex.co,
                baseline_flat,
                baseline,
                frame_x_attr.data[index].vector,
                frame_y_attr.data[index].vector,
                frame_n_attr.data[index].vector,
            )

            record = records.setdefault(vertex_id, {
                "baseline_positions": [],
                "changed_positions": [],
                "baseline_masks": {name: [] for name in MASK_NAMES},
                "changed_masks": {name: [] for name in MASK_NAMES},
            })
            record["baseline_positions"].append(baseline)
            if (candidate - baseline).length > epsilon:
                record["changed_positions"].append(candidate)

            for mask_name in MASK_NAMES:
                current_attr = mask_attrs[mask_name]
                baseline_attr = base_mask_attrs[mask_name]
                if current_attr is None or baseline_attr is None:
                    continue
                current_color = tuple(current_attr.data[index].color)
                baseline_color = tuple(baseline_attr.data[index].color)
                record["baseline_masks"][mask_name].append(baseline_color)
                if _color_distance(current_color, baseline_color) > 1.0e-5:
                    record["changed_masks"][mask_name].append(current_color)

    canonical = {}
    for vertex_id, record in records.items():
        base_positions = record["baseline_positions"]
        if not base_positions:
            continue
        # All copies should share the same baseline. Use the first one to avoid
        # accumulating float drift during no-op mode switches.
        baseline_position = base_positions[0]
        changed_positions = record["changed_positions"]
        chosen_position = (_average_vectors(changed_positions)
                           if changed_positions else baseline_position.copy())

        chosen_masks = {}
        for mask_name in MASK_NAMES:
            base_colors = record["baseline_masks"][mask_name]
            changed_colors = record["changed_masks"][mask_name]
            base_color = base_colors[0] if base_colors else (0.0, 0.0, 0.0, 1.0)
            chosen_masks[mask_name] = (_average_colors(changed_colors)
                                       if changed_colors else tuple(base_color))

        canonical[vertex_id] = {
            "position": chosen_position,
            "masks": chosen_masks,
            "position_changed": bool(changed_positions),
            "mask_changed": {name: bool(record["changed_masks"][name])
                             for name in MASK_NAMES},
        }

    return canonical


def sync_flat_regions(root):
    """Propagate sculpt and mask edits to every duplicate seam vertex."""
    if root is None:
        raise RuntimeError("No SphereWorld planet is selected")

    radius = float(root.get("sw_radius", 1000.0))
    regions = get_flat_regions(root)
    if len(regions) != 6:
        raise RuntimeError("Expected six flat regions")

    canonical = _collect_flat_state(root)

    # Calculate every target coordinate first. The stored per-vertex frame
    # represents unrestricted 3D displacement, so no hemisphere test is needed.
    pending = {}
    for region in regions:
        mesh = region.data
        id_attr = _get_id_attribute(mesh)
        base_attr = _get_base_position_attribute(mesh)
        base_flat_attr, frame_x_attr, frame_y_attr, frame_n_attr = \
            _ensure_region_mapping_attributes(root, region)
        mask_attrs = {name: _get_mask_attribute(mesh, name) for name in MASK_NAMES}
        base_mask_attrs = {name: _get_mask_baseline_attribute(mesh, name) for name in MASK_NAMES}

        coords = []
        positions = []
        colors = {name: [] for name in MASK_NAMES}
        for index in range(len(mesh.vertices)):
            vertex_id = int(id_attr.data[index].value)
            data = canonical.get(vertex_id)
            if data is None:
                raise RuntimeError(f"Unknown shared vertex ID {vertex_id}")
            coords.append(sphere_to_flat(
                data["position"],
                base_flat_attr.data[index].vector,
                base_attr.data[index].vector,
                frame_x_attr.data[index].vector,
                frame_y_attr.data[index].vector,
                frame_n_attr.data[index].vector,
            ))
            positions.append(data["position"])
            for mask_name in MASK_NAMES:
                colors[mask_name].append(data["masks"][mask_name])

        pending[region.name] = (coords, positions, colors,
                                id_attr, base_attr, base_flat_attr,
                                mask_attrs, base_mask_attrs)

    changed_ids = sum(1 for data in canonical.values()
                      if data["position_changed"] or any(data["mask_changed"].values()))

    for region in regions:
        mesh = region.data
        coords, positions, colors, id_attr, base_attr, base_flat_attr, mask_attrs, base_mask_attrs = pending[region.name]
        for index, vertex in enumerate(mesh.vertices):
            # Update all copies to the same canonical 3D position. Their flat
            # coordinates differ by face chart, which is expected at cut seams.
            vertex.co = coords[index]
            base_attr.data[index].vector = positions[index]
            base_flat_attr.data[index].vector = coords[index]
            for mask_name in MASK_NAMES:
                color = colors[mask_name][index]
                if mask_attrs[mask_name] is not None:
                    mask_attrs[mask_name].data[index].color = color
                if base_mask_attrs[mask_name] is not None:
                    base_mask_attrs[mask_name].data[index].color = color
        mesh.update()

    root["sw_status"] = f"Seams synchronized. Updated shared points: {changed_ids}."
    return changed_ids


# ============================================================================
# SPHERICAL PREVIEW BUILD AND COMMIT
# ============================================================================


def _validate_closed_manifold(mesh, resolution):
    """Reject a sphere preview unless it is one closed cube-sphere surface."""
    expected_vertices = 6 * resolution * resolution + 2
    expected_faces = 6 * resolution * resolution
    expected_edges = 12 * resolution * resolution

    if len(mesh.vertices) != expected_vertices:
        raise RuntimeError(
            f"Sphere vertex count mismatch: {len(mesh.vertices)} instead of {expected_vertices}."
        )
    if len(mesh.polygons) != expected_faces:
        raise RuntimeError(
            f"Sphere face count mismatch: {len(mesh.polygons)} instead of {expected_faces}."
        )

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bad_edges = [edge for edge in bm.edges if len(edge.link_faces) != 2]
        if bad_edges:
            raise RuntimeError(
                f"Sphere topology is not closed: {len(bad_edges)} edge(s) "
                "do not have exactly two adjacent faces."
            )
        if len(bm.edges) != expected_edges:
            raise RuntimeError(
                f"Sphere edge count mismatch: {len(bm.edges)} instead of {expected_edges}."
            )
    finally:
        bm.free()


def build_sphere_mesh(root):
    """Build one welded sphere mesh from the six flat regions."""
    canonical = _collect_flat_state(root)
    if not canonical:
        raise RuntimeError("No region vertex data found")

    regions = get_flat_regions(root)
    if len(regions) != 6:
        raise RuntimeError("Expected six flat regions")

    # Sync first so every region's duplicate IDs and masks have one value.
    sync_flat_regions(root)
    canonical = _collect_flat_state(root)

    vertex_ids = sorted(canonical.keys())
    id_to_index = {vertex_id: index for index, vertex_id in enumerate(vertex_ids)}
    vertices = [tuple(canonical[vertex_id]["position"]) for vertex_id in vertex_ids]
    masks_by_name = {
        mask_name: [canonical[vertex_id]["masks"][mask_name]
                    for vertex_id in vertex_ids]
        for mask_name in MASK_NAMES
    }

    faces = []
    for region in regions:
        mesh = region.data
        id_attr = _get_id_attribute(mesh)
        for polygon in mesh.polygons:
            face = []
            for local_index in polygon.vertices:
                vertex_id = int(id_attr.data[local_index].value)
                face.append(id_to_index[vertex_id])
            faces.append(tuple(face))

    sphere_mesh = bpy.data.meshes.new("SphereWorld_SphereMesh")
    try:
        sphere_mesh.from_pydata(vertices, [], faces)
        sphere_mesh.update()
        _orient_mesh(
            sphere_mesh,
            bool(root.get("sw_inward_normals", True)),
            spherical=True,
        )
        _validate_closed_manifold(sphere_mesh, int(root.get("sw_resolution", 128)))
        _write_mesh_attributes(
            sphere_mesh,
            vertex_ids,
            [canonical[vertex_id]["position"] for vertex_id in vertex_ids],
            masks_by_name,
        )
        return sphere_mesh
    except Exception:
        if sphere_mesh.users == 0:
            bpy.data.meshes.remove(sphere_mesh)
        raise


def commit_sphere_sculpt_to_flat(root):
    """Commit a sculpted welded sphere back to the six reversible flat charts."""
    preview = get_sphere_preview(root)
    if preview is None:
        return 0

    radius = float(root.get("sw_radius", 1000.0))
    epsilon = _position_epsilon(radius)
    mesh = preview.data
    id_attr = _get_id_attribute(mesh)
    base_attr = _get_base_position_attribute(mesh)
    if id_attr is None or base_attr is None:
        raise RuntimeError(
            "Sphere preview lost its vertex IDs. Topology-changing remesh/Dyntopo "
            "is not supported; use regular Sculpt Mode without changing topology."
        )
    if len(id_attr.data) != len(mesh.vertices) or len(base_attr.data) != len(mesh.vertices):
        raise RuntimeError("Sphere preview vertex identity data is incomplete")

    # Determine the expected ID set from the flat regions before touching them.
    expected = set()
    for region in get_flat_regions(root):
        attr = _get_id_attribute(region.data)
        if attr is None:
            raise RuntimeError(f"Missing vertex IDs on {region.name}")
        expected.update(int(item.value) for item in attr.data)

    ids = [int(item.value) for item in id_attr.data]
    if len(set(ids)) != len(ids) or set(ids) != expected:
        raise RuntimeError(
            "Sphere preview topology or vertex IDs changed. Flat regions were left untouched."
        )

    positions_by_id = {}
    masks_by_id = {name: {} for name in MASK_NAMES}
    changed_count = 0

    current_mask_attrs = {name: _get_mask_attribute(mesh, name) for name in MASK_NAMES}
    base_mask_attrs = {name: _get_mask_baseline_attribute(mesh, name) for name in MASK_NAMES}

    for index, vertex_id in enumerate(ids):
        baseline = Vector(base_attr.data[index].vector)
        current = Vector(mesh.vertices[index].co)
        if (current - baseline).length > epsilon:
            positions_by_id[vertex_id] = current
            changed_count += 1
        else:
            positions_by_id[vertex_id] = baseline

        for mask_name in MASK_NAMES:
            current_attr = current_mask_attrs[mask_name]
            baseline_attr = base_mask_attrs[mask_name]
            if current_attr is None or baseline_attr is None:
                masks_by_id[mask_name][vertex_id] = (0.0, 0.0, 0.0, 1.0)
                continue
            current_color = tuple(current_attr.data[index].color)
            baseline_color = tuple(baseline_attr.data[index].color)
            if _color_distance(current_color, baseline_color) > 1.0e-5:
                masks_by_id[mask_name][vertex_id] = current_color
            else:
                masks_by_id[mask_name][vertex_id] = baseline_color

    # Precompute all flat coordinates first. The fixed local frames preserve
    # arbitrary 3D displacement without clipping it to the original face chart.
    pending = {}
    for region in get_flat_regions(root):
        region_mesh = region.data
        region_ids = _get_id_attribute(region_mesh)
        region_base = _get_base_position_attribute(region_mesh)
        base_flat_attr, frame_x_attr, frame_y_attr, frame_n_attr = \
            _ensure_region_mapping_attributes(root, region)
        converted = []
        for index, item in enumerate(region_ids.data):
            vertex_id = int(item.value)
            converted.append(sphere_to_flat(
                positions_by_id[vertex_id],
                base_flat_attr.data[index].vector,
                region_base.data[index].vector,
                frame_x_attr.data[index].vector,
                frame_y_attr.data[index].vector,
                frame_n_attr.data[index].vector,
            ))
        pending[region.name] = converted

    for region in get_flat_regions(root):
        region_mesh = region.data
        region_ids = _get_id_attribute(region_mesh)
        region_base = _get_base_position_attribute(region_mesh)
        region_base_flat = _get_base_flat_position_attribute(region_mesh)
        converted = pending[region.name]
        region_mask_attrs = {name: _get_mask_attribute(region_mesh, name) for name in MASK_NAMES}
        region_base_mask_attrs = {name: _get_mask_baseline_attribute(region_mesh, name) for name in MASK_NAMES}

        for index, vertex in enumerate(region_mesh.vertices):
            vertex_id = int(region_ids.data[index].value)
            vertex.co = converted[index]
            region_base.data[index].vector = positions_by_id[vertex_id]
            region_base_flat.data[index].vector = converted[index]
            for mask_name in MASK_NAMES:
                color = masks_by_id[mask_name][vertex_id]
                if region_mask_attrs[mask_name] is not None:
                    region_mask_attrs[mask_name].data[index].color = color
                if region_base_mask_attrs[mask_name] is not None:
                    region_base_mask_attrs[mask_name].data[index].color = color
        region_mesh.update()

    # Advance the preview's baseline too, so another mode switch without a new
    # sculpt stroke does not re-commit tiny float-rounding differences.
    for index, vertex_id in enumerate(ids):
        base_attr.data[index].vector = positions_by_id[vertex_id]
        for mask_name in MASK_NAMES:
            if current_mask_attrs[mask_name] is not None and base_mask_attrs[mask_name] is not None:
                color = masks_by_id[mask_name][vertex_id]
                current_mask_attrs[mask_name].data[index].color = color
                base_mask_attrs[mask_name].data[index].color = color
    mesh.update()

    root["sw_status"] = f"Sphere sculpt committed automatically. Updated vertices: {changed_count}."
    return changed_count


# ============================================================================
# OBJECT CREATION AND DISPLAY MODE SWITCHING
# ============================================================================


def _create_region_object(collection, root, face_index, radius, resolution,
                           inward_normals, global_lookup, canonical_positions, chart_owner):
    face_name, fixed_axis, sign, u_axis, v_axis, *_ = FACE_DEFS[face_index]
    vertices = []
    vertex_ids = []
    base_positions = []
    chart_faces = []
    faces = []
    grid = []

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
                direction = Vector(cube).normalized()
                canonical_positions[vertex_id] = direction * radius

            # Flat net location: local face coordinates are unfolded into 2D.
            _, _, _, _, _, origin, u_basis, v_basis = FACE_DEFS[face_index]
            net = Vector(origin) + Vector(u_basis) * u + Vector(v_basis) * v
            net_key = (vertex_id, int(round(net.x * resolution)),
                       int(round(net.y * resolution)))
            # Copies that occupy the same point in the 2D net share one chart.
            # Cut edges use different net coordinates and retain separate charts.
            chart_face = chart_owner.setdefault(net_key, face_index)

            vertices.append((net.x * radius, net.y * radius, 0.0))
            vertex_ids.append(vertex_id)
            base_positions.append(tuple(canonical_positions[vertex_id]))
            chart_faces.append(chart_face)
            row.append(len(vertices) - 1)

        grid.append(row)

    for j in range(resolution):
        for i in range(resolution):
            a = grid[j][i]
            b = grid[j][i + 1]
            c = grid[j + 1][i + 1]
            d = grid[j + 1][i]
            faces.append((a, b, c, d))

    mesh = bpy.data.meshes.new(f"SW_{face_name}_FlatMesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    _orient_mesh(mesh, inward_normals, spherical=False)
    _write_mesh_attributes(mesh, vertex_ids, base_positions, chart_faces=chart_faces)

    base_flat_attr = _new_point_attribute(mesh, BASE_FLAT_POSITION_ATTRIBUTE, "FLOAT_VECTOR")
    frame_x_attr = _new_point_attribute(mesh, FRAME_X_ATTRIBUTE, "FLOAT_VECTOR")
    frame_y_attr = _new_point_attribute(mesh, FRAME_Y_ATTRIBUTE, "FLOAT_VECTOR")
    frame_n_attr = _new_point_attribute(mesh, FRAME_N_ATTRIBUTE, "FLOAT_VECTOR")
    for index, flat_position in enumerate(vertices):
        base_flat_attr.data[index].vector = flat_position
        frame_x, frame_y, frame_n = _make_chart_frame(
            canonical_positions[vertex_ids[index]], chart_faces[index], radius
        )
        frame_x_attr.data[index].vector = frame_x
        frame_y_attr.data[index].vector = frame_y
        frame_n_attr.data[index].vector = frame_n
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
    regions = get_flat_regions(root)
    preview = get_sphere_preview(root)
    flat_visible = (mode == "FLAT")

    for region in regions:
        _set_hidden(region, not flat_visible)
    if preview is not None:
        _set_hidden(preview, flat_visible)

    root["sw_mode"] = mode


def _auto_commit_object(obj):
    if obj is None:
        return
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


# ============================================================================
# AUTOMATIC SCULPT COMMIT TIMER
# ============================================================================


_tracked_sculpt_object_name = None


def auto_commit_timer():
    """Commit edited data when the user leaves Sculpt Mode / Vertex Paint."""
    global _tracked_sculpt_object_name

    try:
        context = bpy.context
        mode = getattr(context, "mode", "")
        active = getattr(context, "active_object", None)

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
        elif _tracked_sculpt_object_name is not None:
            previous = bpy.data.objects.get(_tracked_sculpt_object_name)
            _auto_commit_object(previous)
            _tracked_sculpt_object_name = None

    except Exception as exc:
        print(f"[SphereWorld] Auto-commit timer error: {exc}")

    return 0.1


# ============================================================================
# SETTINGS
# ============================================================================


class SWPB_Settings(bpy.types.PropertyGroup):
    radius: FloatProperty(
        name="Planet Radius",
        description="Reference radius in Blender units",
        default=1000.0,
        min=0.1,
        max=1000000.0,
        precision=2,
    )

    resolution: IntProperty(
        name="Segments Per Side",
        description="Subdivisions along each cube face edge",
        default=128,
        min=2,
        max=256,
    )

    inward_normals: BoolProperty(
        name="Inward Normals",
        description="Orient the surface normals toward the planet centre",
        default=True,
    )


# ============================================================================
# OPERATORS
# ============================================================================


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
        root["sw_status"] = "Flat Net created. Sculpt edits are transferred as full 3D offsets; seams sync on mode exit."

        global_lookup = {}
        canonical_positions = {}
        chart_owner = {}
        created_objects = [root]
        try:
            for face_index in range(6):
                region = _create_region_object(
                    collection,
                    root,
                    face_index,
                    radius,
                    resolution,
                    inward_normals,
                    global_lookup,
                    canonical_positions,
                    chart_owner,
                )
                created_objects.append(region)

            expected_vertices = 6 * resolution * resolution + 2
            if len(global_lookup) != expected_vertices:
                raise RuntimeError(
                    f"Topology check failed: expected {expected_vertices} unique vertices, "
                    f"got {len(global_lookup)}"
                )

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
        self.report(
            {"INFO"},
            f"Created six regions: {len(global_lookup):,} unique vertices, "
            f"{6 * resolution * resolution:,} quads",
        )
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
        if root is None:
            self.report({"ERROR"}, "Select a SphereWorld region or root")
            return {"CANCELLED"}

        active = context.active_object
        if context.mode in SCULPT_MODES and active is not None:
            _auto_commit_object(active)
        if not _ensure_object_mode(context):
            self.report({"ERROR"}, "Could not leave the current mode")
            return {"CANCELLED"}

        try:
            # If a sphere preview already exists, first preserve any sculpt made
            # since the last automatic commit, then rebuild from canonical data.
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

        self.report({"INFO"}, "Sphere view ready. Sculpt changes commit automatically on exit.")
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
        if root is None:
            self.report({"ERROR"}, "Select a SphereWorld region or root")
            return {"CANCELLED"}

        active = context.active_object
        if context.mode in SCULPT_MODES and active is not None:
            _auto_commit_object(active)
        if not _ensure_object_mode(context):
            self.report({"ERROR"}, "Could not leave the current mode")
            return {"CANCELLED"}

        try:
            preview = get_sphere_preview(root)
            if preview is not None:
                commit_sphere_sculpt_to_flat(root)
            _set_planet_visibility(root, "FLAT")
            regions = get_flat_regions(root)
            if not regions:
                raise RuntimeError("No flat regions found")
            _select_object(context, regions[0])
            root["sw_status"] = "Flat Net restored from canonical 3D positions using fixed reversible vertex frames."
        except Exception as exc:
            self.report({"ERROR"}, f"Could not unfold planet: {exc}")
            root["sw_status"] = f"Unfold failed: {exc}"
            return {"CANCELLED"}

        self.report({"INFO"}, "Flat Net ready. Full 3D sculpt offsets were preserved.")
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
            if active is not None and active.get(ROLE_KEY) == "sphere_preview":
                changed = commit_sphere_sculpt_to_flat(root)
            else:
                changed = sync_flat_regions(root)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            root["sw_status"] = f"Sync failed: {exc}"
            return {"CANCELLED"}
        self.report({"INFO"}, f"Regions synchronized. Updated points: {changed}.")
        return {"FINISHED"}


class SWPB_OT_ActivateMask(bpy.types.Operator):
    bl_idname = "swpb.activate_mask"
    bl_label = "Activate Material Mask"
    bl_description = "Select a material mask as the active vertex color attribute"
    bl_options = {"REGISTER", "UNDO"}

    mask_name: StringProperty(default="grass")

    @classmethod
    def poll(cls, context):
        return find_planet_root(context) is not None

    def execute(self, context):
        root = find_planet_root(context)
        if self.mask_name not in MASK_NAMES:
            self.report({"ERROR"}, "Unknown material mask")
            return {"CANCELLED"}

        objects = get_flat_regions(root)
        preview = get_sphere_preview(root)
        if preview is not None:
            objects.append(preview)

        target_name = _mask_attribute_name(self.mask_name)
        for obj in objects:
            attrs = obj.data.color_attributes
            attr = attrs.get(target_name)
            if attr is None:
                continue
            try:
                attrs.active_color_index = list(attrs).index(attr)
            except Exception:
                try:
                    attrs.active_color = attr
                except Exception:
                    pass

        root["sw_active_mask"] = self.mask_name
        root["sw_status"] = (
            f"Active mask: {self.mask_name}. Paint its red channel in Vertex Paint mode."
        )
        self.report({"INFO"}, f"Active mask: {self.mask_name}")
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


# ============================================================================
# USER INTERFACE
# ============================================================================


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

        status = root.get("sw_status", "")
        if status:
            status_box = layout.box()
            status_box.label(text="Status", icon="INFO")
            for start in range(0, len(status), 48):
                status_box.label(text=status[start:start + 48])

        masks = layout.box()
        masks.label(text="Material Masks")
        masks.label(text="Activate a mask, then paint it in Vertex Paint mode.")
        for mask_name in MASK_NAMES:
            row = masks.row(align=True)
            op = row.operator(
                "swpb.activate_mask",
                text=mask_name.capitalize(),
                depress=(root.get("sw_active_mask", "") == mask_name),
            )
            op.mask_name = mask_name

        collision = layout.box()
        collision.label(text="Godot Collision Tag")
        row = collision.row(align=True)
        row.operator("swpb.add_collision_suffix", text="Add -col")
        row.operator("swpb.remove_collision_suffix", text="Remove -col")
        collision.label(text="Naming tag only; collision mesh generation is not included yet.")


# ============================================================================
# REGISTRATION
# ============================================================================


CLASSES = (
    SWPB_Settings,
    SWPB_OT_CreatePlanet,
    SWPB_OT_ShowSphere,
    SWPB_OT_ShowFlat,
    SWPB_OT_SyncSeams,
    SWPB_OT_ActivateMask,
    SWPB_OT_AddCollisionSuffix,
    SWPB_OT_RemoveCollisionSuffix,
    SWPB_PT_MainPanel,
)


def register():
    # Do not inspect bpy.data or bpy.context during add-on registration.
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.Scene.swpb_settings = PointerProperty(type=SWPB_Settings)

    # The callback is registered but not executed here. It only accesses scene
    # data after Blender's restricted add-on registration context has ended.
    if not bpy.app.timers.is_registered(auto_commit_timer):
        bpy.app.timers.register(
            auto_commit_timer,
            first_interval=0.1,
            persistent=True,
        )


def unregister():
    global _tracked_sculpt_object_name
    if bpy.app.timers.is_registered(auto_commit_timer):
        bpy.app.timers.unregister(auto_commit_timer)
    _tracked_sculpt_object_name = None

    if hasattr(bpy.types.Scene, "swpb_settings"):
        del bpy.types.Scene.swpb_settings

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
