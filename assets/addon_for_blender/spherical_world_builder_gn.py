
bl_info = {
    "name": "SphereWorld Planet Builder",
    "author": "SphereWorld",
    "version": (0, 1, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Create a continuous editable cube-sphere planet",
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
)


# ============================================================
# SETTINGS
# ============================================================

def get_settings(context):
    return context.scene.swpb_settings


class SWPB_Settings(bpy.types.PropertyGroup):

    radius: FloatProperty(
        name="Planet Radius",
        description="Planet radius in Blender units",
        default=1000.0,
        min=0.1,
        max=1000000.0,
        precision=2,
    )

    resolution: IntProperty(
        name="Segments Per Side",
        description="Number of subdivisions along each cube face edge",
        default=128,
        min=2,
        max=2048,
    )

    spherified: BoolProperty(
        name="Uniform Distribution",
        description="Use a spherified cube mapping for more even vertex distribution",
        default=True,
    )

    inward_normals: BoolProperty(
        name="Inward Normals",
        description="Orient surface normals toward the planet center",
        default=True,
    )


# ============================================================
# CUBE TO SPHERE
# ============================================================

def cube_to_sphere(x, y, z, uniform=True):

    if not uniform:
        length = math.sqrt(x*x + y*y + z*z)

        if length == 0.0:
            return Vector((0.0, 0.0, 0.0))

        return Vector((x / length, y / length, z / length))

    # Spherified cube mapping.
    # This gives a more even vertex distribution than
    # simply normalizing the cube coordinates.

    x2 = x * x
    y2 = y * y
    z2 = z * z

    sx = x * math.sqrt(
        max(0.0, 1.0 - y2 / 2.0 - z2 / 2.0 + y2 * z2 / 3.0)
    )

    sy = y * math.sqrt(
        max(0.0, 1.0 - z2 / 2.0 - x2 / 2.0 + z2 * x2 / 3.0)
    )

    sz = z * math.sqrt(
        max(0.0, 1.0 - x2 / 2.0 - y2 / 2.0 + x2 * y2 / 3.0)
    )

    result = Vector((sx, sy, sz))

    if result.length > 0.0:
        result.normalize()

    return result


# ============================================================
# MESH GENERATION
# ============================================================

def generate_planet_mesh(radius, resolution, uniform=True):

    vertices = []
    faces = []

    # Integer cube coordinates are used as unique vertex keys.
    # This prevents duplicated vertices along cube-face borders.

    vertex_lookup = {}

    def get_vertex(ix, iy, iz):

        key = (ix, iy, iz)

        if key in vertex_lookup:
            return vertex_lookup[key]

        n = float(resolution)

        x = ix / n
        y = iy / n
        z = iz / n

        direction = cube_to_sphere(x, y, z, uniform)

        position = direction * radius

        index = len(vertices)

        vertices.append((
            position.x,
            position.y,
            position.z,
        ))

        vertex_lookup[key] = index

        return index

    # Six cube faces.
    #
    # Each face is described by:
    # axis, sign, first tangent axis, second tangent axis.
    #
    # Winding is corrected after generation using BMesh.

    cube_faces = [
        (0, -1, 1, 2),
        (0,  1, 1, 2),

        (1, -1, 0, 2),
        (1,  1, 0, 2),

        (2, -1, 0, 1),
        (2,  1, 0, 1),
    ]

    for fixed_axis, sign, u_axis, v_axis in cube_faces:

        grid = []

        for j in range(resolution + 1):

            row = []

            for i in range(resolution + 1):

                # Integer coordinates from -resolution to +resolution.

                u = -resolution + 2 * i
                v = -resolution + 2 * j

                coords = [0, 0, 0]

                coords[fixed_axis] = sign * resolution
                coords[u_axis] = u
                coords[v_axis] = v

                index = get_vertex(
                    coords[0],
                    coords[1],
                    coords[2],
                )

                row.append(index)

            grid.append(row)

        # Generate quad faces.

        for j in range(resolution):
            for i in range(resolution):

                a = grid[j][i]
                b = grid[j][i + 1]
                c = grid[j + 1][i + 1]
                d = grid[j + 1][i]

                faces.append((a, b, c, d))

    # Create Blender mesh.

    mesh = bpy.data.meshes.new("SphereWorld_PlanetMesh")

    mesh.from_pydata(vertices, [], faces)
    mesh.update()

    # Correct face orientation.
    # First recalculate normals consistently.
    # Then optionally reverse them for the inner surface.

    bm = bmesh.new()
    bm.from_mesh(mesh)

    bmesh.ops.recalc_face_normals(
        bm,
        faces=bm.faces,
    )

    if get_settings(bpy.context).inward_normals:
        bmesh.ops.reverse_faces(
            bm,
            faces=bm.faces,
        )

    bm.to_mesh(mesh)
    bm.free()

    mesh.update()

    return mesh


# ============================================================
# CREATE PLANET OPERATOR
# ============================================================

class SWPB_OT_CreatePlanet(bpy.types.Operator):

    bl_idname = "swpb.create_planet"
    bl_label = "Create Planet"
    bl_description = "Generate a complete editable spherical planet"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):

        settings = get_settings(context)

        radius = settings.radius
        resolution = settings.resolution
        uniform = settings.spherified

        if radius <= 0.0:
            self.report(
                {"ERROR"},
                "Planet radius must be greater than zero",
            )
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            "Generating planet mesh...",
        )

        try:
            mesh = generate_planet_mesh(
                radius,
                resolution,
                uniform,
            )

        except Exception as exc:

            self.report(
                {"ERROR"},
                f"Planet generation failed: {exc}",
            )

            return {"CANCELLED"}

        obj = bpy.data.objects.new(
            "SphereWorld_Planet",
            mesh,
        )

        context.scene.collection.objects.link(obj)

        # The planet origin is always at world origin.

        obj.location = (0.0, 0.0, 0.0)
        obj.rotation_euler = (0.0, 0.0, 0.0)
        obj.scale = (1.0, 1.0, 1.0)

        obj["swpb_planet"] = True
        obj["swpb_radius"] = radius
        obj["swpb_resolution"] = resolution
        obj["swpb_uniform"] = uniform

        # Select newly created planet.

        bpy.ops.object.select_all(action="DESELECT")

        obj.select_set(True)
        context.view_layer.objects.active = obj

        vertex_count = len(mesh.vertices)
        face_count = len(mesh.polygons)

        self.report(
            {"INFO"},
            f"Created planet: {vertex_count:,} vertices, "
            f"{face_count:,} faces",
        )

        return {"FINISHED"}


