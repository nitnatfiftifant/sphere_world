bl_info = {
    "name": "SphereWorld Water",
    "author": "SphereWorld",
    "version": (0, 1, 1),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SW Water",
    "description": "Independent authoring and GLB export for SphereWorld water bodies",
    "category": "3D View",
}

"""SphereWorld Water 0.1.1

Independent Blender authoring for WaterBody / WaterSurface / WaterVolume.
Water is authored in a dedicated Blender Scene. The source SphereWorld is
shown there as a collection instance and is never part of a WaterBody export.

GLB schema 1:
- WaterBody root Empty: sww_water_role="body"
- Mesh children: sww_water_role="surface" or "volume"
- Every node: sww_water_schema and sww_water_body_id
- Export is restricted to the active authoring Scene and selected Body objects.
- Mesh modifiers are evaluated for volume validation and applied during export.
"""

import bpy
import bmesh
import uuid
from bpy.props import StringProperty
from bpy_extras.io_utils import ExportHelper


# -----------------------------------------------------------------------------
# CONSTANTS
# -----------------------------------------------------------------------------

WATER_SCHEMA_VERSION = 1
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
    """Choose the broadest collection that owns the SphereWorld root."""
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
    """Create a collection under this Scene only; never reuse another Scene's collection."""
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


def _get_water_body_root(obj):
    current = obj
    visited = set()
    while current is not None and current.name_full not in visited:
        visited.add(current.name_full)
        if current.get(WATER_ROLE_KEY) == "body":
            return current
        current = current.parent
    return None


def _get_body_root_from_context(context):
    active = context.active_object
    root = _get_water_body_root(active) if active is not None else None
    if root is not None:
        return root
    for obj in context.selected_objects:
        root = _get_water_body_root(obj)
        if root is not None:
            return root
    return None


def _get_body_collection(root):
    if root is None:
        return None
    body_id = str(root.get(WATER_ID_KEY, ""))
    for collection in root.users_collection:
        if str(collection.get(WATER_COLLECTION_ID_KEY, "")) == body_id:
            return collection
    return None


def _ensure_body_parenting(obj, root):
    world_matrix = obj.matrix_world.copy()
    obj.parent = root
    obj.matrix_parent_inverse = root.matrix_world.inverted_safe()
    obj.matrix_world = world_matrix


def _source_mesh_from_context(context, body_root=None):
    active = context.active_object
    if active is not None and active.type == "MESH":
        if body_root is None or _get_water_body_root(active) != body_root:
            return active

    for obj in context.selected_objects:
        if obj.type != "MESH":
            continue
        if body_root is None or _get_water_body_root(obj) != body_root:
            return obj
    return None


def _duplicate_water_mesh(source, body_root, body_collection, role):
    if source is None or source.type != "MESH" or source.data is None:
        raise ValueError("Select a mesh object to add to the WaterBody.")

    duplicate = source.copy()
    duplicate.data = source.data.copy()
    duplicate.animation_data_clear()
    duplicate.name = f"Water{role.title()}_{source.name}"
    body_collection.objects.link(duplicate)

    world_matrix = source.matrix_world.copy()
    duplicate.parent = None
    duplicate.matrix_world = world_matrix
    _ensure_body_parenting(duplicate, body_root)

    duplicate[WATER_ROLE_KEY] = role
    duplicate[WATER_ID_KEY] = str(body_root.get(WATER_ID_KEY, ""))
    duplicate[WATER_SCHEMA_KEY] = WATER_SCHEMA_VERSION
    duplicate["sww_water_source_object"] = source.name

    if role == "volume":
        duplicate.display_type = "WIRE"
        duplicate.show_in_front = True
        duplicate.color = (0.15, 0.55, 1.0, 0.35)
        duplicate["sww_water_volume_closed_manifold"] = True

    return duplicate


# -----------------------------------------------------------------------------
# EVALUATED GEOMETRY VALIDATION
# -----------------------------------------------------------------------------


