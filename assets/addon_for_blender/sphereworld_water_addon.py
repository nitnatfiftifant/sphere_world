bl_info = {
    "name": "SphereWorld Water",
    "author": "SphereWorld",
    "version": (0, 2, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SW Water",
    "description": "Single-mesh water body authoring and GLB export for SphereWorld",
    "category": "3D View",
}

"""SphereWorld Water 0.2.0

A WaterBody is authored as ONE closed mesh object.

Material contract:
- SW_Water_Surface: faces rendered as visible water in Godot.
- SW_Water_Volume: all remaining faces; hidden by the Godot runtime renderer,
  but retained for convex volume decomposition.

The body mesh itself carries the schema and body ID as glTF extras.
The source world remains isolated in a dedicated authoring Scene.
"""

import bpy
import bmesh
import uuid
from bpy.props import StringProperty
from bpy_extras.io_utils import ExportHelper


WATER_SCHEMA_VERSION = 2
WATER_SCENE_NAME = "SW Water Authoring"
WATER_MASTER_COLLECTION_NAME = "SW Water Bodies"
WATER_REFERENCE_COLLECTION_NAME = "SW World Reference"
WATER_REFERENCE_OBJECT_NAME = "SW_World_Reference"
WORLD_ROOT_FLAG = "swp_is_world_root"

WATER_ROLE_KEY = "sww_water_role"
WATER_ID_KEY = "sww_water_body_id"
WATER_SCHEMA_KEY = "sww_water_schema"
WATER_SOURCE_SCENE_KEY = "sww_water_source_scene"
WATER_COLLECTION_ID_KEY = "sww_water_collection_body_id"
WATER_MATERIAL_ROLE_KEY = "sww_water_material_role"

SURFACE_MATERIAL_NAME = "SW_Water_Surface"
VOLUME_MATERIAL_NAME = "SW_Water_Volume"
SURFACE_COLOR = (0.055, 0.28, 0.38, 1.0)
VOLUME_COLOR = (0.08, 0.10, 0.12, 1.0)


# -----------------------------------------------------------------------------
# SCENE / COLLECTION HELPERS
# -----------------------------------------------------------------------------


def _is_water_scene(scene):
    return scene is not None and bool(scene.get("sww_water_authoring_scene", False))


def _find_world_root(scene):
    if scene is None:
        return None
    for obj in scene.objects:
        if bool(obj.get(WORLD_ROOT_FLAG, False)):
            return obj
    return None


def _find_reference_collection(root):
    if root is None:
        return None
    collections = list(root.users_collection)
    if not collections:
        return None

    def recursive_object_count(collection, visited=None):
        if visited is None:
            visited = set()
        if collection.name_full in visited:
            return 0
        visited.add(collection.name_full)
        count = len(collection.objects)
        for child in collection.children:
            count += recursive_object_count(child, visited)
        return count

    preferred = [collection for collection in collections if collection.name == "SphereWorld"]
    candidates = preferred if preferred else collections
    return max(candidates, key=recursive_object_count)


def _ensure_scene_collection(scene, name):
    collection = scene.collection.children.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
        scene.collection.children.link(collection)
    return collection


def _ensure_water_scene(source_scene, source_collection):
    water_scene = next(
        (
            candidate
            for candidate in bpy.data.scenes
            if _is_water_scene(candidate)
            and candidate.get(WATER_SOURCE_SCENE_KEY) == source_scene.name
        ),
        None,
    )
    if water_scene is None:
        water_scene = bpy.data.scenes.new(WATER_SCENE_NAME)

    water_scene["sww_water_authoring_scene"] = True
    water_scene[WATER_SOURCE_SCENE_KEY] = source_scene.name

    reference_collection = _ensure_scene_collection(water_scene, WATER_REFERENCE_COLLECTION_NAME)
    _ensure_scene_collection(water_scene, WATER_MASTER_COLLECTION_NAME)

    reference = next(
        (obj for obj in reference_collection.objects if bool(obj.get("sww_water_world_reference", False))),
        None,
    )
    if reference is None:
        reference = bpy.data.objects.new(WATER_REFERENCE_OBJECT_NAME, None)
        reference_collection.objects.link(reference)

    reference.name = WATER_REFERENCE_OBJECT_NAME
    reference.empty_display_type = "PLAIN_AXES"
    reference.empty_display_size = 5.0
    reference.instance_type = "COLLECTION"
    reference.instance_collection = source_collection
    reference.hide_select = True
    reference.hide_render = True
    reference["sww_water_world_reference"] = True
    reference["sww_water_reference_scene"] = source_scene.name
    return water_scene


def _ensure_body_collection(scene, body_id, body_name):
    master = _ensure_scene_collection(scene, WATER_MASTER_COLLECTION_NAME)
    collection = bpy.data.collections.new(body_name)
    collection[WATER_COLLECTION_ID_KEY] = body_id
    master.children.link(collection)
    return collection


def _get_water_body(obj):
    if obj is not None and obj.get(WATER_ROLE_KEY) == "body" and obj.type == "MESH":
        return obj
    return None


def _get_body_from_context(context):
    active = _get_water_body(context.active_object)
    if active is not None:
        return active
    for obj in context.selected_objects:
        body = _get_water_body(obj)
        if body is not None:
            return body
    return None


def _select_objects(context, objects, active=None):
    for obj in list(context.selected_objects):
        obj.select_set(False)
    for obj in objects:
        if obj.name in context.view_layer.objects:
            obj.hide_set(False)
            obj.select_set(True)
    if active is not None and active.name in context.view_layer.objects:
        context.view_layer.objects.active = active


# -----------------------------------------------------------------------------
# MATERIALS / BODY HELPERS
# -----------------------------------------------------------------------------


def _ensure_water_material(name, role, color):
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material.diffuse_color = color
    material[WATER_MATERIAL_ROLE_KEY] = role

    if not material.use_nodes:
        material.use_nodes = True
    if material.node_tree is not None:
        principled = material.node_tree.nodes.get("Principled BSDF")
        if principled is not None:
            base_color = principled.inputs.get("Base Color")
            if base_color is not None:
                base_color.default_value = color
            alpha = principled.inputs.get("Alpha")
            if alpha is not None:
                alpha.default_value = 1.0
    return material


def _ensure_body_material_slots(obj):
    surface_material = _ensure_water_material(
        SURFACE_MATERIAL_NAME, "surface", SURFACE_COLOR
    )
    volume_material = _ensure_water_material(
        VOLUME_MATERIAL_NAME, "volume", VOLUME_COLOR
    )

    obj.data.materials.clear()
    obj.data.materials.append(volume_material)
    obj.data.materials.append(surface_material)
    return 0, 1


def _get_material_index(obj, material_name):
    for index, material in enumerate(obj.data.materials):
        if material is not None and material.name == material_name:
            return index
    return -1


def _get_face_counts(obj):
    surface_index = _get_material_index(obj, SURFACE_MATERIAL_NAME)
    volume_index = _get_material_index(obj, VOLUME_MATERIAL_NAME)
    surface_faces = 0
    volume_faces = 0
    unassigned_faces = 0

    for polygon in obj.data.polygons:
        if polygon.material_index == surface_index and surface_index >= 0:
            surface_faces += 1
        elif polygon.material_index == volume_index and volume_index >= 0:
            volume_faces += 1
        else:
            unassigned_faces += 1
    return surface_faces, volume_faces, unassigned_faces


def _validate_closed_mesh(obj, depsgraph=None):
    """Validate evaluated geometry, including the modifier stack."""
    if obj is None or obj.type != "MESH":
        return False, "WaterBody must be a mesh object."
    if depsgraph is None:
        depsgraph = bpy.context.evaluated_depsgraph_get()

    evaluated_object = None
    evaluated_mesh = None
    bm = None
    try:
        evaluated_object = obj.evaluated_get(depsgraph)
        evaluated_mesh = evaluated_object.to_mesh(
            preserve_all_data_layers=True,
            depsgraph=depsgraph,
        )
        if evaluated_mesh is None or len(evaluated_mesh.polygons) == 0:
            return False, "The evaluated WaterBody has no polygons."

        bm = bmesh.new()
        bm.from_mesh(evaluated_mesh)
        if not bm.faces:
            return False, "The evaluated WaterBody has no faces."

        bad_edges = [edge for edge in bm.edges if not edge.is_manifold]
        if bad_edges:
            return False, (
                f"The WaterBody is not closed manifold: {len(bad_edges)} open/non-manifold "
                "edge(s). Close holes and remove loose edges."
            )

        loose_vertices = [vertex for vertex in bm.verts if not vertex.link_faces]
        if loose_vertices:
            return False, f"The WaterBody contains {len(loose_vertices)} loose vertices."

        bm.normal_update()
        signed_volume = bm.calc_volume(signed=True)
        if abs(signed_volume) < 1.0e-8:
            return False, "The WaterBody encloses no measurable volume. Check geometry and normals."

        return True, "Closed manifold mesh with a measurable enclosed volume."
    except Exception as exc:
        return False, f"Could not evaluate WaterBody: {type(exc).__name__}: {exc}"
    finally:
        if bm is not None:
            bm.free()
        if evaluated_object is not None and evaluated_mesh is not None:
            evaluated_object.to_mesh_clear()


def _validate_water_body(obj, depsgraph=None):
    errors = []
    if _get_water_body(obj) is None:
        return False, ["Select a WaterBody mesh."]

    body_id = str(obj.get(WATER_ID_KEY, ""))
    if not body_id:
        errors.append("WaterBody has no persistent ID.")

    if int(obj.get(WATER_SCHEMA_KEY, 0)) != WATER_SCHEMA_VERSION:
        errors.append("WaterBody schema is outdated. Recreate it with this add-on version.")

    surface_faces, volume_faces, unassigned_faces = _get_face_counts(obj)
    if surface_faces < 1:
        errors.append(f"No faces use {SURFACE_MATERIAL_NAME}. Select the visible water surface faces and assign them.")
    if volume_faces < 1:
        errors.append(f"No faces use {VOLUME_MATERIAL_NAME}. Assign the rest of the closed mesh to the volume material.")
    if unassigned_faces > 0:
        errors.append(f"{unassigned_faces} face(s) do not use either SphereWorld Water material.")

    valid_mesh, mesh_message = _validate_closed_mesh(obj, depsgraph)
    if not valid_mesh:
        errors.append(mesh_message)

    return not errors, errors


def _set_all_faces_material(obj, material_name):
    material_index = _get_material_index(obj, material_name)
    if material_index < 0:
        raise ValueError(f"Material slot '{material_name}' is missing.")
    for polygon in obj.data.polygons:
        polygon.material_index = material_index
    obj.data.update()


# -----------------------------------------------------------------------------
# OPERATORS
# -----------------------------------------------------------------------------


class SWW_OT_OpenWorkspace(bpy.types.Operator):
    bl_idname = "sww.open_workspace"
    bl_label = "Open Water Authoring Scene"
    bl_description = "Create/open an isolated water scene with the source world as a linked reference"

    @classmethod
    def poll(cls, context):
        return context.scene is not None and not _is_water_scene(context.scene) and _find_world_root(context.scene) is not None

    def execute(self, context):
        source_scene = context.scene
        world_root = _find_world_root(source_scene)
        if world_root is None:
            self.report({"ERROR"}, "No SphereWorld Root found in the current scene.")
            return {"CANCELLED"}
        source_collection = _find_reference_collection(world_root)
        if source_collection is None:
            self.report({"ERROR"}, "Could not find a collection containing the SphereWorld Root.")
            return {"CANCELLED"}

        try:
            water_scene = _ensure_water_scene(source_scene, source_collection)
            if context.window is not None:
                context.window.scene = water_scene
        except Exception as exc:
            self.report({"ERROR"}, f"Could not open Water Authoring Scene: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, "Water Authoring Scene is ready. The source world is a non-editable reference instance.")
        return {"FINISHED"}


class SWW_OT_ReturnToWorld(bpy.types.Operator):
    bl_idname = "sww.return_to_world"
    bl_label = "Return to World Scene"
    bl_description = "Switch back to the source SphereWorld scene"

    @classmethod
    def poll(cls, context):
        return _is_water_scene(context.scene)

    def execute(self, context):
        source_name = str(context.scene.get(WATER_SOURCE_SCENE_KEY, ""))
        source_scene = bpy.data.scenes.get(source_name)
        if source_scene is None:
            self.report({"ERROR"}, f"Source scene '{source_name}' no longer exists.")
            return {"CANCELLED"}
        if context.window is not None:
            context.window.scene = source_scene
        return {"FINISHED"}


class SWW_OT_CreateWaterBody(bpy.types.Operator):
    bl_idname = "sww.create_water_body"
    bl_label = "Create WaterBody from Selected Mesh"
    bl_description = "Duplicate the selected source mesh as one closed WaterBody object"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return (
            _is_water_scene(context.scene)
            and context.mode == "OBJECT"
            and context.active_object is not None
            and context.active_object.type == "MESH"
        )

    def execute(self, context):
        source = context.active_object
        if source.get(WATER_ROLE_KEY) == "body":
            self.report({"ERROR"}, "The selected mesh is already a WaterBody.")
            return {"CANCELLED"}

        body_id = uuid.uuid4().hex
        body_name = f"WaterBody_{source.name}"
        body_collection = _ensure_body_collection(context.scene, body_id, body_name)

        body = source.copy()
        body.data = source.data.copy()
        body.animation_data_clear()
        body.name = body_name
        body.parent = None
        body.matrix_world = source.matrix_world.copy()
        body_collection.objects.link(body)

        body[WATER_ROLE_KEY] = "body"
        body[WATER_ID_KEY] = body_id
        body[WATER_SCHEMA_KEY] = WATER_SCHEMA_VERSION
        body["sww_water_source_object"] = source.name
        body["sww_water_material_contract"] = "SW_Water_Surface / SW_Water_Volume"

        _ensure_body_material_slots(body)
        _set_all_faces_material(body, VOLUME_MATERIAL_NAME)

        _select_objects(context, [body], body)
        self.report({"INFO"}, f"Created one-mesh WaterBody '{body.name}'. Source mesh was not modified.")
        return {"FINISHED"}


class SWW_OT_AssignSelectedFacesAsSurface(bpy.types.Operator):
    bl_idname = "sww.assign_selected_faces_as_surface"
    bl_label = "Mark Selected Faces as Water Surface"
    bl_description = "Assign selected Edit Mode faces to the visible water material"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return (
            _is_water_scene(context.scene)
            and context.mode == "EDIT_MESH"
            and _get_water_body(context.active_object) is not None
        )

    def execute(self, context):
        body = _get_water_body(context.active_object)
        if body is None:
            self.report({"ERROR"}, "The active object is not a WaterBody.")
            return {"CANCELLED"}

        try:
            body.update_from_editmode()
            selected_indices = [polygon.index for polygon in body.data.polygons if polygon.select]
            if not selected_indices:
                self.report({"ERROR"}, "No faces are selected. Select the visible water surface faces first.")
                return {"CANCELLED"}

            bpy.ops.object.mode_set(mode="OBJECT")
            surface_index = _get_material_index(body, SURFACE_MATERIAL_NAME)
            if surface_index < 0:
                surface_material = _ensure_water_material(SURFACE_MATERIAL_NAME, "surface", SURFACE_COLOR)
                body.data.materials.append(surface_material)
                surface_index = len(body.data.materials) - 1

            selected_set = set(selected_indices)
            for polygon in body.data.polygons:
                if polygon.index in selected_set:
                    polygon.material_index = surface_index
            body.data.update()
            bpy.ops.object.mode_set(mode="EDIT")
        except Exception as exc:
            if body.mode != "EDIT":
                try:
                    bpy.ops.object.mode_set(mode="EDIT")
                except Exception:
                    pass
            self.report({"ERROR"}, f"Could not assign water surface faces: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"Assigned {len(selected_indices)} face(s) to {SURFACE_MATERIAL_NAME}.")
        return {"FINISHED"}


class SWW_OT_AssignAllFacesAsVolume(bpy.types.Operator):
    bl_idname = "sww.assign_all_faces_as_volume"
    bl_label = "Assign All Other Faces as Hidden Volume"
    bl_description = "Assign the entire mesh to the hidden volume material; re-mark visible surface faces afterwards"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _is_water_scene(context.scene) and context.mode == "OBJECT" and _get_water_body(context.active_object) is not None

    def execute(self, context):
        body = _get_water_body(context.active_object)
        try:
            _set_all_faces_material(body, VOLUME_MATERIAL_NAME)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, "All mesh faces are now assigned to the hidden volume material.")
        return {"FINISHED"}


class SWW_OT_ValidateWaterBody(bpy.types.Operator):
    bl_idname = "sww.validate_water_body"
    bl_label = "Validate WaterBody"
    bl_description = "Validate the one-mesh material split and closed volume topology"

    @classmethod
    def poll(cls, context):
        return _is_water_scene(context.scene) and _get_water_body(context.active_object) is not None

    def execute(self, context):
        body = _get_water_body(context.active_object)
        valid, errors = _validate_water_body(body, context.evaluated_depsgraph_get())
        if valid:
            surface_faces, volume_faces, _unassigned = _get_face_counts(body)
            self.report({"INFO"}, f"Valid WaterBody: {surface_faces} visible surface faces, {volume_faces} hidden volume faces.")
            return {"FINISHED"}

        for message in errors:
            print(f"[SphereWorld Water] {message}")
        self.report({"ERROR"}, f"WaterBody validation failed ({len(errors)} issue(s)). See the system console.")
        return {"CANCELLED"}


class SWW_OT_ExportWaterBody(bpy.types.Operator, ExportHelper):
    bl_idname = "sww.export_water_body"
    bl_label = "Export WaterBody as GLB"
    bl_description = "Export the single closed WaterBody mesh and its material split as a GLB"
    filename_ext = ".glb"
    filter_glob: StringProperty(default="*.glb", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return _is_water_scene(context.scene) and _get_water_body(context.active_object) is not None

    def invoke(self, context, event):
        body = _get_water_body(context.active_object)
        if body is not None:
            self.filepath = bpy.path.abspath(f"//{body.name}.glb")
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        if not _is_water_scene(context.scene):
            self.report({"ERROR"}, "The active Scene is not a SphereWorld Water authoring Scene.")
            return {"CANCELLED"}

        body = _get_water_body(context.active_object)
        valid, errors = _validate_water_body(body, context.evaluated_depsgraph_get())
        if not valid:
            for message in errors:
                print(f"[SphereWorld Water] {message}")
            self.report({"ERROR"}, "WaterBody validation failed. Fix it before export.")
            return {"CANCELLED"}

        gltf_operator = getattr(getattr(bpy.ops, "export_scene", None), "gltf", None)
        if gltf_operator is None:
            self.report({"ERROR"}, "The Blender glTF 2.0 exporter is not enabled.")
            return {"CANCELLED"}

        available = {prop.identifier for prop in gltf_operator.get_rna_type().properties}
        required = {"use_active_scene", "use_selection", "export_format"}
        missing = sorted(required - available)
        if missing:
            self.report({"ERROR"}, "The installed glTF exporter lacks required options: " + ", ".join(missing))
            return {"CANCELLED"}

        filepath = bpy.path.ensure_ext(bpy.path.abspath(self.filepath), ".glb")
        previous_selection = list(context.selected_objects)
        previous_active = context.view_layer.objects.active

        try:
            _select_objects(context, [body], body)
            kwargs = {
                "filepath": filepath,
                "export_format": "GLB",
                "use_selection": True,
                "use_active_scene": True,
            }
            if "export_extras" in available:
                kwargs["export_extras"] = True
            if "export_apply" in available:
                kwargs["export_apply"] = True
            if "export_animations" in available:
                kwargs["export_animations"] = False
            if "export_cameras" in available:
                kwargs["export_cameras"] = False
            if "export_lights" in available:
                kwargs["export_lights"] = False

            result = gltf_operator(**kwargs)
            if "FINISHED" not in result:
                self.report({"ERROR"}, "The glTF exporter did not finish.")
                return {"CANCELLED"}
        except Exception as exc:
            self.report({"ERROR"}, f"GLB export failed: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}
        finally:
            for obj in list(context.selected_objects):
                obj.select_set(False)
            for obj in previous_selection:
                if obj.name in context.view_layer.objects:
                    obj.select_set(True)
            if previous_active is not None and previous_active.name in context.view_layer.objects:
                context.view_layer.objects.active = previous_active

        self.report({"INFO"}, f"Exported one-mesh {body.name}: {filepath}")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# UI
# -----------------------------------------------------------------------------


class SWW_PT_MainPanel(bpy.types.Panel):
    bl_label = "SphereWorld Water"
    bl_idname = "SWW_PT_main_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SW Water"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        if not _is_water_scene(scene):
            box = layout.box()
            box.label(text="Independent Water Authoring", icon="MOD_FLUID")
            box.label(text="One closed mesh per WaterBody.")
            box.label(text="The main SphereWorld add-on remains untouched.")
            if _find_world_root(scene) is None:
                box.label(text="No SphereWorld Root in this scene.", icon="ERROR")
                return
            box.operator("sww.open_workspace", text="Open Water Authoring Scene", icon="SCENE_DATA")
            return

        header = layout.box()
        header.label(text="Water Authoring Scene", icon="MOD_FLUID")
        header.label(text="The source world is a non-editable reference.")
        header.operator("sww.return_to_world", text="Return to World Scene", icon="LOOP_BACK")

        body = _get_body_from_context(context)
        if body is None:
            create = layout.box()
            create.label(text="1. Create a WaterBody", icon="OUTLINER_OB_MESH")
            create.label(text="Select a mesh that already forms a closed water volume.")
            create.label(text="The source object is duplicated, never moved or modified.")
            create.operator("sww.create_water_body", text="Create from Selected Mesh", icon="ADD")
            return

        surface_faces, volume_faces, unassigned_faces = _get_face_counts(body)
        box = layout.box()
        box.label(text=body.name, icon="OUTLINER_OB_MESH")
        box.label(text=f"Visible surface faces: {surface_faces}")
        box.label(text=f"Hidden volume faces: {volume_faces}")
        if unassigned_faces:
            box.label(text=f"Unassigned faces: {unassigned_faces}", icon="ERROR")

        geometry = layout.box()
        geometry.label(text="2. Material assignment", icon="MATERIAL")
        geometry.label(text="In Edit Mode, select only the water surface faces:")
        geometry.operator("sww.assign_selected_faces_as_surface", text="Mark Selected Faces as Water Surface", icon="SHADING_TEXTURE")
        geometry.label(text="This resets all faces to hidden volume:")
        geometry.operator("sww.assign_all_faces_as_volume", text="Assign All Faces as Hidden Volume", icon="MESH_CUBE")

        export = layout.box()
        export.label(text="3. Validate and Export", icon="EXPORT")
        export.operator("sww.validate_water_body", text="Validate WaterBody", icon="CHECKMARK")
        export.operator("sww.export_water_body", text="Export WaterBody as GLB", icon="EXPORT")
        export.label(text="One mesh object; two material roles; one GLB.")


CLASSES = (
    SWW_OT_OpenWorkspace,
    SWW_OT_ReturnToWorld,
    SWW_OT_CreateWaterBody,
    SWW_OT_AssignSelectedFacesAsSurface,
    SWW_OT_AssignAllFacesAsVolume,
    SWW_OT_ValidateWaterBody,
    SWW_OT_ExportWaterBody,
    SWW_PT_MainPanel,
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
    print(f"[SphereWorld Water] Registered version {bl_info['version']}.")


def unregister():
    for cls in reversed(CLASSES):
        registered_cls = getattr(bpy.types, cls.__name__, None)
        if registered_cls is not None:
            try:
                bpy.utils.unregister_class(registered_cls)
            except Exception as exc:
                print(f"[SphereWorld Water] Could not unregister {cls.__name__}: {exc}")


if __name__ == "__main__":
    register()