# ============================================================
# PANEL
# ============================================================

class SWPB_PT_MainPanel(bpy.types.Panel):

    bl_label = "Planet Builder"
    bl_idname = "SWPB_PT_main_panel"

    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):

        layout = self.layout
        settings = get_settings(context)

        box = layout.box()

        box.label(
            text="Planet Settings",
            icon="SPHERE",
        )

        box.prop(
            settings,
            "radius",
        )

        box.prop(
            settings,
            "resolution",
        )

        box.separator()

        box.prop(
            settings,
            "spherified",
        )

        box.prop(
            settings,
            "inward_normals",
        )

        box.separator()

        estimated_faces = 6 * settings.resolution ** 2

        box.label(
            text=f"Estimated Quads: {estimated_faces:,}",
            icon="MESH_GRID",
        )

        box.operator(
            "swpb.create_planet",
            text="Generate Planet",
            icon="ADD",
        )

        obj = context.active_object

        if obj and obj.get("swpb_planet", False):

            info = layout.box()

            info.label(
                text="Active Planet",
                icon="OBJECT_DATA",
            )

            info.label(
                text=f"Radius: {obj.get('swpb_radius', 0):g}"
            )

            info.label(
                text=f"Resolution: {obj.get('swpb_resolution', 0)}"
            )

            info.label(
                text=f"Vertices: {len(obj.data.vertices):,}"
            )

            info.label(
                text=f"Faces: {len(obj.data.polygons):,}"
            )


# ============================================================
# REGISTER
# ============================================================

CLASSES = (
    SWPB_Settings,
    SWPB_OT_CreatePlanet,
    SWPB_PT_MainPanel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    if not bpy.app.timers.is_registered(auto_commit_timer):
        bpy.app.timers.register(
            auto_commit_timer,
            first_interval=1.0,
            persistent=True
        )

def unregister():
    if bpy.app.timers.is_registered(auto_commit_timer):
        bpy.app.timers.unregister(auto_commit_timer)

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
