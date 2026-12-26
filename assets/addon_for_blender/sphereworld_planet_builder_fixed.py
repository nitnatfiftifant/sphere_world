bl_info = {
    "name": "SphereWorld Planet Builder",
    "author": "SphereWorld",
    "version": (0, 1, 1),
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
    PointerProperty,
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
        length = math.sqrt(x * x + y * y + z * z)
        if length == 0.0:
            return Vector((0.0, 0.0, 0.0))
        return Vector((x / length, y / length, z / length))

    # Spherified cube mapping.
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
    if result.length_squared > 0.0:
        result.normalize()

    return result


# ============================================================
# MESH GENERATION
# ============================================================


def generate_planet_mesh(radius, resolution, uniform=True, inward_normals=True):
    """Build a closed cube-sphere mesh with shared vertices along cube edges."""

    vertices = []
    faces = []
    vertex_lookup = {}

    def get_vertex(ix, iy, iz):
        key = (ix, iy, iz)
        existing = vertex_lookup.get(key)
        if existing is not None:
            return existing

        inv_n = 1.0 / float(resolution)
        x = ix * inv_n
        y = iy * inv_n
        z = iz * inv_n

        direction = cube_to_sphere(x, y, z, uniform)
        position = direction * radius

        index = len(vertices)
        vertices.append((position.x, position.y, position.z))
        vertex_lookup[key] = index
        return index

    # Each entry: fixed axis, fixed sign, U axis, V axis.
    cube_faces = (
        (0, -1, 1, 2),
        (0,  1, 1, 2),
        (1, -1, 0, 2),
        (1,  1, 0, 2),
        (2, -1, 0, 1),
        (2,  1, 0, 1),
    )

    for fixed_axis, sign, u_axis, v_axis in cube_faces:
        grid = []

        for j in range(resolution + 1):
            row = []

            for i in range(resolution + 1):
                u = -resolution + 2 * i
                v = -resolution + 2 * j

                coords = [0, 0, 0]
                coords[fixed_axis] = sign * resolution
                coords[u_axis] = u
                coords[v_axis] = v

                row.append(get_vertex(coords[0], coords[1], coords[2]))

            grid.append(row)

        for j in range(resolution):
            for i in range(resolution):
                a = grid[j][i]
                b = grid[j][i + 1]
                c = grid[j + 1][i + 1]
                d = grid[j + 1][i]
                faces.append((a, b, c, d))

    mesh = bpy.data.meshes.new("SphereWorld_PlanetMesh")

    try:
        mesh.from_pydata(vertices, [], faces)
        mesh.update()

        # Recalculate a consistent orientation for the closed surface.
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))

            if inward_normals:
                bmesh.ops.reverse_faces(bm, faces=list(bm.faces))

            bm.to_mesh(mesh)
        finally:
            bm.free()

        mesh.update()
        return mesh

    except Exception:
        # Avoid leaving an unused mesh datablock if generation fails.
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise


# ============================================================
# CREATE PLANET OPERATOR
# ============================================================


class SWPB_OT_CreatePlanet(bpy.types.Operator):
    bl_idname = "swpb.create_planet"
    bl_label = "Create Planet"
    bl_description = "Generate a complete editable spherical planet"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and context.scene is not None

    def execute(self, context):
        settings = get_settings(context)

        radius = settings.radius
        resolution = settings.resolution
        uniform = settings.spherified
        inward_normals = settings.inward_normals

        if radius <= 0.0:
            self.report({"ERROR"}, "Planet radius must be greater than zero")
            return {"CANCELLED"}

        try:
            mesh = generate_planet_mesh(
                radius=radius,
                resolution=resolution,
                uniform=uniform,
                inward_normals=inward_normals,
            )
        except Exception as exc:
            self.report({"ERROR"}, f"Planet generation failed: {exc}")
            return {"CANCELLED"}

        obj = bpy.data.objects.new("SphereWorld_Planet", mesh)

        try:
            context.scene.collection.objects.link(obj)

            obj.location = (0.0, 0.0, 0.0)
            obj.rotation_euler = (0.0, 0.0, 0.0)
            obj.scale = (1.0, 1.0, 1.0)

            obj["swpb_planet"] = True
            obj["swpb_radius"] = radius
            obj["swpb_resolution"] = resolution
            obj["swpb_uniform"] = uniform
            obj["swpb_inward_normals"] = inward_normals

            # Select the new object without relying on bpy.ops.object.select_all.
            for selected in context.selected_objects:
                selected.select_set(False)

            obj.select_set(True)
            context.view_layer.objects.active = obj

        except Exception as exc:
            # Clean up the object and mesh if linking/selection fails.
            if obj.name in bpy.data.objects:
                bpy.data.objects.remove(obj, do_unlink=True)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
            self.report({"ERROR"}, f"Could not add planet to scene: {exc}")
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            f"Created planet: {len(mesh.vertices):,} vertices, "
            f"{len(mesh.polygons):,} faces",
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
        box.label(text="Planet Settings")
        box.prop(settings, "radius")
        box.prop(settings, "resolution")
        box.separator()
        box.prop(settings, "spherified")
        box.prop(settings, "inward_normals")
        box.separator()

        estimated_faces = 6 * settings.resolution ** 2
        box.label(text=f"Estimated Quads: {estimated_faces:,}")
        box.operator("swpb.create_planet", text="Generate Planet", icon="ADD")

        obj = context.active_object
        if obj and obj.type == "MESH" and obj.get("swpb_planet", False):
            info = layout.box()
            info.label(text="Active Planet")
            info.label(text=f"Radius: {obj.get('swpb_radius', 0):g}")
            info.label(text=f"Resolution: {obj.get('swpb_resolution', 0)}")
            info.label(text=f"Vertices: {len(obj.data.vertices):,}")
            info.label(text=f"Faces: {len(obj.data.polygons):,}")


# ============================================================
# REGISTER
# ============================================================


CLASSES = (
    SWPB_Settings,
    SWPB_OT_CreatePlanet,
    SWPB_PT_MainPanel,
)


def register():
    # Register classes and scene settings only. Do not inspect bpy.data here:
    # Blender may provide restricted data during add-on installation.
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.Scene.swpb_settings = PointerProperty(type=SWPB_Settings)


def unregister():
    # Remove the Scene property before unregistering its PropertyGroup type.
    if hasattr(bpy.types.Scene, "swpb_settings"):
        del bpy.types.Scene.swpb_settings

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
