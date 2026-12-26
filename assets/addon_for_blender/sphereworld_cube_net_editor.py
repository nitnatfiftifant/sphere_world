bl_info = {
    "name": "SphereWorld Cube Net Editor",
    "author": "SphereWorld project",
    "version": (0, 5, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Edit a cube-net planet with a welded sphere preview and reversible radial sculpt transfer",
    "category": "Mesh",
}

"""SphereWorld Cube Net Editor

Prototype workflow:
- Generate six separate, flat quad grids arranged as a cube net.
- Sculpt the flat source grids in Sculpt Mode. Their face normals point toward -Z.
- Positive Sculpt Draw therefore moves source Z toward negative values.
- The spherical preview maps each grid to one face of a spherified cube.
- The radial distance is Planet Radius + source Z, so negative source Z moves
  the inner-world surface toward the planet centre.
- "Flat Net" and "Sphere" switch all six faces in the same generated collection.
- Objects whose names end in "-col" are reserved for later Godot collision export.

Seam workflow:
- Every source vertex stores its integer cube-surface coordinate in three mesh
  point attributes: swb_cube_x/y/z.
- The six face grids necessarily contain duplicated vertices at cube seams.
- "Sync Seams" uses a stored last-synced height per boundary vertex to detect
  which region changed and copies the agreed value to the neighboring regions.
  It never modifies the interior rows next to the seam.
- The welded sphere preview stores cube-lattice point identities. Radial sculpt
  changes made on the sphere can therefore be transferred back to the flat net.
  Tangential movement is not representable by the radial height-field.
- Switching between Flat Net and Sphere performs the corresponding transfer
  and seam reconciliation before rebuilding the view.
- Radial sculpt edits on the sphere are automatically committed to the six
  source regions when the user leaves Sculpt Mode.

The cube net has cut edges because a closed cube surface cannot be unfolded
into a plane without cuts. Those pairs are synchronized by the same operation.
"""

import bpy
from mathutils import Vector
from bpy.props import FloatProperty, IntProperty, BoolProperty


ADDON_VERSION = (0, 5, 0)
NODE_GROUP_PREFIX = "SWB_CubeNet_v2_"
MODIFIER_NAME = "SWB Cube-Sphere Projection"
COLLECTION_BASE_NAME = "SWB_Planet"
SEAM_BASELINE_ATTR = "swb_seam_baseline_z"

# Auto-commit runtime state. Blender's sculpt mesh is stable after leaving
# Sculpt Mode, so a lightweight timer detects that transition and runs the
# normal undoable commit operator outside Blender's depsgraph callbacks.
_AUTO_COMMIT_INTERVAL = 0.1
_AUTO_COMMIT_LAST_MODE = {}
_AUTO_COMMIT_PENDING = set()


def _auto_commit_sphere_preview(obj):
    """Run the undoable commit operator with the preview as active object."""
    context = bpy.context
    with context.temp_override(
        active_object=obj,
        object=obj,
        selected_objects=[obj],
        selected_editable_objects=[obj],
    ):
        # Check the overridden context, not whichever object happened to be
        # active in the user's current editor when the timer fired.
        if context.mode != "OBJECT":
            raise RuntimeError(
                f"Sphere sculpt commit requires Object Mode, got {context.mode}"
            )
        result = bpy.ops.swb.commit_sphere_sculpt("EXEC_DEFAULT")

    if "FINISHED" not in result:
        raise RuntimeError(f"Commit operator returned {result}")


def _sphere_sculpt_auto_commit_watchdog():
    """Detect leaving Sculpt Mode and automatically commit radial edits."""
    live_pointers = set()

    for obj in list(bpy.data.objects):
        try:
            if not obj.get("swb_is_sphere_preview", False):
                continue
            pointer = obj.as_pointer()
            live_pointers.add(pointer)
            current_mode = obj.mode
        except (ReferenceError, RuntimeError):
            continue

        previous_mode = _AUTO_COMMIT_LAST_MODE.get(pointer)
        if previous_mode is None:
            _AUTO_COMMIT_LAST_MODE[pointer] = current_mode
            continue

        if previous_mode == "SCULPT" and current_mode != "SCULPT":
            # Keep the commit pending if the user moved directly into Edit
            # Mode. The mesh datablock is safe to read once the object returns
            # to Object Mode.
            _AUTO_COMMIT_PENDING.add(pointer)

        _AUTO_COMMIT_LAST_MODE[pointer] = current_mode

        if pointer in _AUTO_COMMIT_PENDING and current_mode == "OBJECT":
            _AUTO_COMMIT_PENDING.discard(pointer)
            try:
                _auto_commit_sphere_preview(obj)
            except Exception as exc:
                collection = get_planet_collection(obj)
                message = f"Automatic Sphere Sculpt commit failed: {exc}"
                if collection is not None:
                    collection["swb_last_auto_commit_status"] = message
                print(f"[SphereWorld] {message}")

    # Drop runtime state for deleted or replaced preview objects.
    stale = set(_AUTO_COMMIT_LAST_MODE) - live_pointers
    for pointer in stale:
        _AUTO_COMMIT_LAST_MODE.pop(pointer, None)
        _AUTO_COMMIT_PENDING.discard(pointer)

    return _AUTO_COMMIT_INTERVAL


def _start_sphere_sculpt_auto_commit():
    _AUTO_COMMIT_LAST_MODE.clear()
    _AUTO_COMMIT_PENDING.clear()
    for obj in bpy.data.objects:
        if obj.get("swb_is_sphere_preview", False):
            try:
                _AUTO_COMMIT_LAST_MODE[obj.as_pointer()] = obj.mode
            except (ReferenceError, RuntimeError):
                pass

    if not bpy.app.timers.is_registered(_sphere_sculpt_auto_commit_watchdog):
        bpy.app.timers.register(
            _sphere_sculpt_auto_commit_watchdog,
            first_interval=_AUTO_COMMIT_INTERVAL,
            persistent=True,
        )


def _stop_sphere_sculpt_auto_commit():
    if bpy.app.timers.is_registered(_sphere_sculpt_auto_commit_watchdog):
        bpy.app.timers.unregister(_sphere_sculpt_auto_commit_watchdog)
    _AUTO_COMMIT_LAST_MODE.clear()
    _AUTO_COMMIT_PENDING.clear()

# Fixed cube axis and sign for each face. The sign points out from the cube.
FACE_NORMAL_AXIS = {
    "POS_X": (0, 1), "NEG_X": (0, -1),
    "POS_Y": (1, 1), "NEG_Y": (1, -1),
    "POS_Z": (2, 1), "NEG_Z": (2, -1),
}

# Tile centres in a conventional six-face cube net.
# The centre is +Z, left/right are -X/+X, top/bottom are +Y/-Y,
# and -Z is attached above +Y.
FACE_DEFINITIONS = (
    # id, suffix, tile_x, tile_y, cube-coordinate rules
    ("POS_Z", "+Z", 0, 0, ("U", "V", 1.0)),
    ("POS_X", "+X", 1, 0, (1.0, "V", "NEG_U")),
    ("NEG_X", "-X", -1, 0, (-1.0, "V", "U")),
    ("POS_Y", "+Y", 0, 1, ("U", 1.0, "NEG_V")),
    ("NEG_Y", "-Y", 0, -1, ("U", -1.0, "V")),
    ("NEG_Z", "-Z", 0, 2, ("U", "NEG_V", -1.0)),
)


# -----------------------------------------------------------------------------
# Geometry Nodes helpers
# -----------------------------------------------------------------------------


def add_interface_socket(tree, name, in_out, socket_type, default=None,
                          min_value=None, max_value=None, description=""):
    socket = tree.interface.new_socket(
        name=name,
        in_out=in_out,
        socket_type=socket_type,
    )
    if default is not None:
        socket.default_value = default
    if min_value is not None:
        socket.min_value = min_value
    if max_value is not None:
        socket.max_value = max_value
    if description:
        socket.description = description
    return socket


def set_modifier_input(modifier, node_group, socket_name, value):
    """Set a Geometry Nodes modifier input on Blender 4.5-5.1 and 5.2+."""
    identifier = None
    for item in node_group.interface.items_tree:
        if (
            getattr(item, "item_type", None) == "SOCKET"
            and getattr(item, "in_out", None) == "INPUT"
            and item.name == socket_name
        ):
            identifier = item.identifier
            break

    if identifier is None:
        raise KeyError(f"Geometry Nodes input '{socket_name}' was not found")

    if bpy.app.version >= (5, 2, 0):
        properties = getattr(modifier, "properties", None)
        inputs = getattr(properties, "inputs", None) if properties else None
        socket_property = getattr(inputs, identifier, None) if inputs else None
        if socket_property is None or not hasattr(socket_property, "value"):
            raise RuntimeError(
                f"Could not access Blender 5.2+ modifier input '{identifier}'"
            )
        socket_property.value = value
    else:
        modifier[identifier] = value

    modifier.id_data.update_tag()


def _socket_or_value(links, input_socket, value_or_socket):
    if isinstance(value_or_socket, (int, float)):
        input_socket.default_value = float(value_or_socket)
    else:
        links.new(value_or_socket, input_socket)


def math_node(nodes, links, operation, label, location, a, b):
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    node.label = label
    node.location = location
    _socket_or_value(links, node.inputs[0], a)
    _socket_or_value(links, node.inputs[1], b)
    return node.outputs[0]


def vector_scale_node(nodes, links, vector_socket, scale_socket, label, location):
    node = nodes.new("ShaderNodeVectorMath")
    node.operation = "SCALE"
    node.label = label
    node.location = location
    links.new(vector_socket, node.inputs[0])
    links.new(scale_socket, node.inputs["Scale"])
    return node.outputs[0]


def spherified_factor(nodes, links, axis_a, axis_b, label, base_x, base_y):
    """sqrt(max(1 - a²/2 - b²/2 + a²*b²/3, 0))."""
    a2 = math_node(nodes, links, "MULTIPLY", f"{label}: a squared",
                   (base_x, base_y), axis_a, axis_a)
    b2 = math_node(nodes, links, "MULTIPLY", f"{label}: b squared",
                   (base_x, base_y - 150), axis_b, axis_b)
    a2_half = math_node(nodes, links, "DIVIDE", f"{label}: a² / 2",
                        (base_x + 180, base_y), a2, 2.0)
    b2_half = math_node(nodes, links, "DIVIDE", f"{label}: b² / 2",
                        (base_x + 180, base_y - 150), b2, 2.0)
    first_sub = math_node(nodes, links, "SUBTRACT", f"{label}: 1 - a²/2",
                          (base_x + 380, base_y), 1.0, a2_half)
    second_sub = math_node(nodes, links, "SUBTRACT", f"{label}: subtract b²/2",
                           (base_x + 580, base_y), first_sub, b2_half)
    product = math_node(nodes, links, "MULTIPLY", f"{label}: a² * b²",
                        (base_x + 180, base_y - 300), a2, b2)
    product_third = math_node(nodes, links, "DIVIDE", f"{label}: a²b² / 3",
                              (base_x + 380, base_y - 300), product, 3.0)
    add_product = math_node(nodes, links, "ADD", f"{label}: add product term",
                            (base_x + 800, base_y), second_sub, product_third)
    non_negative = math_node(nodes, links, "MAXIMUM", f"{label}: clamp to zero",
                             (base_x + 1000, base_y), add_product, 0.0)
    sqrt_node = nodes.new("ShaderNodeMath")
    sqrt_node.operation = "SQRT"
    sqrt_node.label = f"{label}: square root"
    sqrt_node.location = (base_x + 1200, base_y)
    links.new(non_negative, sqrt_node.inputs[0])
    return sqrt_node.outputs[0]


def create_face_node_group(face_id, tile_x, tile_y, grid_radius):
    group_name = NODE_GROUP_PREFIX + face_id
    existing = bpy.data.node_groups.get(group_name)
    if existing is not None:
        return existing

    tree = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
    tree.is_modifier = True

    add_interface_socket(tree, "Geometry", "INPUT", "NodeSocketGeometry")
    add_interface_socket(
        tree, "Planet Radius", "INPUT", "NodeSocketFloat",
        default=1000.0, min_value=0.001,
        description="Radius of the inner spherical world; the centre is world origin.",
    )
    add_interface_socket(
        tree, "Grid Radius", "INPUT", "NodeSocketFloat",
        default=grid_radius, min_value=0.001,
        description="Half-size used when the flat source grid was created.",
    )
    add_interface_socket(
        tree, "Tile Offset", "INPUT", "NodeSocketVector",
        default=(tile_x * 2.0 * grid_radius, tile_y * 2.0 * grid_radius, 0.0),
        description="Object translation used to lay this face out in the flat cube net.",
    )
    add_interface_socket(
        tree, "Use Projection", "INPUT", "NodeSocketBool",
        default=True,
        description="On: display this flat cube-net face on the spherical planet.",
    )
    add_interface_socket(tree, "Geometry", "OUTPUT", "NodeSocketGeometry")

    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    group_in = nodes.new("NodeGroupInput")
    group_in.location = (-1700, 400)
    group_out = nodes.new("NodeGroupOutput")
    group_out.location = (3300, 400)

    position = nodes.new("GeometryNodeInputPosition")
    position.label = "Flat source position (X/Y) + sculpt height (Z)"
    position.location = (-1700, -100)

    separate = nodes.new("ShaderNodeSeparateXYZ")
    separate.location = (-1500, -100)
    links.new(position.outputs["Position"], separate.inputs["Vector"])

    u = math_node(
        nodes, links, "DIVIDE", "Normalize flat X to cube-face U",
        (-1280, 100), separate.outputs["X"], group_in.outputs["Grid Radius"],
    )
    v = math_node(
        nodes, links, "DIVIDE", "Normalize flat Y to cube-face V",
        (-1280, -100), separate.outputs["Y"], group_in.outputs["Grid Radius"],
    )

    # Convert this net tile's U/V coordinates into the corresponding cube face.
    rule_by_face = {item[0]: item[4] for item in FACE_DEFINITIONS}
    rules = rule_by_face[face_id]
    rule_sockets = {
        "U": u,
        "V": v,
    }
    neg_u = math_node(nodes, links, "MULTIPLY", "-U", (-1060, -300), u, -1.0)
    neg_v = math_node(nodes, links, "MULTIPLY", "-V", (-1060, -460), v, -1.0)
    rule_sockets["NEG_U"] = neg_u
    rule_sockets["NEG_V"] = neg_v

    combine_cube = nodes.new("ShaderNodeCombineXYZ")
    combine_cube.label = f"Cube coordinates: {face_id}"
    combine_cube.location = (-800, 100)
    for axis, rule in zip(("X", "Y", "Z"), rules):
        socket = combine_cube.inputs[axis]
        if isinstance(rule, str):
            links.new(rule_sockets[rule], socket)
        else:
            socket.default_value = float(rule)

    cube_separate = nodes.new("ShaderNodeSeparateXYZ")
    cube_separate.label = "Cube-face coordinates"
    cube_separate.location = (-600, 100)
    links.new(combine_cube.outputs["Vector"], cube_separate.inputs["Vector"])
    cx = cube_separate.outputs["X"]
    cy = cube_separate.outputs["Y"]
    cz = cube_separate.outputs["Z"]

    # Spherified-cube mapping. This keeps the six face boundaries coincident.
    fx = spherified_factor(nodes, links, cy, cz, "X factor", -300, 450)
    fy = spherified_factor(nodes, links, cz, cx, "Y factor", -300, -350)
    fz = spherified_factor(nodes, links, cx, cy, "Z factor", -300, -1150)

    sx = math_node(nodes, links, "MULTIPLY", "Spherified X", (1250, 400), cx, fx)
    sy = math_node(nodes, links, "MULTIPLY", "Spherified Y", (1250, 200), cy, fy)
    sz = math_node(nodes, links, "MULTIPLY", "Spherified Z", (1250, 0), cz, fz)

    combine_sphere = nodes.new("ShaderNodeCombineXYZ")
    combine_sphere.label = "Spherified cube direction"
    combine_sphere.location = (1450, 300)
    links.new(sx, combine_sphere.inputs["X"])
    links.new(sy, combine_sphere.inputs["Y"])
    links.new(sz, combine_sphere.inputs["Z"])

    radial_distance = math_node(
        nodes, links, "ADD", "Radial distance = Planet Radius + sculpt Z",
        (1450, -100), group_in.outputs["Planet Radius"], separate.outputs["Z"],
    )
    sphere_position = vector_scale_node(
        nodes, links, combine_sphere.outputs["Vector"], radial_distance,
        "Scale direction by radial distance", (1700, 300),
    )

    # Each flat face object is translated to its cube-net tile centre. Cancel
    # that object translation in projected mode so all six outputs meet at
    # world-space origin and form one sphere.
    subtract_offset = nodes.new("ShaderNodeVectorMath")
    subtract_offset.operation = "SUBTRACT"
    subtract_offset.label = "Spherical position in object-local space"
    subtract_offset.location = (1950, 300)
    links.new(sphere_position, subtract_offset.inputs[0])
    links.new(group_in.outputs["Tile Offset"], subtract_offset.inputs[1])

    set_position = nodes.new("GeometryNodeSetPosition")
    set_position.label = "Project face onto inner sphere"
    set_position.location = (2200, 300)
    links.new(group_in.outputs["Geometry"], set_position.inputs["Geometry"])
    links.new(subtract_offset.outputs["Vector"], set_position.inputs["Position"])

    display_switch = nodes.new("GeometryNodeSwitch")
    display_switch.input_type = "GEOMETRY"
    display_switch.label = "Flat net / spherical preview"
    display_switch.location = (2950, 400)
    links.new(group_in.outputs["Use Projection"], display_switch.inputs["Switch"])
    links.new(group_in.outputs["Geometry"], display_switch.inputs["False"])
    links.new(set_position.outputs["Geometry"], display_switch.inputs["True"])
    links.new(display_switch.outputs["Output"], group_out.inputs["Geometry"])

    return tree


# -----------------------------------------------------------------------------
# Mesh creation and collection helpers
# -----------------------------------------------------------------------------


def cube_lattice_coordinate(face_id, i, j, resolution):
    """Return this face vertex's exact integer coordinate on the cube surface."""
    u = -resolution + 2 * i
    v = -resolution + 2 * j
    n = resolution
    rules = {item[0]: item[4] for item in FACE_DEFINITIONS}[face_id]
    values = {"U": u, "V": v, "NEG_U": -u, "NEG_V": -v}
    result = []
    for rule in rules:
        result.append(values[rule] if isinstance(rule, str) else int(rule * n))
    return tuple(result)


def create_face_mesh(name, face_id, grid_radius, resolution):
    vertices = []
    faces = []
    cube_x = []
    cube_y = []
    cube_z = []
    side = resolution + 1

    for j in range(side):
        y = -grid_radius + (2.0 * grid_radius * j / resolution)
        for i in range(side):
            x = -grid_radius + (2.0 * grid_radius * i / resolution)
            vertices.append((x, y, 0.0))
            cx, cy, cz = cube_lattice_coordinate(face_id, i, j, resolution)
            cube_x.append(cx)
            cube_y.append(cy)
            cube_z.append(cz)

    for j in range(resolution):
        for i in range(resolution):
            a = j * side + i
            b = a + 1
            d = (j + 1) * side + i
            c = d + 1
            # Winding gives a -Z normal: inward toward the centre in this workflow.
            faces.append((a, d, c, b))

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()

    # Stable seam identity survives Sculpt Mode edits and object transforms.
    for attr_name, values in (
        ("swb_cube_x", cube_x),
        ("swb_cube_y", cube_y),
        ("swb_cube_z", cube_z),
    ):
        attribute = mesh.attributes.new(
            name=attr_name,
            type="INT",
            domain="POINT",
        )
        for item, value in zip(attribute.data, values):
            item.value = value

    # Last agreed height on duplicated seam vertices. This lets Sync Seams
    # detect which region actually changed since the previous synchronization.
    baseline = mesh.attributes.new(
        name=SEAM_BASELINE_ATTR,
        type="FLOAT",
        domain="POINT",
    )
    for item in baseline.data:
        item.value = 0.0

    return mesh


def create_unique_collection(scene, base_name):
    collection = bpy.data.collections.new(base_name)
    scene.collection.children.link(collection)
    collection["swb_is_planet_collection"] = True
    return collection


def get_planet_collection(obj):
    if obj is None:
        return None
    for collection in obj.users_collection:
        if collection.get("swb_is_planet_collection", False):
            return collection
    return None


def iter_planet_faces(collection):
    if collection is None:
        return []
    return [
        obj for obj in collection.objects
        if obj.type == "MESH" and obj.get("swb_is_planet_face", False)
    ]


def find_projection_modifier(obj):
    modifier = obj.modifiers.get(MODIFIER_NAME)
    if modifier and modifier.type == "NODES" and modifier.node_group:
        return modifier
    return None


def deselect_all(context):
    for obj in context.selected_objects:
        obj.select_set(False)


def cube_to_sphere_direction(key, resolution):
    """Spherified-cube direction for an integer cube-surface coordinate."""
    x, y, z = (float(value) / float(resolution) for value in key)
    fx = max(0.0, 1.0 - 0.5 * y * y - 0.5 * z * z + (y * y * z * z) / 3.0) ** 0.5
    fy = max(0.0, 1.0 - 0.5 * z * z - 0.5 * x * x + (z * z * x * x) / 3.0) ** 0.5
    fz = max(0.0, 1.0 - 0.5 * x * x - 0.5 * y * y + (x * x * y * y) / 3.0) ** 0.5
    direction = Vector((x * fx, y * fy, z * fz))
    if direction.length_squared < 1.0e-12:
        return Vector((0.0, 0.0, 1.0))
    return direction.normalized()


def smooth_falloff(t):
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (t * t * (3.0 - 2.0 * t))


def sync_planet_seams(collection):
    """Synchronize only duplicated boundary heights; never reshape inner rows.

    Previous versions also modified the first few rows next to every seam to
    force matching derivatives. That could visibly pull/compress terrain and
    was not stable under repeated syncs. In this version the source data is
    only reconciled at shared cube-lattice coordinates. The spherical preview
    is built as one welded mesh, so smooth vertex normals are shared naturally.
    """
    faces = iter_planet_faces(collection)
    if len(faces) != 6:
        raise RuntimeError(f"Expected 6 planet faces, found {len(faces)}")

    resolution = int(collection.get("swb_resolution", 0))
    if resolution < 2:
        raise RuntimeError("Invalid planet resolution")

    seam_groups = {}
    baseline_missing = set()

    for obj in faces:
        mesh = obj.data
        face_id = str(obj.get("swb_face_id", ""))
        if face_id not in FACE_NORMAL_AXIS:
            raise RuntimeError(f"Unknown face id on {obj.name}: {face_id}")

        attrs = [mesh.attributes.get(name) for name in (
            "swb_cube_x", "swb_cube_y", "swb_cube_z"
        )]
        if any(attribute is None for attribute in attrs):
            raise RuntimeError(
                f"Seam data missing on {obj.name}. Recreate this planet with the updated add-on."
            )

        values = [[item.value for item in attribute.data] for attribute in attrs]
        if any(len(axis_values) != len(mesh.vertices) for axis_values in values):
            raise RuntimeError(f"Seam attribute size mismatch on {obj.name}")
        keys = list(zip(*values))

        baseline = mesh.attributes.get(SEAM_BASELINE_ATTR)
        if baseline is None or len(baseline.data) != len(mesh.vertices):
            baseline = mesh.attributes.new(
                name=SEAM_BASELINE_ATTR,
                type="FLOAT",
                domain="POINT",
            )
            for index, item in enumerate(baseline.data):
                item.value = float(mesh.vertices[index].co.z)
            baseline_missing.add(obj.name)

        for index, key in enumerate(keys):
            # Two fixed cube coordinates identify an edge; three identify a corner.
            if sum(abs(component) == resolution for component in key) >= 2:
                seam_groups.setdefault(tuple(key), []).append((obj, index))

    changed_count = 0
    paired_edge_points = 0

    for key, members in seam_groups.items():
        if len(members) < 2:
            continue
        if len(members) == 2:
            paired_edge_points += 1

        current_values = [float(obj.data.vertices[index].co.z) for obj, index in members]
        changed_values = []
        old_baselines = []
        for obj, index in members:
            baseline = obj.data.attributes.get(SEAM_BASELINE_ATTR)
            old = float(baseline.data[index].value)
            old_baselines.append(old)
            current = float(obj.data.vertices[index].co.z)
            if abs(current - old) > 1.0e-6:
                changed_values.append(current)

        if any(obj.name in baseline_missing for obj, _index in members):
            # Migration from older files without a baseline: keep the largest
            # existing displacement rather than flattening previously sculpted data.
            target = max(current_values, key=lambda value: abs(value))
        elif len(changed_values) == 1:
            target = changed_values[0]
        elif len(changed_values) > 1:
            target = sum(changed_values) / len(changed_values)
        else:
            target = sum(old_baselines) / len(old_baselines)

        for obj, index in members:
            vertex = obj.data.vertices[index]
            if abs(float(vertex.co.z) - target) > 1.0e-7:
                vertex.co.z = target
                changed_count += 1
            obj.data.attributes.get(SEAM_BASELINE_ATTR).data[index].value = target

    for obj in faces:
        obj.data.update()
        obj.data.update_tag()

    return len(seam_groups), changed_count, paired_edge_points, 0


def find_sphere_preview(collection):
    for obj in collection.objects:
        if obj.get("swb_is_sphere_preview", False):
            return obj
    return None


def build_sphere_preview(collection, context):
    """Build a truly welded sphere preview directly from cube-lattice keys.

    Each physical cube-surface sample is created exactly once, including all
    face boundaries and corners. This avoids positional weld tolerances and
    prevents a seam from splitting when two source regions have tiny height
    differences. Boundary values are reconciled before the mesh is generated.
    All polygons are oriented toward the planet centre (inward normals).
    """
    faces = iter_planet_faces(collection)
    if len(faces) != 6:
        raise RuntimeError(f"Expected 6 source faces, found {len(faces)}")

    resolution = int(collection.get("swb_resolution", 0))
    radius = float(collection.get("swb_planet_radius", 1000.0))
    if resolution < 2 or radius <= 0.001:
        raise RuntimeError("Invalid planet resolution or radius")

    # Make duplicate source-edge values agree before constructing shared vertices.
    sync_planet_seams(collection)

    key_to_index = {}
    unique_keys = []
    height_samples = {}
    face_vertex_keys = {}

    for source in faces:
        mesh = source.data
        attrs = [mesh.attributes.get(name) for name in (
            "swb_cube_x", "swb_cube_y", "swb_cube_z"
        )]
        if any(attribute is None for attribute in attrs):
            raise RuntimeError(f"Cube-lattice data missing on {source.name}")
        x_values, y_values, z_values = [
            [item.value for item in attribute.data] for attribute in attrs
        ]
        if any(len(values) != len(mesh.vertices) for values in (x_values, y_values, z_values)):
            raise RuntimeError(f"Cube-lattice attribute size mismatch on {source.name}")

        keys = []
        for index, vertex in enumerate(mesh.vertices):
            key = (int(x_values[index]), int(y_values[index]), int(z_values[index]))
            keys.append(key)
            if key not in key_to_index:
                key_to_index[key] = len(unique_keys)
                unique_keys.append(key)
            height_samples.setdefault(key, []).append(float(vertex.co.z))
        face_vertex_keys[source.name] = keys

    # Shared keys become one actual mesh vertex, not duplicated vertices that
    # merely happen to occupy the same position.
    vertices = []
    for key in unique_keys:
        direction = cube_to_sphere_direction(key, resolution)
        samples = height_samples[key]
        height = sum(samples) / len(samples)
        radial_distance = max(0.001, radius + height)
        vertices.append(tuple(direction * radial_distance))

    polygons = []
    # The cube-net face mappings are authored so the source winding is already
    # inward on all six sides. Preserve that order; reversing selected faces
    # would create half an inside-out sphere.
    for source in faces:
        keys = face_vertex_keys[source.name]
        for polygon in source.data.polygons:
            indices = [key_to_index[keys[local_index]] for local_index in polygon.vertices]
            if len(indices) >= 3:
                polygons.append(tuple(indices))

    # A cube surface with N segments per edge has V=6N^2+2, F=6N^2,
    # and E=12N^2. Check edge incidence before accepting the preview mesh.
    edge_use = {}
    for polygon in polygons:
        for edge_index in range(len(polygon)):
            a = polygon[edge_index]
            b = polygon[(edge_index + 1) % len(polygon)]
            edge = (a, b) if a < b else (b, a)
            edge_use[edge] = edge_use.get(edge, 0) + 1
    bad_edges = sum(1 for uses in edge_use.values() if uses != 2)
    expected_vertices = 6 * resolution * resolution + 2
    expected_faces = 6 * resolution * resolution
    if len(vertices) != expected_vertices or len(polygons) != expected_faces or bad_edges:
        raise RuntimeError(
            "Generated sphere topology is not closed/manifold "
            f"(V={len(vertices)}/{expected_vertices}, F={len(polygons)}/{expected_faces}, "
            f"bad edges={bad_edges}). Check face lattice definitions."
        )

    preview_mesh = bpy.data.meshes.new("SWB_SpherePreviewMesh")
    preview_mesh.from_pydata(vertices, [], polygons)
    preview_mesh.update(calc_edges=True)

    for attr_name, axis in (("swb_cube_x", 0), ("swb_cube_y", 1), ("swb_cube_z", 2)):
        attribute = preview_mesh.attributes.new(
            name=attr_name,
            type="INT",
            domain="POINT",
        )
        for item, key in zip(attribute.data, unique_keys):
            item.value = key[axis]

    for polygon in preview_mesh.polygons:
        polygon.use_smooth = True
    preview_mesh.update()

    # Sanity-check the actual mesh normals: the average face normal must point
    # toward the origin. This catches accidental face-winding regressions.
    orientation_score = 0.0
    for polygon in preview_mesh.polygons:
        orientation_score += polygon.normal.dot(polygon.center) * polygon.area
    if orientation_score >= 0.0:
        bpy.data.meshes.remove(preview_mesh)
        raise RuntimeError(
            "Sphere preview normals are not inward-facing. Refusing to create an incorrectly oriented sphere."
        )

    preview = find_sphere_preview(collection)
    if preview is None:
        preview = bpy.data.objects.new("SWB_Planet_SpherePreview", preview_mesh)
        collection.objects.link(preview)
    else:
        old_mesh = preview.data
        preview.data = preview_mesh
        if old_mesh and old_mesh.users == 0:
            bpy.data.meshes.remove(old_mesh)

    preview.location = (0.0, 0.0, 0.0)
    preview.rotation_euler = (0.0, 0.0, 0.0)
    preview.scale = (1.0, 1.0, 1.0)
    preview.hide_set(False)
    preview.hide_render = False
    preview.hide_select = False
    preview["swb_is_sphere_preview"] = True
    preview["swb_planet_radius"] = radius
    preview["swb_preview_mapping_version"] = 2
    preview["swb_preview_vertex_count"] = len(vertices)
    preview["swb_preview_face_count"] = len(polygons)

    for source in faces:
        source.hide_set(True)
        source.hide_render = True

    return preview


def apply_sphere_preview_to_sources(collection, context):
    """Commit radial displacement from the spherical mesh to source face Z values."""
    preview = find_sphere_preview(collection)
    if preview is None or preview.data is None:
        return 0, 0.0, "No spherical preview exists; nothing to transfer."

    attrs = [preview.data.attributes.get(name) for name in (
        "swb_cube_x", "swb_cube_y", "swb_cube_z"
    )]
    if any(attribute is None for attribute in attrs):
        return 0, 0.0, (
            "The sphere no longer has its source-vertex map. Topology-changing tools "
            "such as voxel remesh or Dyntopo can discard that map; this sculpt pass "
            "cannot be transferred automatically. Use topology-preserving brushes."
        )

    if any(attribute.domain != "POINT" or len(attribute.data) != len(preview.data.vertices)
           for attribute in attrs):
        return 0, 0.0, (
            "The sphere's source-vertex map is incomplete or has a different vertex count. "
            "Its edits were not transferred to avoid corrupting the flat regions."
        )

    resolution = int(collection.get("swb_resolution", 0))
    radius = float(collection.get("swb_planet_radius", 1000.0))
    x_values, y_values, z_values = [
        [item.value for item in attribute.data] for attribute in attrs
    ]

    height_samples = {}
    max_angle = 0.0
    for index, vertex in enumerate(preview.data.vertices):
        key = (int(x_values[index]), int(y_values[index]), int(z_values[index]))
        # The planet centre is the world origin. Include the object transform so
        # accidental object-level transforms are not silently mistaken for height.
        world_position = preview.matrix_world @ vertex.co
        radial_distance = world_position.length
        if radial_distance < 1.0e-8:
            continue
        height_samples.setdefault(key, []).append(radial_distance - radius)

        expected_direction = cube_to_sphere_direction(key, resolution)
        actual_direction = world_position.normalized()
        max_angle = max(max_angle, expected_direction.angle(actual_direction))

    # Older preview meshes could still contain duplicate boundary vertices.
    # Average their samples during migration instead of letting whichever
    # duplicate happened to be iterated last overwrite the others.
    heights = {
        key: sum(values) / len(values)
        for key, values in height_samples.items()
        if values
    }

    updated = 0
    for source in iter_planet_faces(collection):
        mesh = source.data
        source_attrs = [mesh.attributes.get(name) for name in (
            "swb_cube_x", "swb_cube_y", "swb_cube_z"
        )]
        if any(attribute is None for attribute in source_attrs):
            raise RuntimeError(f"Cube-lattice data missing on {source.name}")
        sx, sy, sz = [
            [item.value for item in attribute.data] for attribute in source_attrs
        ]
        if any(len(values) != len(mesh.vertices) for values in (sx, sy, sz)):
            raise RuntimeError(f"Cube-lattice attribute size mismatch on {source.name}")

        for index, key in enumerate(zip(sx, sy, sz)):
            height = heights.get(tuple(key))
            if height is None:
                continue
            if abs(float(mesh.vertices[index].co.z) - height) > 1.0e-7:
                mesh.vertices[index].co.z = height
                updated += 1
        mesh.update()
        mesh.update_tag()

    angle_degrees = max_angle * 57.29577951308232
    if updated:
        note = f"Committed radial sculpt to source regions ({updated} vertex values updated)."
    else:
        note = "No radial height differences found; source regions were already up to date."
    if angle_degrees > 0.5:
        note += (
            f" Warning: maximum tangential deviation is {angle_degrees:.2f} degrees. "
            "Only radial displacement can be represented in the flat height-field."
        )
    return updated, angle_degrees, note


def show_flat_sources(collection):
    for source in iter_planet_faces(collection):
        source.hide_set(False)
        source.hide_render = False
    preview = find_sphere_preview(collection)
    if preview is not None:
        preview.hide_set(True)
        preview.hide_render = True


def is_planet_object(obj):
    return bool(
        obj
        and (obj.get("swb_is_planet_face", False)
             or obj.get("swb_is_sphere_preview", False))
    )


# -----------------------------------------------------------------------------
# Operators
# -----------------------------------------------------------------------------


class SWB_OT_CreateCubeNetPlanet(bpy.types.Operator):
    bl_idname = "swb.create_cube_net_planet"
    bl_label = "Create Cube-Net Planet"
    bl_description = "Create six flat editable faces with a live spherical preview"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        planet_radius = float(scene.swbcn_planet_radius)
        resolution = int(scene.swbcn_cube_resolution)

        if planet_radius <= 0.001:
            self.report({"ERROR"}, "Planet Radius must be greater than zero")
            return {"CANCELLED"}
        if resolution < 2:
            self.report({"ERROR"}, "Resolution must be at least 2")
            return {"CANCELLED"}

        collection = create_unique_collection(scene, COLLECTION_BASE_NAME)
        collection["swb_planet_radius"] = planet_radius
        collection["swb_grid_radius"] = planet_radius
        collection["swb_resolution"] = resolution
        collection["swb_projected"] = True

        created_objects = []
        try:
            for face_id, face_suffix, tile_x, tile_y, _rules in FACE_DEFINITIONS:
                mesh = create_face_mesh(
                    f"SWB_{face_id}_SourceMesh",
                    face_id,
                    planet_radius,
                    resolution,
                )
                obj = bpy.data.objects.new(f"SWB_Planet_{face_suffix}", mesh)
                collection.objects.link(obj)
                created_objects.append(obj)

                obj.location = (
                    tile_x * 2.0 * planet_radius,
                    tile_y * 2.0 * planet_radius,
                    0.0,
                )
                obj.rotation_euler = (0.0, 0.0, 0.0)
                obj.scale = (1.0, 1.0, 1.0)
                obj["swb_is_planet_face"] = True
                obj["swb_face_id"] = face_id
                obj["swb_planet_radius"] = planet_radius
                obj["swb_grid_radius"] = planet_radius
                obj["swb_resolution"] = resolution

                node_group = create_face_node_group(
                    face_id, tile_x, tile_y, planet_radius
                )
                modifier = obj.modifiers.new(MODIFIER_NAME, "NODES")
                modifier.node_group = node_group
                modifier.show_in_editmode = True
                modifier.show_on_cage = False
                set_modifier_input(modifier, node_group, "Planet Radius", planet_radius)
                set_modifier_input(modifier, node_group, "Grid Radius", planet_radius)
                set_modifier_input(
                    modifier,
                    node_group,
                    "Tile Offset",
                    (tile_x * 2.0 * planet_radius, tile_y * 2.0 * planet_radius, 0.0),
                )
                set_modifier_input(modifier, node_group, "Use Projection", True)

        except Exception as exc:
            for obj in list(collection.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(collection, do_unlink=True)
            self.report({"ERROR"}, f"Could not create cube-net planet: {exc}")
            return {"CANCELLED"}

        try:
            preview = build_sphere_preview(collection, context)
        except Exception as exc:
            for obj in list(collection.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(collection, do_unlink=True)
            self.report({"ERROR"}, f"Could not build welded sphere preview: {exc}")
            return {"CANCELLED"}

        deselect_all(context)
        preview.select_set(True)
        context.view_layer.objects.active = preview
        context.view_layer.update()

        self.report(
            {"INFO"},
            f"Created six editable source faces and one welded sphere preview at resolution {resolution} x {resolution}",
        )
        return {"FINISHED"}


class SWB_OT_SyncPlanetSeams(bpy.types.Operator):
    bl_idname = "swb.sync_planet_seams"
    bl_label = "Sync Seams"
    bl_description = "Synchronize sculpt heights on all duplicated cube-face boundary vertices"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return context.mode == "OBJECT" and is_planet_object(obj)

    def execute(self, context):
        collection = get_planet_collection(context.active_object)
        if collection is None:
            self.report({"ERROR"}, "Could not find the planet collection")
            return {"CANCELLED"}
        transfer_note = ""
        try:
            if bool(collection.get("swb_projected", True)):
                _updated, _angle, transfer_note = apply_sphere_preview_to_sources(collection, context)
            point_count, changed_count, edge_count, blended_count = sync_planet_seams(collection)
            if bool(collection.get("swb_projected", True)):
                build_sphere_preview(collection, context)
            context.view_layer.update()
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Synced {point_count} seam points / {edge_count} shared edge samples; "
            f"updated {changed_count} duplicated border vertices. {transfer_note}",
        )
        return {"FINISHED"}


class SWB_OT_SetPlanetDisplay(bpy.types.Operator):
    bl_idname = "swb.set_planet_display"
    bl_label = "Set Planet Display"
    bl_options = {"REGISTER", "UNDO"}

    projected: BoolProperty(default=True)

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return context.mode == "OBJECT" and is_planet_object(obj)

    def execute(self, context):
        obj = context.active_object
        collection = get_planet_collection(obj)
        faces = iter_planet_faces(collection)
        if not faces:
            self.report({"ERROR"}, "Could not find the other faces of this planet")
            return {"CANCELLED"}

        transfer_note = ""
        try:
            was_projected = bool(collection.get("swb_projected", True))

            # If the user sculpted the welded preview, preserve its radial
            # height changes before replacing/hiding it or returning to the net.
            if was_projected:
                _updated, _angle, transfer_note = apply_sphere_preview_to_sources(collection, context)

            if self.projected:
                point_count, changed_count, edge_count, blended_count = sync_planet_seams(collection)
                for face in faces:
                    modifier = find_projection_modifier(face)
                    if modifier is None:
                        raise RuntimeError(f"Projection modifier missing on {face.name}")
                    set_modifier_input(modifier, modifier.node_group, "Use Projection", True)
                context.view_layer.update()
                preview = build_sphere_preview(collection, context)
                deselect_all(context)
                preview.select_set(True)
                context.view_layer.objects.active = preview
            else:
                # Preview edits are copied to source heights before the flat
                # source regions are shown. Seam sync changes boundary duplicates only.
                point_count, changed_count, edge_count, blended_count = sync_planet_seams(collection)
                for face in faces:
                    modifier = find_projection_modifier(face)
                    if modifier is None:
                        raise RuntimeError(f"Projection modifier missing on {face.name}")
                    set_modifier_input(modifier, modifier.node_group, "Use Projection", False)
                show_flat_sources(collection)
                deselect_all(context)
                for face in faces:
                    face.select_set(True)
                context.view_layer.objects.active = faces[0]
            collection["swb_projected"] = bool(self.projected)
            context.view_layer.update()
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        message = "Display set to " + ("sphere" if self.projected else "flat cube net")
        if transfer_note:
            message += ". " + transfer_note
        self.report({"INFO"}, message)
        return {"FINISHED"}


class SWB_OT_UpdatePlanetRadius(bpy.types.Operator):
    bl_idname = "swb.update_planet_radius"
    bl_label = "Update Planet Radius"
    bl_description = "Update the spherical radius for all faces in the active planet collection"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and is_planet_object(context.active_object)

    def execute(self, context):
        obj = context.active_object
        collection = get_planet_collection(obj)
        faces = iter_planet_faces(collection)
        radius = float(context.scene.swbcn_planet_radius)
        if radius <= 0.001:
            self.report({"ERROR"}, "Planet Radius must be greater than zero")
            return {"CANCELLED"}

        try:
            if bool(collection.get("swb_projected", True)):
                apply_sphere_preview_to_sources(collection, context)
            for face in faces:
                modifier = find_projection_modifier(face)
                if modifier is None:
                    raise RuntimeError(f"Projection modifier missing on {face.name}")
                set_modifier_input(modifier, modifier.node_group, "Planet Radius", radius)
                face["swb_planet_radius"] = radius
            collection["swb_planet_radius"] = radius
            context.view_layer.update()
            if bool(collection.get("swb_projected", True)):
                preview = build_sphere_preview(collection, context)
                deselect_all(context)
                preview.select_set(True)
                context.view_layer.objects.active = preview
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, f"Updated planet radius to {radius:g}")
        return {"FINISHED"}


class SWB_OT_CommitSphereSculpt(bpy.types.Operator):
    bl_idname = "swb.commit_sphere_sculpt"
    bl_label = "Commit Sphere Sculpt"
    bl_description = "Copy radial edits from the sphere preview into the six flat source regions"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return (
            context.mode == "OBJECT"
            and context.active_object is not None
            and context.active_object.get("swb_is_sphere_preview", False)
        )

    def execute(self, context):
        collection = get_planet_collection(context.active_object)
        if collection is None:
            self.report({"ERROR"}, "Could not find the planet collection")
            return {"CANCELLED"}
        try:
            updated, angle, note = apply_sphere_preview_to_sources(collection, context)
            sync_planet_seams(collection)
            collection["swb_last_auto_commit_status"] = note
            collection["swb_sphere_commit_count"] = int(
                collection.get("swb_sphere_commit_count", 0)
            ) + 1
            context.view_layer.update()
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, note)
        return {"FINISHED"}


