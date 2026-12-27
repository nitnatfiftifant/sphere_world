bl_info = {
    "name": "SphereWorld Water Surface Generator",
    "author": "SphereWorld",
    "version": (0, 1, 1),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SW Water",
    "description": "Generate one water surface mesh from all painted SphereWorld Water Regions",
    "category": "3D View",
}

"""SphereWorld Water Surface Generator 0.1.0

Prototype stage 0.1.1:
- Reads SW_WaterRegionID (INT/FACE) from the evaluated Planet_Surface.
- Extracts every face with Region ID > 0 into one generated mesh object.
- Keeps disconnected regions/islands as disconnected mesh components in that object.
- Converts evaluated planet geometry into SphereWorld Root local space.
- Optionally subdivides and relaxes interior vertices while keeping the patch boundary fixed.
- Applies a small normal offset to reduce z-fighting.
- Does not modify the planet, Surface ID, Scatter, materials, or legacy WaterBody assets.

This is a surface extraction/preview generator, not yet a watertight water volume,
hydrodynamic level solver, or final Godot export pipeline.
"""

import bpy
import bmesh
import json
from collections import Counter
from mathutils import Vector, Matrix


WORLD_ROOT_FLAG = "swp_is_world_root"
PLANET_NAME_KEY = "swp_surface_mesh_name"
PLANET_ROLE_KEY = "swp_geometry_role"
PLANET_ROLE_VALUE = "planet_surface"

REGION_ATTRIBUTE = "SW_WaterRegionID"
GENERATED_FLAG = "sww_generated_water_surface"
GENERATED_OBJECT_NAME = "SW_Generated_Water_Surface"
GENERATED_COLLECTION_NAME = "SW Generated Water"
MATERIAL_NAME = "SW_Water_Region_Surface"
REPORT_TEXT_NAME = "SW_Water_Surface_Generation_Report"


# ---------------------------------------------------------------------------
# SphereWorld lookup (kept compatible with the Water Regions prototype)
# ---------------------------------------------------------------------------

def _is_world_root(obj):
    return obj is not None and bool(obj.get(WORLD_ROOT_FLAG, False))


def _ancestor_world_root(obj):
    visited = set()
    current = obj
    while current is not None and current.name_full not in visited:
        visited.add(current.name_full)
        if _is_world_root(current):
            return current
        current = current.parent
    return None


def _iter_root_collections(root):
    stack = list(getattr(root, "users_collection", ()))
    visited = set()
    while stack:
        collection = stack.pop()
        if collection is None or collection.name_full in visited:
            continue
        visited.add(collection.name_full)
        yield collection
        stack.extend(list(collection.children))


def _objects_in_root_collections(root):
    result = {}
    for collection in _iter_root_collections(root):
        for obj in collection.objects:
            result[obj.name_full] = obj
    return list(result.values())


def _find_world_root(context):
    active = getattr(context, "active_object", None)
    root = _ancestor_world_root(active)
    if root is not None:
        return root

    selected_roots = [
        obj for obj in getattr(context, "selected_objects", ())
        if _is_world_root(obj)
    ]
    if len(selected_roots) == 1:
        return selected_roots[0]

    scene = getattr(context, "scene", None)
    roots = [obj for obj in scene.objects if _is_world_root(obj)] if scene else []
    if active is not None:
        exact = [
            candidate for candidate in roots
            if str(candidate.get(PLANET_NAME_KEY, "")) == active.name
        ]
        if len(exact) == 1:
            return exact[0]

        active_collections = {
            collection.name_full
            for collection in getattr(active, "users_collection", ())
        }
        matches = []
        if active_collections:
            for candidate in roots:
                root_collections = {
                    collection.name_full
                    for collection in _iter_root_collections(candidate)
                }
                if active_collections.intersection(root_collections):
                    matches.append(candidate)
        if len(matches) == 1:
            return matches[0]

    return roots[0] if len(roots) == 1 else None