def _validate_closed_object(obj, depsgraph=None):
    """Validate the evaluated result, including the object's modifier stack."""
    if obj is None or obj.type != "MESH":
        return False, "The volume source must be a mesh object."

    if depsgraph is None:
        depsgraph = bpy.context.evaluated_depsgraph_get()

    evaluated_object = None
    evaluated_mesh = None
    bm = None
    try:
        evaluated_object = obj.evaluated_get(depsgraph)
        evaluated_mesh = evaluated_object.to_mesh(
            preserve_all_data_layers=False,
            depsgraph=depsgraph,
        )
        if evaluated_mesh is None or len(evaluated_mesh.polygons) == 0:
            return False, "The evaluated volume has no faces."

        bm = bmesh.new()
        bm.from_mesh(evaluated_mesh)
        if not bm.faces:
            return False, "The evaluated volume has no faces."

        open_or_nonmanifold = [edge for edge in bm.edges if not edge.is_manifold]
        if open_or_nonmanifold:
            return False, (
                f"The evaluated volume is not closed manifold: {len(open_or_nonmanifold)} "
                "boundary/non-manifold edge(s). Close holes and remove loose edges."
            )

        loose_vertices = [vertex for vertex in bm.verts if not vertex.link_faces]
        if loose_vertices:
            return False, f"The evaluated volume contains {len(loose_vertices)} loose vertex/vertices."

        bm.normal_update()
        signed_volume = bm.calc_volume(signed=True)
        if abs(signed_volume) < 1.0e-8:
            return False, "The evaluated volume encloses no measurable volume. Check its geometry and normals."

        return True, "Evaluated geometry is closed manifold and encloses a measurable volume."
    except Exception as exc:
        return False, f"Could not evaluate volume geometry: {type(exc).__name__}: {exc}"
    finally:
        if bm is not None:
            bm.free()
        if evaluated_object is not None and evaluated_mesh is not None:
            evaluated_object.to_mesh_clear()


def _body_members(root):
    collection = _get_body_collection(root)
    return list(collection.objects) if collection is not None else []


def _count_body_roles(root):
    surfaces = 0
    volumes = 0
    for obj in _body_members(root):
        if obj.type != "MESH":
            continue
        if obj.get(WATER_ROLE_KEY) == "surface":
            surfaces += 1
        elif obj.get(WATER_ROLE_KEY) == "volume":
            volumes += 1
    return surfaces, volumes