class SWB_OT_SetCollisionSuffix(bpy.types.Operator):
    bl_idname = "swb.set_collision_suffix"
    bl_label = "Set Collision Suffix"
    bl_description = "Add or remove the -col suffix on selected mesh object names"
    bl_options = {"REGISTER", "UNDO"}

    add_suffix: BoolProperty(default=True)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and bool(context.selected_objects or context.active_object)

    def execute(self, context):
        selected = [obj for obj in context.selected_objects if obj.type == "MESH"]
        if not selected and context.active_object and context.active_object.type == "MESH":
            selected = [context.active_object]
        if not selected:
            self.report({"WARNING"}, "Select at least one mesh object")
            return {"CANCELLED"}

        changed = 0
        for obj in selected:
            name = obj.name
            if self.add_suffix:
                if name.endswith("-col"):
                    continue
                base = name
                candidate = base + "-col"
                index = 1
                while candidate in bpy.data.objects and bpy.data.objects[candidate] is not obj:
                    candidate = f"{base}.{index:03d}-col"
                    index += 1
                obj.name = candidate
                changed += 1
            else:
                if not name.endswith("-col"):
                    continue
                obj.name = name[:-4]
                changed += 1

        self.report(
            {"INFO"},
            f"Updated -col suffix on {changed} object(s)",
        )
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# Sidebar
# -----------------------------------------------------------------------------