def _find_planet(root, context):
    if root is None:
        return None

    expected_name = str(root.get(PLANET_NAME_KEY, "")).strip()
    if expected_name:
        candidate = bpy.data.objects.get(expected_name)
        if candidate is not None and candidate.type == "MESH":
            return candidate

    active = getattr(context, "active_object", None)
    if active is not None and active.type == "MESH":
        if active.get(PLANET_ROLE_KEY) == PLANET_ROLE_VALUE:
            return active
        if _ancestor_world_root(active) == root or active.name == expected_name:
            return active

    candidates = {}
    stack = list(root.children)
    visited = set()
    while stack:
        obj = stack.pop()
        if obj.name_full in visited:
            continue
        visited.add(obj.name_full)
        if obj.type == "MESH" and obj.get(PLANET_ROLE_KEY) == PLANET_ROLE_VALUE:
            candidates[obj.name_full] = obj
        stack.extend(obj.children)

    for obj in _objects_in_root_collections(root):
        if obj.type == "MESH" and obj.get(PLANET_ROLE_KEY) == PLANET_ROLE_VALUE:
            candidates[obj.name_full] = obj

    if len(candidates) == 1:
        return next(iter(candidates.values()))
    if len(candidates) > 1:
        raise RuntimeError(
            "Several meshes are marked planet_surface: "
            + ", ".join(sorted(candidates))
        )
    return None


def _resolve_world_and_planet(context):
    root = _find_world_root(context)
    if root is None:
        raise RuntimeError(
            "SphereWorld Root not found. Use the original SphereWorld scene "
            "and select an object inside the world hierarchy."
        )

    planet = _find_planet(root, context)
    if planet is None:
        raise RuntimeError(
            f"Root '{root.name}' has no connected planet mesh. "
            f"Expected object from '{PLANET_NAME_KEY}'."
        )
    if planet.name not in context.view_layer.objects:
        raise RuntimeError(
            f"Planet '{planet.name}' is not in the active View Layer. "
            "Switch to the original editable SphereWorld scene."
        )
    if planet.library is not None or planet.data.library is not None:
        raise RuntimeError(
            f"Planet '{planet.name}' is linked and cannot be used as an editable source."
        )
    return root, planet


# ---------------------------------------------------------------------------
# Geometry extraction and processing
# ---------------------------------------------------------------------------

def _get_region_attribute(mesh):
    attribute = mesh.attributes.get(REGION_ATTRIBUTE)
    if attribute is None:
        raise RuntimeError(
            f"Evaluated planet has no {REGION_ATTRIBUTE} attribute. "
            "Assign at least one face to a Water Region first."
        )
    if attribute.domain != "FACE" or attribute.data_type != "INT":
        raise RuntimeError(
            f"{REGION_ATTRIBUTE} must be INT/FACE, found "
            f"{attribute.data_type}/{attribute.domain}."
        )
    if len(attribute.data) != len(mesh.polygons):
        raise RuntimeError(
            f"Region attribute has {len(attribute.data)} values for "
            f"{len(mesh.polygons)} evaluated polygons. Face mapping is unsafe."
        )
    return attribute


def _extract_region_mesh(context, root, planet, normal_offset):
    depsgraph = context.evaluated_depsgraph_get()
    evaluated_object = planet.evaluated_get(depsgraph)
    evaluated_mesh = None
    try:
        evaluated_mesh = evaluated_object.to_mesh(
            preserve_all_data_layers=True,
            depsgraph=depsgraph,
        )
        if evaluated_mesh is None or not evaluated_mesh.polygons:
            raise RuntimeError("Evaluated planet mesh is empty.")

        region_attribute = _get_region_attribute(evaluated_mesh)
        face_region_ids = [int(item.value) for item in region_attribute.data]
        region_counts = Counter(value for value in face_region_ids if value > 0)
        if not region_counts:
            raise RuntimeError(
                "No evaluated faces have Region ID > 0. Paint one or more regions first."
            )

        root_inverse = root.matrix_world.inverted_safe()
        planet_to_root = root_inverse @ evaluated_object.matrix_world
        normal_matrix = planet_to_root.to_3x3().inverted_safe().transposed()

        source_vertex_to_output = {}
        output_vertices = []
        output_faces = []
        output_face_region_ids = []

        for polygon in evaluated_mesh.polygons:
            region_id = face_region_ids[polygon.index]
            if region_id <= 0:
                continue

            output_face = []
            for source_index in polygon.vertices:
                output_index = source_vertex_to_output.get(source_index)
                if output_index is None:
                    source_vertex = evaluated_mesh.vertices[source_index]
                    position = planet_to_root @ source_vertex.co
                    normal = normal_matrix @ source_vertex.normal
                    if normal.length_squared > 1.0e-12:
                        position += normal.normalized() * normal_offset
                    output_index = len(output_vertices)
                    source_vertex_to_output[source_index] = output_index
                    output_vertices.append(position)
                output_face.append(output_index)

            if len(output_face) >= 3:
                output_faces.append(output_face)
                output_face_region_ids.append(region_id)

        if not output_faces:
            raise RuntimeError("No valid polygon faces were extracted from the marked regions.")

        return output_vertices, output_faces, output_face_region_ids, region_counts, (
            len(evaluated_mesh.vertices), len(evaluated_mesh.polygons)
        )
    finally:
        if evaluated_mesh is not None:
            evaluated_object.to_mesh_clear()


