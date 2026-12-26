bl_info = {
    "name": "SphereWorld Builder",
    "author": "SphereWorld project",
    "version": (0, 2, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Create editable tangent-space terrain patches projected onto a hollow spherical world",
    "category": "Mesh",
}

"""SphereWorld Builder

MVP coordinate contract:
- Planet center is always world origin (0, 0, 0).
- The world is an inner spherical surface with radius R.
- An anchor is placed at R * N, with local +Z pointing radially outward.
- Patch source vertices use local X/Y as tangent-plane distances and local Z
  as terrain height (positive height points toward the planet center).
- Geometry Nodes maps each source point to the sphere using an exponential map.

The Geometry Nodes modifier input API is version-dependent:
- Blender <= 5.1: modifier[socket_identifier] = value
- Blender >= 5.2: modifier.properties.inputs.<socket_identifier>.value = value
"""

import bpy
from mathutils import Matrix, Vector
from bpy.props import (
    PointerProperty,
    FloatProperty,
    IntProperty,
    BoolProperty,
)


ADDON_VERSION = (0, 2, 0)
NODE_GROUP_NAME = "SWB_SphericalPatch_GN_v2"
MODIFIER_NAME = "SWB Spherical Projection"
COLLECTION_NAME = "SWB_Terrain"


# -----------------------------------------------------------------------------
# Collections and small helpers
# -----------------------------------------------------------------------------


def get_or_create_collection(scene, name):
    collection = bpy.data.collections.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
        scene.collection.children.link(collection)
    elif scene.collection.children.get(collection.name) is None:
        # A collection can exist in the file but not be linked to this scene.
        scene.collection.children.link(collection)
    return collection


def link_to_swb_collection(scene, obj):
    collection = get_or_create_collection(scene, COLLECTION_NAME)
    if collection.objects.get(obj.name) is None:
        collection.objects.link(obj)
    return collection


def deselect_all_and_activate(context, obj):
    for selected in context.selected_objects:
        selected.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def socket_identifier(node_group, socket_name):
    for item in node_group.interface.items_tree:
        if (
            getattr(item, "item_type", None) == "SOCKET"
            and getattr(item, "in_out", None) == "INPUT"
            and item.name == socket_name
        ):
            return item.identifier
    raise KeyError(f"Geometry Nodes input '{socket_name}' was not found")


def set_modifier_input(modifier, node_group, socket_name, value):
    """Set a Geometry Nodes modifier input on Blender 4.5/5.1 and 5.2+."""
    identifier = socket_identifier(node_group, socket_name)

    if bpy.app.version >= (5, 2, 0):
        properties = getattr(modifier, "properties", None)
        inputs = getattr(properties, "inputs", None) if properties else None
        if inputs is None:
            raise RuntimeError(
                "Blender 5.2+ NodesModifier.properties.inputs is unavailable. "
                "Check the Blender version and Geometry Nodes modifier."
            )
        socket_property = getattr(inputs, identifier, None)
        if socket_property is None or not hasattr(socket_property, "value"):
            raise RuntimeError(
                f"Could not access Blender 5.2+ modifier input '{identifier}'"
            )
        socket_property.value = value
    else:
        # This is the supported API on Blender 4.5 LTS and 5.1.
        modifier[identifier] = value

    modifier.id_data.update_tag()
    bpy.context.view_layer.update()


def anchor_rotation(normal):
    """Return a stable right-handed frame whose local +Z is the radial normal."""
    z_axis = normal.normalized()
    candidates = (
        Vector((1.0, 0.0, 0.0)),
        Vector((0.0, 1.0, 0.0)),
        Vector((0.0, 0.0, 1.0)),
    )
    reference_axis = min(candidates, key=lambda axis: abs(axis.dot(z_axis)))
    x_axis = reference_axis - z_axis * reference_axis.dot(z_axis)
    x_axis.normalize()
    y_axis = z_axis.cross(x_axis).normalized()
    # Matrix columns are the world-space local X/Y/Z basis vectors.
    return Matrix((x_axis, y_axis, z_axis)).transposed().to_quaternion()


def find_swb_patch_modifier(obj):
    for modifier in obj.modifiers:
        if (
            modifier.type == "NODES"
            and modifier.node_group is not None
            and modifier.node_group.name == NODE_GROUP_NAME
        ):
            return modifier
    return None


# -----------------------------------------------------------------------------
# Geometry Nodes graph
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


def add_math(nodes, operation, label, location, second_input=None):
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    node.label = label
    node.location = location
    if second_input is not None:
        node.inputs[1].default_value = second_input
    return node


def add_vector_math(nodes, operation, label, location):
    node = nodes.new("ShaderNodeVectorMath")
    node.operation = operation
    node.label = label
    node.location = location
    return node


def create_node_group():
    existing = bpy.data.node_groups.get(NODE_GROUP_NAME)
    if existing is not None:
        return existing

    tree = bpy.data.node_groups.new(NODE_GROUP_NAME, "GeometryNodeTree")
    tree.is_modifier = True

    add_interface_socket(tree, "Geometry", "INPUT", "NodeSocketGeometry")
    add_interface_socket(
        tree,
        "Planet Radius",
        "INPUT",
        "NodeSocketFloat",
        default=1000.0,
        min_value=0.001,
        description="Radius of the inner spherical world. Its center is fixed at world origin.",
    )
    add_interface_socket(
        tree,
        "Use Projection",
        "INPUT",
        "NodeSocketBool",
        default=True,
        description="On: wrap the editable tangent-plane mesh onto the sphere. Off: show the flat source mesh.",
    )
    add_interface_socket(tree, "Geometry", "OUTPUT", "NodeSocketGeometry")

    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    group_in = nodes.new("NodeGroupInput")
    group_in.location = (-1200, 300)
    group_out = nodes.new("NodeGroupOutput")
    group_out.location = (1500, 300)

    # Source point coordinates: X/Y are tangent-plane distances, Z is height.
    position = nodes.new("GeometryNodeInputPosition")
    position.label = "Source point in anchor-local coordinates"
    position.location = (-1200, -180)

    separate = nodes.new("ShaderNodeSeparateXYZ")
    separate.location = (-1000, -180)
    links.new(position.outputs["Position"], separate.inputs["Vector"])

    x_sq = add_math(nodes, "MULTIPLY", "X squared", (-800, 0))
    y_sq = add_math(nodes, "MULTIPLY", "Y squared", (-800, -160))
    links.new(separate.outputs["X"], x_sq.inputs[0])
    links.new(separate.outputs["X"], x_sq.inputs[1])
    links.new(separate.outputs["Y"], y_sq.inputs[0])
    links.new(separate.outputs["Y"], y_sq.inputs[1])

    sum_sq = add_math(nodes, "ADD", "X² + Y²", (-610, -80))
    links.new(x_sq.outputs[0], sum_sq.inputs[0])
    links.new(y_sq.outputs[0], sum_sq.inputs[1])

    rho = add_math(nodes, "SQRT", "Tangent distance rho", (-420, -80))
    links.new(sum_sq.outputs[0], rho.inputs[0])

    theta = add_math(nodes, "DIVIDE", "Angular distance theta = rho / R", (-230, -80))
    links.new(rho.outputs[0], theta.inputs[0])
    links.new(group_in.outputs["Planet Radius"], theta.inputs[1])

    sin_theta = add_math(nodes, "SINE", "sin(theta)", (-30, 80))
    cos_theta = add_math(nodes, "COSINE", "cos(theta)", (-30, -100))
    links.new(theta.outputs[0], sin_theta.inputs[0])
    links.new(theta.outputs[0], cos_theta.inputs[0])

    safe_rho = add_math(
        nodes, "MAXIMUM", "Avoid division by zero", (-230, -360),
        second_input=0.000001,
    )
    links.new(rho.outputs[0], safe_rho.inputs[0])

    sin_over_rho = add_math(nodes, "DIVIDE", "sin(theta) / rho", (170, 80))
    links.new(sin_theta.outputs[0], sin_over_rho.inputs[0])
    links.new(safe_rho.outputs[0], sin_over_rho.inputs[1])

    direction_x = add_math(nodes, "MULTIPLY", "Direction X", (360, 160))
    direction_y = add_math(nodes, "MULTIPLY", "Direction Y", (360, 0))
    links.new(separate.outputs["X"], direction_x.inputs[0])
    links.new(sin_over_rho.outputs[0], direction_x.inputs[1])
    links.new(separate.outputs["Y"], direction_y.inputs[0])
    links.new(sin_over_rho.outputs[0], direction_y.inputs[1])

    direction = nodes.new("ShaderNodeCombineXYZ")
    direction.label = "Unit radial direction in anchor frame"
    direction.location = (560, 80)
    links.new(direction_x.outputs[0], direction.inputs["X"])
    links.new(direction_y.outputs[0], direction.inputs["Y"])
    links.new(cos_theta.outputs[0], direction.inputs["Z"])

    # Radius at this vertex = R - height. Positive source Z points inward.
    radius_minus_height = add_math(
        nodes, "SUBTRACT", "Radial distance = R - height", (360, -240)
    )
    links.new(group_in.outputs["Planet Radius"], radius_minus_height.inputs[0])
    links.new(separate.outputs["Z"], radius_minus_height.inputs[1])

    radial_position = add_vector_math(
        nodes, "SCALE", "Point relative to planet center", (780, 40)
    )
    links.new(direction.outputs["Vector"], radial_position.inputs["Vector"])
    links.new(radius_minus_height.outputs[0], radial_position.inputs["Scale"])

    anchor_origin = nodes.new("ShaderNodeCombineXYZ")
    anchor_origin.label = "Anchor origin in local frame (0, 0, R)"
    anchor_origin.location = (560, -280)
    links.new(group_in.outputs["Planet Radius"], anchor_origin.inputs["Z"])

    relative_position = add_vector_math(
        nodes, "SUBTRACT", "Offset from region anchor", (1000, 20)
    )
    links.new(radial_position.outputs["Vector"], relative_position.inputs[0])
    links.new(anchor_origin.outputs["Vector"], relative_position.inputs[1])

    set_position = nodes.new("GeometryNodeSetPosition")
    set_position.label = "Project source mesh onto inner sphere"
    set_position.location = (1200, 80)
    links.new(group_in.outputs["Geometry"], set_position.inputs["Geometry"])
    links.new(relative_position.outputs["Vector"], set_position.inputs["Position"])

    display_switch = nodes.new("GeometryNodeSwitch")
    display_switch.input_type = "GEOMETRY"
    display_switch.label = "Flat / projected display"
    display_switch.location = (1380, 300)
    links.new(group_in.outputs["Use Projection"], display_switch.inputs["Switch"])
    links.new(group_in.outputs["Geometry"], display_switch.inputs["False"])
    links.new(set_position.outputs["Geometry"], display_switch.inputs["True"])
    links.new(display_switch.outputs["Output"], group_out.inputs["Geometry"])

    return tree


# -----------------------------------------------------------------------------
# Source mesh and anchor creation
# -----------------------------------------------------------------------------


def create_grid_mesh(name, half_size, resolution, offset_x, offset_y):
    """Create a regular quad grid in the anchor's tangent plane."""
    vertices = []
    faces = []
    side = resolution + 1

    for j in range(side):
        y = offset_y - half_size + (2.0 * half_size * j / resolution)
        for i in range(side):
            x = offset_x - half_size + (2.0 * half_size * i / resolution)
            vertices.append((x, y, 0.0))

    for j in range(resolution):
        for i in range(resolution):
            a = j * side + i
            b = a + 1
            d = (j + 1) * side + i
            c = d + 1
            # The face normal points toward local -Z, i.e. toward the sphere interior.
            faces.append((a, d, c, b))

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    return mesh


# -----------------------------------------------------------------------------
# Operators
# -----------------------------------------------------------------------------


class SWB_OT_CreateRegionAnchor(bpy.types.Operator):
    bl_idname = "swb.create_region_anchor"
    bl_label = "Create Region Anchor"
    bl_description = "Create a shared tangent frame at the 3D Cursor direction from world origin"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        scene = context.scene
        radius = float(scene.swb_planet_radius)
        if radius <= 0.001:
            self.report({"ERROR"}, "Planet Radius must be greater than zero")
            return {"CANCELLED"}

        cursor_vector = scene.cursor.location.copy()
        if cursor_vector.length < 1.0e-6:
            # The default 3D Cursor position is the origin; use +Z as a useful default.
            normal = Vector((0.0, 0.0, 1.0))
        else:
            normal = cursor_vector.normalized()

        anchor = bpy.data.objects.new("SWB_RegionAnchor", None)
        link_to_swb_collection(scene, anchor)
        anchor.empty_display_type = "ARROWS"
        anchor.empty_display_size = max(2.0, radius * 0.015)
        anchor.hide_render = True
        anchor.location = normal * radius
        anchor.rotation_mode = "QUATERNION"
        anchor.rotation_quaternion = anchor_rotation(normal)
        anchor["swb_is_anchor"] = True
        anchor["swb_radius"] = radius
        anchor["swb_schema_version"] = 2

        scene.swb_anchor = anchor
        deselect_all_and_activate(context, anchor)
        self.report({"INFO"}, f"Created region anchor at radius {radius:g} from world origin")
        return {"FINISHED"}


class SWB_OT_UpdateAnchorRadius(bpy.types.Operator):
    bl_idname = "swb.update_anchor_radius"
    bl_label = "Update Anchor Radius"
    bl_description = "Move the active region anchor to the current Planet Radius and update its child patches"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        anchor = context.scene.swb_anchor
        return (
            context.mode == "OBJECT"
            and anchor is not None
            and anchor.get("swb_is_anchor", False)
        )

    def execute(self, context):
        scene = context.scene
        anchor = scene.swb_anchor
        radius = float(scene.swb_planet_radius)
        if radius <= 0.001:
            self.report({"ERROR"}, "Planet Radius must be greater than zero")
            return {"CANCELLED"}

        normal = anchor.rotation_quaternion @ Vector((0.0, 0.0, 1.0))
        normal.normalize()
        anchor.location = normal * radius
        anchor["swb_radius"] = radius

        updated = 0
        for child in anchor.children:
            if not child.get("swb_is_patch", False):
                continue
            modifier = find_swb_patch_modifier(child)
            if modifier is None:
                continue
            set_modifier_input(modifier, modifier.node_group, "Planet Radius", radius)
            updated += 1

        anchor.update_tag()
        context.view_layer.update()
        self.report({"INFO"}, f"Updated anchor and {updated} child patch(es) to radius {radius:g}")
        return {"FINISHED"}


class SWB_OT_CreatePatch(bpy.types.Operator):
    bl_idname = "swb.create_patch"
    bl_label = "Create Terrain Patch"
    bl_description = "Create an editable quad patch under the selected region anchor"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        anchor = context.scene.swb_anchor
        return (
            context.mode == "OBJECT"
            and anchor is not None
            and anchor.get("swb_is_anchor", False)
        )

    def execute(self, context):
        scene = context.scene
        anchor = scene.swb_anchor
        radius = float(anchor.get("swb_radius", scene.swb_planet_radius))
        half_size = float(scene.swb_patch_half_size)
        resolution = int(scene.swb_patch_resolution)

        if radius <= 0.001:
            self.report({"ERROR"}, "The region anchor has an invalid radius")
            return {"CANCELLED"}
        if half_size <= 0.0 or resolution < 2:
            self.report({"ERROR"}, "Patch size and resolution must be greater than zero")
            return {"CANCELLED"}

        mesh = create_grid_mesh(
            f"SWB_PatchMesh_{len(bpy.data.meshes):03d}",
            half_size,
            resolution,
            float(scene.swb_offset_x),
            float(scene.swb_offset_y),
        )
        patch = bpy.data.objects.new(f"SWB_TerrainPatch_{len(bpy.data.objects):03d}", mesh)
        link_to_swb_collection(scene, patch)

        # All patches in a region use the exact same anchor frame. Their source
        # mesh coordinates contain the region-local X/Y offsets.
        patch.parent = anchor
        patch.matrix_parent_inverse = Matrix.Identity(4)
        patch.location = (0.0, 0.0, 0.0)
        patch.rotation_mode = "XYZ"
        patch.rotation_euler = (0.0, 0.0, 0.0)
        patch.scale = (1.0, 1.0, 1.0)

        patch["swb_is_patch"] = True
        patch["swb_anchor_name"] = anchor.name
        patch["swb_half_size"] = half_size
        patch["swb_resolution"] = resolution
        patch["swb_offset_x"] = float(scene.swb_offset_x)
        patch["swb_offset_y"] = float(scene.swb_offset_y)
        patch["swb_schema_version"] = 2

        try:
            node_group = create_node_group()
            modifier = patch.modifiers.new(MODIFIER_NAME, "NODES")
            modifier.node_group = node_group
            modifier.show_in_editmode = True
            modifier.show_on_cage = False
            set_modifier_input(modifier, node_group, "Planet Radius", radius)
            set_modifier_input(modifier, node_group, "Use Projection", True)
        except Exception as exc:
            bpy.data.objects.remove(patch, do_unlink=True)
            self.report({"ERROR"}, f"Could not create/configure Geometry Nodes modifier: {exc}")
            return {"CANCELLED"}

        deselect_all_and_activate(context, patch)
        # Convenient default for the next neighboring patch.
        scene.swb_offset_x = 0.0
        scene.swb_offset_y = 0.0
        self.report({"INFO"}, f"Created {resolution} x {resolution} patch under {anchor.name}")
        return {"FINISHED"}


class SWB_OT_SetProjection(bpy.types.Operator):
    bl_idname = "swb.set_projection"
    bl_label = "Set Patch Display"
    bl_options = {"REGISTER", "UNDO"}

    projected: BoolProperty(default=True)

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH" or not obj.get("swb_is_patch", False):
            self.report({"ERROR"}, "Select a SphereWorld terrain patch")
            return {"CANCELLED"}

        modifier = find_swb_patch_modifier(obj)
        if modifier is None:
            self.report({"ERROR"}, "The patch Geometry Nodes modifier is missing")
            return {"CANCELLED"}

        try:
            set_modifier_input(
                modifier,
                modifier.node_group,
                "Use Projection",
                bool(self.projected),
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, "Patch display: " + ("projected" if self.projected else "flat"))
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# Sidebar panel
# -----------------------------------------------------------------------------


class SWB_PT_MainPanel(bpy.types.Panel):
    bl_label = "SphereWorld Builder"
    bl_idname = "SWB_PT_main_panel_v2"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        box = layout.box()
        box.label(text="Planet", icon="SPHERE")
        box.prop(scene, "swb_planet_radius", text="Radius")
        box.label(text="Center is fixed at world origin (0, 0, 0)", icon="INFO")
        box.label(text="Cursor direction defines the region location")
        box.operator("swb.create_region_anchor", icon="EMPTY_AXIS")

        box = layout.box()
        box.label(text="Region Anchor", icon="PIVOT_CURSOR")
        box.prop(scene, "swb_anchor", text="Active Anchor")
        anchor = scene.swb_anchor
        if anchor and anchor.get("swb_is_anchor", False):
            box.label(text=f"Anchor radius: {float(anchor.get('swb_radius', 0.0)):g}")
            box.operator("swb.update_anchor_radius", icon="FILE_REFRESH")

        box = layout.box()
        box.label(text="New Patch", icon="MESH_GRID")
        box.prop(scene, "swb_patch_half_size", text="Half Size")
        box.prop(scene, "swb_patch_resolution", text="Segments / Side")
        row = box.row(align=True)
        row.prop(scene, "swb_offset_x", text="Offset X")
        row.prop(scene, "swb_offset_y", text="Offset Y")
        box.operator("swb.create_patch", icon="ADD")
        box.label(text="Adjacent patches: same anchor, size and resolution.")

        obj = context.active_object
        if obj and obj.type == "MESH" and obj.get("swb_is_patch", False):
            display_box = layout.box()
            display_box.label(text="Selected Patch", icon="GEOMETRY_NODES")
            row = display_box.row(align=True)
            flat_op = row.operator("swb.set_projection", text="Flat")
            flat_op.projected = False
            projected_op = row.operator("swb.set_projection", text="Projected")
            projected_op.projected = True


# -----------------------------------------------------------------------------
# Registration
# -----------------------------------------------------------------------------


CLASSES = (
    SWB_OT_CreateRegionAnchor,
    SWB_OT_UpdateAnchorRadius,
    SWB_OT_CreatePatch,
    SWB_OT_SetProjection,
    SWB_PT_MainPanel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.Scene.swb_planet_radius = FloatProperty(
        name="Planet Radius",
        description="Inner sphere radius; the center is fixed at world origin",
        default=1000.0,
        min=0.001,
        max=1000000.0,
        precision=3,
    )
    bpy.types.Scene.swb_patch_half_size = FloatProperty(
        name="Patch Half Size",
        description="Half the width/height of a square tangent-space patch",
        default=50.0,
        min=0.1,
        max=10000.0,
        precision=3,
    )
    bpy.types.Scene.swb_patch_resolution = IntProperty(
        name="Patch Resolution",
        description="Number of quad segments per side",
        default=64,
        min=2,
        max=512,
    )
    bpy.types.Scene.swb_offset_x = FloatProperty(
        name="Offset X",
        description="Patch center offset in the shared region anchor frame",
        default=0.0,
        precision=3,
    )
    bpy.types.Scene.swb_offset_y = FloatProperty(
        name="Offset Y",
        description="Patch center offset in the shared region anchor frame",
        default=0.0,
        precision=3,
    )
    bpy.types.Scene.swb_anchor = PointerProperty(
        name="Region Anchor",
        description="Shared tangent frame used by patches in this region",
        type=bpy.types.Object,
        poll=lambda self, obj: bool(obj.get("swb_is_anchor", False)),
    )


def unregister():
    for property_name in (
        "swb_anchor",
        "swb_offset_y",
        "swb_offset_x",
        "swb_patch_resolution",
        "swb_patch_half_size",
        "swb_planet_radius",
    ):
        if hasattr(bpy.types.Scene, property_name):
            delattr(bpy.types.Scene, property_name)

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