class SWB_PT_CubeNetPanel(bpy.types.Panel):
    bl_label = "SphereWorld Builder"
    bl_idname = "SWB_PT_cube_net_panel_v2"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        obj = context.active_object

        box = layout.box()
        box.label(text="Planet", icon="SPHERE")
        box.prop(scene, "swbcn_planet_radius", text="Radius")
        box.prop(scene, "swbcn_cube_resolution", text="Segments / Face")
        box.operator("swb.create_cube_net_planet", icon="MESH_CUBE")

        if obj and obj.type == "MESH" and is_planet_object(obj):
            collection = get_planet_collection(obj)
            projected = bool(collection.get("swb_projected", True)) if collection else True
            box = layout.box()
            box.label(text="Display", icon="GEOMETRY_NODES")
            row = box.row(align=True)
            flat = row.operator("swb.set_planet_display", text="Flat Net", depress=not projected)
            flat.projected = False
            sphere = row.operator("swb.set_planet_display", text="Sphere", depress=projected)
            sphere.projected = True
            box.operator("swb.sync_planet_seams", icon="AUTOMERGE_ON")
            box.operator("swb.update_planet_radius", icon="FILE_REFRESH")
            if obj.get("swb_is_planet_face", False):
                box.label(text=f"Active face: {obj.get('swb_face_id', 'Unknown')}")
            else:
                box.label(text="Welded sphere preview")
            box.label(text="Sphere sculpt auto-commits when leaving Sculpt Mode.", icon="CHECKMARK")
            last_commit_status = collection.get("swb_last_auto_commit_status", "")
            if last_commit_status:
                box.label(text=str(last_commit_status)[:100], icon="INFO")
            box.label(text="One shared vertex per seam; smooth inward-facing normals.")

        box = layout.box()
        box.label(text="Godot Collision Naming", icon="MOD_PHYSICS")
        box.operator("swb.set_collision_suffix", text="Add -col to Selected", icon="ADD").add_suffix = True
        box.operator("swb.set_collision_suffix", text="Remove -col", icon="REMOVE").add_suffix = False
        box.label(text="Only the object name is changed.")