def _relax_mesh(mesh, subdivision_cuts, smooth_iterations, smooth_factor):
    if subdivision_cuts <= 0 and smooth_iterations <= 0:
        return

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if not bm.faces:
            return

        if subdivision_cuts > 0:
            bmesh.ops.subdivide_edges(
                bm,
                edges=list(bm.edges),
                cuts=subdivision_cuts,
                use_grid_fill=True,
            )

        for _ in range(smooth_iterations):
            boundary_vertices = set()
            for edge in bm.edges:
                if len(edge.link_faces) == 1:
                    boundary_vertices.update(edge.verts)

            interior = [vertex for vertex in bm.verts if vertex not in boundary_vertices]
            if not interior:
                break

            bmesh.ops.smooth_vert(
                bm,
                verts=interior,
                factor=smooth_factor,
                use_axis_x=True,
                use_axis_y=True,
                use_axis_z=True,
            )

        bm.normal_update()
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def _ensure_water_material():
    material = bpy.data.materials.get(MATERIAL_NAME)
    if material is None:
        material = bpy.data.materials.new(MATERIAL_NAME)

    material.diffuse_color = (0.035, 0.24, 0.34, 0.78)
    material.use_nodes = True
    nodes = material.node_tree.nodes if material.node_tree else None
    if nodes is not None:
        principled = nodes.get("Principled BSDF")
        if principled is not None:
            base_color = principled.inputs.get("Base Color")
            if base_color is not None:
                base_color.default_value = (0.025, 0.19, 0.28, 1.0)
            alpha = principled.inputs.get("Alpha")
            if alpha is not None:
                alpha.default_value = 0.78
            roughness = principled.inputs.get("Roughness")
            if roughness is not None:
                roughness.default_value = 0.22
    return material


def _get_output_collection(root, scene):
    collection = bpy.data.collections.get(GENERATED_COLLECTION_NAME)
    if collection is None:
        collection = bpy.data.collections.new(GENERATED_COLLECTION_NAME)

    root_collections = list(getattr(root, "users_collection", ()))
    owner = root_collections[0] if root_collections else scene.collection
    if collection.name not in owner.children:
        owner.children.link(collection)
    return collection


def _replace_previous_output(collection):
    for obj in list(collection.objects):
        if bool(obj.get(GENERATED_FLAG, False)):
            bpy.data.objects.remove(obj, do_unlink=True)


def _build_generated_object(
    root,
    collection,
    vertices,
    faces,
    face_region_ids,
    subdivision_cuts,
    smooth_iterations,
    smooth_factor,
):
    mesh = bpy.data.meshes.new("SW_Generated_Water_Surface_Mesh")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()

    region_attribute = mesh.attributes.new(
        name=REGION_ATTRIBUTE,
        type="INT",
        domain="FACE",
    )
    for index, region_id in enumerate(face_region_ids):
        region_attribute.data[index].value = int(region_id)

    _relax_mesh(mesh, subdivision_cuts, smooth_iterations, smooth_factor)

    # Subdivision changes face count. Rebuild the output attribute by nearest
    # source face is intentionally NOT attempted here. The original region IDs
    # are kept only when no subdivision changes the face topology.
    if subdivision_cuts > 0 and mesh.attributes.get(REGION_ATTRIBUTE) is not None:
        mesh.attributes.remove(mesh.attributes.get(REGION_ATTRIBUTE))

    obj = bpy.data.objects.new(GENERATED_OBJECT_NAME, mesh)
    collection.objects.link(obj)
    obj.parent = root
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_basis = Matrix.Identity(4)
    obj[GENERATED_FLAG] = True
    obj["sww_water_source_planet"] = str(root.get(PLANET_NAME_KEY, ""))
    obj["sww_water_region_ids"] = json.dumps(sorted(set(face_region_ids)))
    obj["sww_water_generator_version"] = "0.1.1"

    material = _ensure_water_material()
    mesh.materials.append(material)
    for polygon in mesh.polygons:
        polygon.use_smooth = True

    return obj


