bl_info = {
    "name": "SphereWorld Cube Net Editor",
    "author": "SphereWorld project",
    "version": (0, 2, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Sculpt a cube-net planet and build a welded spherical preview",
    "category": "Mesh",
}

"""SphereWorld Cube Net Editor

Prototype workflow:
- Generate six separate, flat quad grids arranged as a cube net.
- Sculpt the flat source grids in Sculpt Mode. Their face normals point toward -Z.
- Positive Sculpt Draw therefore moves source Z toward negative values.
- Geometry Nodes maps each grid to one face of a spherified cube.
- The radial distance is Planet Radius + source Z, so negative source Z moves
  the inner-world surface toward the planet centre.
- "Flat Net" and "Sphere" switch all six faces in the same generated collection.
- Objects whose names end in "-col" are reserved for later Godot collision export.

Seam workflow:
- Every source vertex stores its integer cube-surface coordinate in three mesh
  point attributes: swb_cube_x/y/z.
- The six face grids necessarily contain duplicated vertices at cube seams.
- "Sync Seams" copies the strongest sculpt displacement (largest absolute Z)
  to every duplicate of the same cube-surface point. This avoids averaging a
  sculpted edge back toward zero when only one side was edited.
- Switching to Sphere runs seam synchronization automatically.

The cube net has cut edges because a closed cube surface cannot be unfolded
into a plane without cuts. Those pairs are synchronized by the same operation.
"""

import bpy
import bmesh
from bpy.props import FloatProperty, IntProperty, BoolProperty


ADDON_VERSION = (0, 2, 0)
NODE_GROUP_PREFIX = "SWB_CubeNet_v2_"
MODIFIER_NAME = "SWB Cube-Sphere Projection"
COLLECTION_BASE_NAME = "SWB_Planet"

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


def sync_planet_seams(collection):
    """Synchronize duplicated boundary vertex heights across all cube faces.

    The flat cube net necessarily cuts seven cube edges. The corresponding
    vertices are separate in Blender, but their integer cube coordinates are
    identical. For each seam point, the value with the largest absolute sculpt
    displacement wins and is copied to all face copies. This preserves a stroke
    made on only one side instead of averaging it toward the untouched zero.
    """
    faces = iter_planet_faces(collection)
    if len(faces) != 6:
        raise RuntimeError(f"Expected 6 planet faces, found {len(faces)}")

    seam_groups = {}
    for obj in faces:
        mesh = obj.data
        attrs = [mesh.attributes.get(name) for name in (
            "swb_cube_x", "swb_cube_y", "swb_cube_z"
        )]
        if any(attribute is None for attribute in attrs):
            raise RuntimeError(
                f"Seam data missing on {obj.name}. Recreate this planet with the updated add-on."
            )

        x_values, y_values, z_values = [
            [item.value for item in attribute.data] for attribute in attrs
        ]
        if not (len(x_values) == len(y_values) == len(z_values) == len(mesh.vertices)):
            raise RuntimeError(f"Seam attribute size mismatch on {obj.name}")

        for index, key in enumerate(zip(x_values, y_values, z_values)):
            # A cube-surface point is on an edge when at least two coordinates
            # are at +/- resolution. Interior points belong to only one face.
            if sum(abs(component) == int(obj.get("swb_resolution", 0))
                   for component in key) < 2:
                continue
            seam_groups.setdefault(tuple(key), []).append((obj, index))

    changed = 0
    synced_points = 0
    for members in seam_groups.values():
        if len(members) < 2:
            continue
        values = [obj.data.vertices[index].co.z for obj, index in members]
        winner = max(values, key=lambda value: abs(value))
        for obj, index in members:
            vertex = obj.data.vertices[index]
            if abs(vertex.co.z - winner) > 1.0e-7:
                vertex.co.z = winner
                changed += 1
        synced_points += 1

    for obj in faces:
        obj.data.update()
        obj.data.update_tag()
    return synced_points, changed


def find_sphere_preview(collection):
    for obj in collection.objects:
        if obj.get("swb_is_sphere_preview", False):
            return obj
    return None


def build_sphere_preview(collection, context):
    """Evaluate all six projected faces and weld them into one preview mesh.

    This is deliberately a preview, not the editable source. It is rebuilt when
    switching from Flat Net to Sphere, so the displayed sphere has shared edge
    vertices and continuous vertex normals instead of six object boundaries.
    """
    faces = iter_planet_faces(collection)
    if len(faces) != 6:
        raise RuntimeError(f"Expected 6 source faces, found {len(faces)}")

    # Source faces are hidden while the welded sphere preview is displayed.
    # Temporarily reveal them so their Geometry Nodes output is included in the
    # evaluated dependency graph when the preview is rebuilt.
    for source in faces:
        source.hide_set(False)
        source.hide_render = False
    context.view_layer.update()

    depsgraph = context.evaluated_depsgraph_get()
    vertices = []
    polygons = []
    offset = 0

    for source in faces:
        evaluated = source.evaluated_get(depsgraph)
        evaluated_mesh = evaluated.to_mesh()
        if evaluated_mesh is None:
            raise RuntimeError(f"Could not evaluate {source.name}")
        try:
            matrix_world = evaluated.matrix_world.copy()
            vertices.extend(matrix_world @ vertex.co for vertex in evaluated_mesh.vertices)
            for polygon in evaluated_mesh.polygons:
                polygons.append(tuple(offset + index for index in polygon.vertices))
            offset += len(evaluated_mesh.vertices)
        finally:
            evaluated.to_mesh_clear()

    preview_mesh = bpy.data.meshes.new("SWB_SpherePreviewMesh")
    preview_mesh.from_pydata(vertices, [], polygons)
    preview_mesh.update()

    # Merge exact duplicate vertices from all 12 cube edges and 8 corners.
    bm = bmesh.new()
    try:
        bm.from_mesh(preview_mesh)
        radius = float(collection.get("swb_planet_radius", 1000.0))
        merge_distance = max(1.0e-6, radius * 1.0e-7)
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=merge_distance)
        # Preserve the source winding: normals point into the hollow world.
        bm.normal_update()
        bm.to_mesh(preview_mesh)
    finally:
        bm.free()

    for polygon in preview_mesh.polygons:
        polygon.use_smooth = True
    preview_mesh.update()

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
    preview["swb_is_sphere_preview"] = True
    preview["swb_planet_radius"] = float(collection.get("swb_planet_radius", 1000.0))

    for source in faces:
        source.hide_set(True)
        source.hide_render = True

    return preview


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
        try:
            point_count, changed_count = sync_planet_seams(collection)
            if bool(collection.get("swb_projected", True)):
                build_sphere_preview(collection, context)
            context.view_layer.update()
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Synchronized {point_count} seam points; updated {changed_count} duplicate vertices",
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

        try:
            if self.projected:
                sync_planet_seams(collection)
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

        self.report({"INFO"}, "Display set to " + ("sphere" if self.projected else "flat cube net"))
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
            box.label(text="Sync Seams after sculpting.")
            box.label(text="Sphere rebuilds a welded preview.")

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


def unregister():
    for property_name in ("swbcn_cube_resolution", "swbcn_planet_radius"):
        if hasattr(bpy.types.Scene, property_name):
            delattr(bpy.types.Scene, property_name)

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