# -----------------------------------------------------------------------------
# Registration
# -----------------------------------------------------------------------------


CLASSES = (
    SWB_OT_CreateCubeNetPlanet,
    SWB_OT_SyncPlanetSeams,
    SWB_OT_SetPlanetDisplay,
    SWB_OT_UpdatePlanetRadius,
    SWB_OT_CommitSphereSculpt,
    SWB_OT_SetCollisionSuffix,
    SWB_PT_CubeNetPanel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.Scene.swbcn_planet_radius = FloatProperty(
        name="Planet Radius",
        description="Radius of the inner planet; centre is fixed at world origin",
        default=1000.0,
        min=0.001,
        max=1000000.0,
        precision=3,
    )
    bpy.types.Scene.swbcn_cube_resolution = IntProperty(
        name="Segments per Face",
        description="Quad segments along one edge of each cube-net face",
        default=128,
        min=2,
        max=1024,
    )

    _start_sphere_sculpt_auto_commit()


def unregister():
    _stop_sphere_sculpt_auto_commit()
    for property_name in (
        "swbcn_seam_blend_rows",
        "swbcn_cube_resolution",
        "swbcn_planet_radius",
    ):
        if hasattr(bpy.types.Scene, property_name):
            delattr(bpy.types.Scene, property_name)

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