def _write_report(root, planet, obj, source_stats, region_counts, settings):
    source_vertices, source_polygons = source_stats
    lines = [
        "SPHEREWORLD WATER SURFACE GENERATION",
        "=" * 44,
        f"World root: {root.name}",
        f"Planet mesh: {planet.name}",
        f"Generated object: {obj.name}",
        "",
        "SOURCE EVALUATED MESH",
        f"Vertices: {source_vertices}",
        f"Polygons: {source_polygons}",
        "",
        "EXTRACTED WATER REGIONS",
        f"Region IDs: {', '.join(str(key) for key in sorted(region_counts))}",
        f"Total extracted faces before processing: {sum(region_counts.values())}",
    ]
    for region_id in sorted(region_counts):
        lines.append(f"  Region {region_id}: {region_counts[region_id]} faces")

    lines.extend([
        "",
        "GENERATION SETTINGS",
        f"Normal offset: {settings['offset']:.4f}",
        f"Subdivision cuts: {settings['subdivision']}",
        f"Relax iterations: {settings['iterations']}",
        f"Relax factor: {settings['factor']:.3f}",
        "",
        "OUTPUT",
        f"Vertices: {len(obj.data.vertices)}",
        f"Polygons: {len(obj.data.polygons)}",
        "",
        "LIMITATIONS",
        "- This is an extracted and optionally relaxed surface patch, not a closed water volume.",
        "- It follows the source planet's broad shape; it does not calculate a physical water level.",
        "- Region boundaries remain pinned during relaxation.",
        "- Disconnected marked areas remain disconnected components in the same mesh object.",
        "- No collision or underwater containment data is generated in this prototype.",
    ])
    report = "\n".join(lines)
    text_block = bpy.data.texts.get(REPORT_TEXT_NAME)
    if text_block is None:
        text_block = bpy.data.texts.new(REPORT_TEXT_NAME)
    else:
        text_block.clear()
    text_block.write(report)
    print("\n" + report + "\n")


# ---------------------------------------------------------------------------
# Operator and UI
# ---------------------------------------------------------------------------

class SWWSG_OT_GenerateSurface(bpy.types.Operator):
    bl_idname = "swwsg.generate_surface"
    bl_label = "Generate Water Surface"
    bl_description = "Extract all marked Water Regions into one generated surface mesh"
    bl_options = {"REGISTER", "UNDO"}

    normal_offset: bpy.props.FloatProperty(
        name="Normal Offset",
        description="Small offset from the planet surface to avoid z-fighting (SphereWorld units)",
        default=0.25,
        min=0.0,
        max=20.0,
        precision=3,
    )
    subdivision_cuts: bpy.props.IntProperty(
        name="Subdivision Cuts",
        description="Subdivide extracted region faces before relaxation; 0 disables subdivision",
        default=1,
        min=0,
        max=2,
    )
    smooth_iterations: bpy.props.IntProperty(
        name="Relax Iterations",
        description="Smooth only interior vertices; region boundary vertices remain fixed",
        default=3,
        min=0,
        max=20,
    )
    smooth_factor: bpy.props.FloatProperty(
        name="Relax Factor",
        default=0.35,
        min=0.0,
        max=1.0,
        precision=2,
    )

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and context.scene is not None

    def execute(self, context):
        try:
            root, planet = _resolve_world_and_planet(context)
            vertices, faces, face_region_ids, region_counts, source_stats = _extract_region_mesh(
                context, root, planet, self.normal_offset
            )

            collection = _get_output_collection(root, context.scene)
            # Build the replacement first. Do not delete the previous generated
            # mesh until extraction and object construction have succeeded.
            new_obj = _build_generated_object(
                root,
                collection,
                vertices,
                faces,
                face_region_ids,
                self.subdivision_cuts,
                self.smooth_iterations,
                self.smooth_factor,
            )

            old_objects = [
                obj for obj in collection.objects
                if obj != new_obj and bool(obj.get(GENERATED_FLAG, False))
            ]
            for old_obj in old_objects:
                bpy.data.objects.remove(old_obj, do_unlink=True)

            _write_report(
                root,
                planet,
                new_obj,
                source_stats,
                region_counts,
                {
                    "offset": self.normal_offset,
                    "subdivision": self.subdivision_cuts,
                    "iterations": self.smooth_iterations,
                    "factor": self.smooth_factor,
                },
            )

            for selected in list(context.selected_objects):
                selected.select_set(False)
            new_obj.select_set(True)
            context.view_layer.objects.active = new_obj

        except Exception as exc:
            self.report({"ERROR"}, f"Water surface generation failed: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            f"Generated '{new_obj.name}' from {sum(region_counts.values())} marked faces "
            f"across {len(region_counts)} region(s).",
        )
        return {"FINISHED"}