def _validate_body(root, depsgraph=None):
    if root is None or root.get(WATER_ROLE_KEY) != "body":
        return False, ["No active WaterBody found."]

    collection = _get_body_collection(root)
    if collection is None:
        return False, ["The WaterBody collection is missing or its ID does not match the root."]

    body_id = str(root.get(WATER_ID_KEY, ""))
    if not body_id:
        return False, ["The WaterBody has no persistent ID."]

    errors = []
    surfaces, _volumes = _count_body_roles(root)
    if surfaces < 1:
        errors.append("WaterBody needs at least one WaterSurface mesh.")

    for obj in collection.objects:
        if obj == root:
            continue
        if str(obj.get(WATER_ID_KEY, "")) != body_id:
            errors.append(f"{obj.name}: WaterBody ID does not match its root.")
        role = obj.get(WATER_ROLE_KEY)
        if role not in {"surface", "volume"}:
            errors.append(f"{obj.name}: unknown WaterBody object role '{role}'.")
            continue
        if obj.type != "MESH":
            errors.append(f"{obj.name}: Water{role.title()} must be a mesh.")
            continue
        if role == "volume":
            valid, message = _validate_closed_object(obj, depsgraph)
            if not valid:
                errors.append(f"{obj.name}: {message}")

    return not errors, errors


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
    bl_description = "Duplicate the active mesh as the first WaterSurface in a new independent WaterBody"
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
        if source.get(WATER_ROLE_KEY) in {"body", "surface", "volume"}:
            self.report({"ERROR"}, "Select a source mesh that is not already part of a WaterBody.")
            return {"CANCELLED"}

        master_collection = _ensure_scene_collection(context.scene, WATER_MASTER_COLLECTION_NAME)
        body_id = uuid.uuid4().hex
        body_name = f"WaterBody_{source.name}"
        body_collection = bpy.data.collections.new(body_name)
        body_collection[WATER_COLLECTION_ID_KEY] = body_id
        master_collection.children.link(body_collection)

        root = bpy.data.objects.new(body_name, None)
        body_collection.objects.link(root)
        root.empty_display_type = "CUBE"
        root.empty_display_size = 0.5
        root[WATER_ROLE_KEY] = "body"
        root[WATER_ID_KEY] = body_id
        root[WATER_SCHEMA_KEY] = WATER_SCHEMA_VERSION
        root["sww_water_name"] = source.name

        try:
            surface = _duplicate_water_mesh(source, root, body_collection, "surface")
        except Exception as exc:
            bpy.data.objects.remove(root, do_unlink=True)
            bpy.data.collections.remove(body_collection)
            self.report({"ERROR"}, f"Could not create WaterSurface: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        _select_objects(context, [root, surface], surface)
        self.report({"INFO"}, f"Created {root.name}. Source mesh '{source.name}' was not modified.")
        return {"FINISHED"}


class SWW_OT_AddWaterSurface(bpy.types.Operator):
    bl_idname = "sww.add_water_surface"
    bl_label = "Add Selected Mesh as WaterSurface"
    bl_description = "Duplicate a selected source mesh into the active WaterBody as another surface section"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _is_water_scene(context.scene) or context.mode != "OBJECT":
            return False
        root = _get_body_root_from_context(context)
        return root is not None and _source_mesh_from_context(context, root) is not None

    def execute(self, context):
        root = _get_body_root_from_context(context)
        source = _source_mesh_from_context(context, root)
        collection = _get_body_collection(root)
        if source is None or collection is None:
            self.report({"ERROR"}, "Select a WaterBody and a separate source mesh.")
            return {"CANCELLED"}
        try:
            surface = _duplicate_water_mesh(source, root, collection, "surface")
        except Exception as exc:
            self.report({"ERROR"}, f"Could not add WaterSurface: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}
        _select_objects(context, [surface], surface)
        self.report({"INFO"}, f"Added {surface.name} to {root.name}.")
        return {"FINISHED"}


class SWW_OT_AddWaterVolume(bpy.types.Operator):
    bl_idname = "sww.add_water_volume"
    bl_label = "Add Selected Mesh as WaterVolume"
    bl_description = "Validate and duplicate a closed evaluated mesh into the active WaterBody as its volume source"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _is_water_scene(context.scene) or context.mode != "OBJECT":
            return False
        root = _get_body_root_from_context(context)
        return root is not None and _source_mesh_from_context(context, root) is not None

    def execute(self, context):
        root = _get_body_root_from_context(context)
        source = _source_mesh_from_context(context, root) if root is not None else None
        if root is None or source is None:
            self.report({"ERROR"}, "Select a WaterBody and a separate mesh to use as its volume.")
            return {"CANCELLED"}

        valid, message = _validate_closed_object(source, context.evaluated_depsgraph_get())
        if not valid:
            self.report({"ERROR"}, message)
            return {"CANCELLED"}

        collection = _get_body_collection(root)
        if collection is None:
            self.report({"ERROR"}, "The WaterBody collection is missing.")
            return {"CANCELLED"}
        try:
            volume = _duplicate_water_mesh(source, root, collection, "volume")
        except Exception as exc:
            self.report({"ERROR"}, f"Could not add WaterVolume: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        _select_objects(context, [volume], volume)
        self.report({"INFO"}, f"Added closed WaterVolume {volume.name}.")
        return {"FINISHED"}


class SWW_OT_SelectWaterBody(bpy.types.Operator):
    bl_idname = "sww.select_water_body"
    bl_label = "Select WaterBody"
    bl_description = "Select the WaterBody root and all of its surface/volume meshes"

    @classmethod
    def poll(cls, context):
        return _is_water_scene(context.scene) and _get_body_root_from_context(context) is not None

    def execute(self, context):
        root = _get_body_root_from_context(context)
        _select_objects(context, _body_members(root), root)
        return {"FINISHED"}


class SWW_OT_ValidateWaterBody(bpy.types.Operator):
    bl_idname = "sww.validate_water_body"
    bl_label = "Validate WaterBody"
    bl_description = "Validate WaterBody roles and evaluated, closed WaterVolume geometry"

    @classmethod
    def poll(cls, context):
        return _is_water_scene(context.scene) and _get_body_root_from_context(context) is not None

    def execute(self, context):
        root = _get_body_root_from_context(context)
        valid, errors = _validate_body(root, context.evaluated_depsgraph_get())
        if valid:
            surfaces, volumes = _count_body_roles(root)
            self.report({"INFO"}, f"Valid WaterBody: {surfaces} surface(s), {volumes} closed volume(s).")
            return {"FINISHED"}
        for message in errors:
            print(f"[SphereWorld Water] {message}")
        self.report({"ERROR"}, f"WaterBody validation failed ({len(errors)} issue(s)). See the system console.")
        return {"CANCELLED"}


class SWW_OT_ExportWaterBody(bpy.types.Operator, ExportHelper):
    bl_idname = "sww.export_water_body"
    bl_label = "Export WaterBody as GLB"
    bl_description = "Export only the active WaterBody from the active authoring Scene, including node extras"
    filename_ext = ".glb"
    filter_glob: StringProperty(default="*.glb", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return _is_water_scene(context.scene) and _get_body_root_from_context(context) is not None

    def invoke(self, context, event):
        root = _get_body_root_from_context(context)
        if root is not None:
            self.filepath = bpy.path.abspath(f"//{root.name}.glb")
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        if not _is_water_scene(context.scene):
            self.report({"ERROR"}, "The active Scene is not a SphereWorld Water authoring Scene.")
            return {"CANCELLED"}

        root = _get_body_root_from_context(context)
        valid, errors = _validate_body(root, context.evaluated_depsgraph_get())
        if not valid:
            for message in errors:
                print(f"[SphereWorld Water] {message}")
            self.report({"ERROR"}, "WaterBody validation failed. Fix it before export.")
            return {"CANCELLED"}

        collection = _get_body_collection(root)
        members = _body_members(root)
        if collection is None or not members:
            self.report({"ERROR"}, "The WaterBody collection is empty or missing.")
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
            _select_objects(context, members, root)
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

        self.report({"INFO"}, f"Exported {root.name} from the active Scene: {filepath}")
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
            box.label(text="Water is authored in a separate Blender scene.")
            box.label(text="The main SphereWorld add-on remains untouched.")
            if _find_world_root(scene) is None:
                box.label(text="No SphereWorld Root in this scene.", icon="ERROR")
                return
            box.operator("sww.open_workspace", text="Open Water Authoring Scene", icon="SCENE_DATA")
            return

        header = layout.box()
        header.label(text="Water Authoring Scene", icon="MOD_FLUID")
        header.label(text="Source world is a linked reference instance.")
        header.operator("sww.return_to_world", text="Return to World Scene", icon="LOOP_BACK")

        root = _get_body_root_from_context(context)
        if root is None:
            create = layout.box()
            create.label(text="1. Create a WaterBody", icon="OUTLINER_COLLECTION")
            create.label(text="Select a mesh representing the water surface.")
            create.label(text="The source object is duplicated, never moved or modified.")
            create.operator("sww.create_water_body", text="Create from Selected Mesh", icon="ADD")
            return

        surfaces, volumes = _count_body_roles(root)
        body = layout.box()
        body.label(text=root.name, icon="OUTLINER_COLLECTION")
        body.label(text=f"Surfaces: {surfaces} | Volumes: {volumes}")
        body.operator("sww.select_water_body", text="Select Body Objects", icon="RESTRICT_SELECT_OFF")

        geometry = layout.box()
        geometry.label(text="2. Geometry", icon="MESH_DATA")
        geometry.label(text="Select an additional source mesh and add it:")
        geometry.operator("sww.add_water_surface", text="Add WaterSurface", icon="ADD")
        geometry.operator("sww.add_water_volume", text="Add WaterVolume (closed mesh)", icon="CUBE")

        export = layout.box()
        export.label(text="3. Validate and Export", icon="EXPORT")
        export.operator("sww.validate_water_body", text="Validate WaterBody", icon="CHECKMARK")
        export.operator("sww.export_water_body", text="Export WaterBody as GLB", icon="EXPORT")
        export.label(text="Only the active WaterBody and active Scene are exported.")


# -----------------------------------------------------------------------------
# REGISTRATION
# -----------------------------------------------------------------------------


CLASSES = (
    SWW_OT_OpenWorkspace,
    SWW_OT_ReturnToWorld,
    SWW_OT_CreateWaterBody,
    SWW_OT_AddWaterSurface,
    SWW_OT_AddWaterVolume,
    SWW_OT_SelectWaterBody,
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