class SWWSG_OT_DeleteGenerated(bpy.types.Operator):
    bl_idname = "swwsg.delete_generated"
    bl_label = "Delete Generated Water"
    bl_description = "Delete generated water surface objects without touching the painted regions"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        removed = 0
        for obj in list(bpy.data.objects):
            if bool(obj.get(GENERATED_FLAG, False)):
                bpy.data.objects.remove(obj, do_unlink=True)
                removed += 1
        self.report({"INFO"}, f"Deleted {removed} generated water object(s). Region data was preserved.")
        return {"FINISHED"}


class SWWSG_PT_GeneratorPanel(bpy.types.Panel):
    bl_label = "Water Surface Generator"
    bl_idname = "SWWSG_PT_generator_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SW Water"

    def draw(self, context):
        layout = self.layout
        root = _find_world_root(context)

        box = layout.box()
        if root is None:
            box.label(text="SphereWorld Root not resolved", icon="ERROR")
            box.label(text="Use the original SphereWorld scene.")
            return

        box.label(text=f"World: {root.name}", icon="WORLD")
        try:
            planet = _find_planet(root, context)
        except Exception as exc:
            planet = None
            box.label(text=str(exc), icon="ERROR")

        if planet is None:
            box.label(text="Planet surface is not connected", icon="ERROR")
            return

        box.label(text=f"Planet: {planet.name}", icon="OUTLINER_OB_MESH")
        box.label(text="Reads every face with SW_WaterRegionID > 0.")

        generate = layout.box()
        generate.label(text="Generate one mesh from all marked regions")
        generate.operator(
            "swwsg.generate_surface",
            text="Generate Water Surface",
            icon="MOD_FLUID",
        )
        generate.label(text="Use F9 after clicking to adjust offset / relaxation.")

        cleanup = layout.box()
        cleanup.operator(
            "swwsg.delete_generated",
            text="Delete Generated Water",
            icon="TRASH",
        )
        cleanup.label(text=f"Report: {REPORT_TEXT_NAME}")


CLASSES = (
    SWWSG_OT_GenerateSurface,
    SWWSG_OT_DeleteGenerated,
    SWWSG_PT_GeneratorPanel,
)


def register():
    registered = []
    try:
        for cls in CLASSES:
            bpy.utils.register_class(cls)
            registered.append(cls)
    except Exception:
        for cls in reversed(registered):
            try:
                bpy.utils.unregister_class(cls)
            except Exception:
                pass
        raise
    print(f"[SphereWorld Water Surface Generator] Registered {bl_info['version']}.")


def unregister():
    for cls in reversed(CLASSES):
        registered_cls = getattr(bpy.types, cls.__name__, None)
        if registered_cls is not None:
            try:
                bpy.utils.unregister_class(registered_cls)
            except Exception as exc:
                print(f"[SphereWorld Water Surface Generator] Could not unregister {cls.__name__}: {exc}")


if __name__ == "__main__":
    register()
