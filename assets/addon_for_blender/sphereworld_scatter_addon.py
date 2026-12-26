bl_info = {
    "name": "SphereWorld Scatter Tools",
    "author": "SphereWorld",
    "version": (0, 1, 5),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Independent face-level Scatter tags; export is coordinated by the main SphereWorld add-on",
    "category": "3D View",
}

import colorsys
import bmesh
import bpy

from bpy.props import (
    CollectionProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)


# -----------------------------------------------------------------------------
# DATA CONTRACT
# -----------------------------------------------------------------------------

WORLD_ROOT_FLAG = "swp_is_world_root"
SCATTER_TAG_COUNT = 64
SCATTER_WORD_COUNT = 4
SCATTER_WORD_BITS = 16
SCATTER_WORD_MAX = 65535
SCATTER_WORD_ATTRIBUTE_NAMES = tuple(
    f"SW_ScatterMask{index}" for index in range(SCATTER_WORD_COUNT)
)
SCATTER_PREVIEW_ATTRIBUTE = "SW_ScatterPreview"


# -----------------------------------------------------------------------------
# WORLD / MESH HELPERS
# -----------------------------------------------------------------------------


def _iter_collection_objects(collection):
    """Yield objects linked to a collection and all of its child collections."""
    stack = [collection]
    visited_collections = set()
    visited_objects = set()

    while stack:
        current_collection = stack.pop()
        if current_collection is None:
            continue

        collection_key = current_collection.name_full
        if collection_key in visited_collections:
            continue
        visited_collections.add(collection_key)

        for obj in current_collection.objects:
            object_key = obj.name_full
            if object_key in visited_objects:
                continue
            visited_objects.add(object_key)
            yield obj

        stack.extend(list(current_collection.children))


def _scene_world_roots(scene=None):
    scene = scene or bpy.context.scene
    if scene is None:
        return []
    return [
        obj for obj in scene.objects
        if bool(obj.get(WORLD_ROOT_FLAG, False))
    ]


def _find_world_root_from_object(obj, scene=None):
    """Find the owning world by parent, collection membership, or sole-root fallback.

    Parent links and collection membership are the precise ownership signals.
    Some authoring scenes, however, keep the world root Empty in a dedicated
    collection while the actual geometry lives in other scene collections.
    When a scene contains exactly one SphereWorld root, unparented mesh objects
    in that scene are unambiguous enough to associate with that world.
    """
    current = obj
    visited = set()
    while current is not None and current.name_full not in visited:
        visited.add(current.name_full)
        if bool(current.get(WORLD_ROOT_FLAG, False)):
            return current
        current = current.parent

    if obj is None:
        return None

    scene = scene or bpy.context.scene
    roots = _scene_world_roots(scene)
    collection_roots = []
    object_collections = list(getattr(obj, "users_collection", ()))

    if object_collections:
        for candidate_root in roots:
            belongs_to_root = False
            for root_collection in _iter_root_collections(candidate_root):
                if root_collection in object_collections:
                    belongs_to_root = True
                    break
                if any(
                    member is obj
                    for member in _iter_collection_objects(root_collection)
                ):
                    belongs_to_root = True
                    break

            if belongs_to_root:
                collection_roots.append(candidate_root)

    if len(collection_roots) == 1:
        return collection_roots[0]

    # A single SphereWorld root is a practical fallback for projects where
    # world meshes and the root Empty were organized into separate collections.
    # With multiple roots we deliberately do not guess.
    if len(roots) == 1:
        return roots[0]

    return None


def _find_world_root_for_object_context(obj, context):
    """Resolve an object's world, also honoring an explicitly selected root.

    This is needed when several SphereWorld roots exist and the selected mesh is
    intentionally not parented or collection-linked to one of them.
    """
    root = _find_world_root_from_object(obj, context.scene) if obj is not None else None
    if root is not None:
        return root

    selected_roots = [
        candidate for candidate in getattr(context, "selected_objects", ())
        if bool(candidate.get(WORLD_ROOT_FLAG, False))
    ]
    return selected_roots[0] if len(selected_roots) == 1 else None


def _find_world_root(context):
    active = context.active_object
    root = _find_world_root_for_object_context(active, context) if active else None
    if root is not None:
        return root

    for selected in getattr(context, "selected_objects", []):
        root = _find_world_root_from_object(selected, context.scene)
        if root is not None:
            return root

    roots = _scene_world_roots(context.scene)
    return roots[0] if len(roots) == 1 else None


def _ensure_tag_library(settings):
    while len(settings.tags) < SCATTER_TAG_COUNT:
        index = len(settings.tags)
        hue = (index * 0.618033988749895) % 1.0
        color = colorsys.hsv_to_rgb(hue, 0.58, 0.92)
        entry = settings.tags.add()
        entry.name = f"Scatter {index:02d}"
        entry.color = (color[0], color[1], color[2], 1.0)
    return settings.tags


def _ensure_mesh_int_attribute(mesh, name, domain, default_value=0):
    expected = len(mesh.polygons) if domain == "FACE" else len(mesh.vertices)
    attr = mesh.attributes.get(name)
    if attr is not None and (
        attr.domain != domain
        or attr.data_type != "INT"
        or len(attr.data) != expected
    ):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type="INT", domain=domain)
        for item in attr.data:
            item.value = int(default_value)
    return attr


def _ensure_color_attribute(mesh, name, domain, default_color):
    expected = len(mesh.loops) if domain == "CORNER" else len(mesh.vertices)
    attr = mesh.color_attributes.get(name)
    if attr is not None and (
        attr.domain != domain
        or attr.data_type != "FLOAT_COLOR"
        or len(attr.data) != expected
    ):
        mesh.color_attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.color_attributes.new(name=name, type="FLOAT_COLOR", domain=domain)
        for item in attr.data:
            item.color = default_color
    return attr


def _set_active_color_attribute(mesh, name):
    attr = mesh.color_attributes.get(name)
    if attr is None:
        return
    try:
        mesh.color_attributes.active_color = attr
    except Exception:
        try:
            mesh.color_attributes.active_color_index = list(mesh.color_attributes).index(attr)
        except Exception:
            pass


def _enable_vertex_color_view(context):
    screen = getattr(context, "screen", None)
    if screen is None:
        return
    for area in screen.areas:
        if area.type != "VIEW_3D":
            continue
        for space in area.spaces:
            if space.type == "VIEW_3D":
                shading = space.shading
                shading.color_type = "VERTEX"
                shading.light = "FLAT"


def _selected_faces_for_tagging(bm, context):
    """Return faces represented by the current Edit Mode selection."""
    try:
        vertex_mode, edge_mode, face_mode = context.tool_settings.mesh_select_mode
    except Exception:
        vertex_mode, edge_mode, face_mode = (False, False, True)

    if face_mode:
        return [face for face in bm.faces if face.select]
    if edge_mode:
        # In Edge Select, a face is selected for tagging when all of its edges
        # are selected. This avoids tagging a face merely because one border
        # edge happens to be selected.
        return [face for face in bm.faces if face.edges and all(edge.select for edge in face.edges)]
    if vertex_mode:
        # In Vertex Select, require all face vertices to be selected.
        return [face for face in bm.faces if face.verts and all(vertex.select for vertex in face.verts)]
    return [face for face in bm.faces if face.select]


def _edit_face_masks(obj, context, operation, tag_index=None):
    """Write Scatter masks through Mesh.attributes while preserving Edit selection.

    Blender 5.x keeps live Edit Mode selection in BMesh. We therefore capture
    selected face indices from bmesh.from_edit_mesh first, then switch to Object
    Mode and write the FACE/INT attributes through the stable Mesh.attributes
    API. This avoids relying on legacy BMesh custom-data layers being exposed
    identically by every Blender version.
    """
    was_edit_mode = getattr(obj, "mode", "OBJECT") == "EDIT"

    if was_edit_mode:
        edit_bm = bmesh.from_edit_mesh(obj.data)
        edit_bm.faces.ensure_lookup_table()
        edit_bm.faces.index_update()
        selected_indices = [
            face.index for face in _selected_faces_for_tagging(edit_bm, context)
        ]
        if not selected_indices:
            return 0
        # Attribute writes are performed in Object Mode, but the selected face
        # indices are captured before leaving Edit Mode.
        bpy.ops.object.mode_set(mode="OBJECT")
    else:
        selected_indices = list(range(len(obj.data.polygons)))

    try:
        mesh = obj.data
        attributes = [
            _ensure_mesh_int_attribute(mesh, name, "FACE", 0)
            for name in SCATTER_WORD_ATTRIBUTE_NAMES
        ]
        word_index = int(tag_index) // SCATTER_WORD_BITS if tag_index is not None else -1
        bit_value = 1 << (int(tag_index) % SCATTER_WORD_BITS) if tag_index is not None else 0
        changed = 0

        for polygon_index in selected_indices:
            if polygon_index < 0 or polygon_index >= len(mesh.polygons):
                continue
            if operation == "CLEAR_ALL":
                for attribute in attributes:
                    attribute.data[polygon_index].value = 0
            else:
                current = int(attributes[word_index].data[polygon_index].value) & SCATTER_WORD_MAX
                if operation == "ADD":
                    updated = current | bit_value
                elif operation == "REMOVE":
                    updated = current & (~bit_value & SCATTER_WORD_MAX)
                else:
                    raise ValueError(f"Unsupported Scatter operation: {operation}")
                attributes[word_index].data[polygon_index].value = updated
            changed += 1

        mesh.update()
        return changed
    finally:
        if was_edit_mode:
            bpy.ops.object.mode_set(mode="EDIT")


def _preview_active_tag(obj, tag_index, tag_color):
    """Refresh the corner-colour preview safely, including from Edit Mode."""
    was_edit_mode = getattr(obj, "mode", "OBJECT") == "EDIT"
    if was_edit_mode:
        bpy.ops.object.mode_set(mode="OBJECT")

    try:
        mesh = obj.data
        words = [
            _ensure_mesh_int_attribute(mesh, name, "FACE", 0)
            for name in SCATTER_WORD_ATTRIBUTE_NAMES
        ]
        preview = _ensure_color_attribute(
            mesh, SCATTER_PREVIEW_ATTRIBUTE, "CORNER", (0.025, 0.025, 0.025, 1.0)
        )

        word_index = int(tag_index) // SCATTER_WORD_BITS
        bit_value = 1 << (int(tag_index) % SCATTER_WORD_BITS)
        visible_color = tuple(float(value) for value in tag_color)
        hidden_color = (0.025, 0.025, 0.025, 1.0)

        for polygon in mesh.polygons:
            word = int(words[word_index].data[polygon.index].value) & SCATTER_WORD_MAX
            color = visible_color if (word & bit_value) != 0 else hidden_color
            for loop_index in polygon.loop_indices:
                preview.data[loop_index].color = color

        _set_active_color_attribute(mesh, SCATTER_PREVIEW_ATTRIBUTE)
        mesh.update()
    finally:
        if was_edit_mode:
            bpy.ops.object.mode_set(mode="EDIT")


def _selected_or_all_faces(bm, was_edit_mode):
    return [face for face in bm.faces if face.select] if was_edit_mode else list(bm.faces)


# -----------------------------------------------------------------------------
# PROPERTY GROUPS / UI LIST
# -----------------------------------------------------------------------------


class SWP_ScatterTagEntry(bpy.types.PropertyGroup):
    name: StringProperty(name="Name", default="Scatter Tag")
    color: FloatVectorProperty(
        name="Preview Colour",
        subtype="COLOR",
        size=4,
        min=0.0,
        max=1.0,
        default=(0.5, 0.7, 0.35, 1.0),
    )


class SWP_ScatterSettings(bpy.types.PropertyGroup):
    tags: CollectionProperty(type=SWP_ScatterTagEntry)
    active_tag_index: IntProperty(name="Active Scatter Tag", default=0, min=0, max=63)


class SWP_UL_ScatterLibrary(bpy.types.UIList):
    bl_idname = "SWP_UL_scatter_library"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index, flt_flag=0):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)
            row.prop(item, "color", text="")
            row.label(text=f"{index:02d}")
            row.prop(item, "name", text="", emboss=False)
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.prop(item, "color", text="")


# -----------------------------------------------------------------------------
# OPERATORS
# -----------------------------------------------------------------------------


class SWP_OT_InitializeScatterLibrary(bpy.types.Operator):
    bl_idname = "swp.initialize_scatter_library"
    bl_label = "Initialize 64 Scatter Tags"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        root = _find_world_root(context)
        if root is None:
            self.report({"ERROR"}, "No SphereWorld root found")
            return {"CANCELLED"}
        _ensure_tag_library(root.swp_scatter_settings)
        self.report({"INFO"}, "Initialized 64 independent Scatter tags")
        return {"FINISHED"}


class SWP_OT_AssignScatterTag(bpy.types.Operator):
    bl_idname = "swp.assign_scatter_tag"
    bl_label = "Add Active Tag to Faces"
    bl_description = "Edit Mode: selected faces. Object Mode: all faces on the active mesh."
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (
            obj is not None
            and obj.type == "MESH"
            and not obj.name.lower().endswith("-col")
            and _find_world_root_for_object_context(obj, context) is not None
            and context.mode in {"OBJECT", "EDIT_MESH"}
        )

    def execute(self, context):
        obj = context.active_object
        root = _find_world_root_for_object_context(obj, context)
        if root is None:
            self.report({"ERROR"}, "Could not identify the SphereWorld for this mesh. Select its root Empty together with the mesh.")
            return {"CANCELLED"}
        settings = root.swp_scatter_settings
        _ensure_tag_library(settings)
        tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(settings.active_tag_index)))
        try:
            count = _edit_face_masks(obj, context, "ADD", tag_index)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not assign Scatter tag: {exc}")
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, "No faces selected. In Edit Mode, select faces (or all edges/vertices of each face).")
            return {"CANCELLED"}
        try:
            _preview_active_tag(obj, tag_index, settings.tags[tag_index].color)
            _enable_vertex_color_view(context)
        except Exception as preview_exc:
            self.report({"WARNING"}, f"Tag assigned, but preview could not refresh: {preview_exc}")
        self.report({"INFO"}, f"Added Scatter tag {tag_index:02d} to {count} face(s)")
        return {"FINISHED"}


class SWP_OT_RemoveScatterTag(bpy.types.Operator):
    bl_idname = "swp.remove_scatter_tag"
    bl_label = "Remove Active Tag from Faces"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (
            obj is not None
            and obj.type == "MESH"
            and not obj.name.lower().endswith("-col")
            and _find_world_root_for_object_context(obj, context) is not None
            and context.mode in {"OBJECT", "EDIT_MESH"}
        )

    def execute(self, context):
        obj = context.active_object
        root = _find_world_root_for_object_context(obj, context)
        if root is None:
            self.report({"ERROR"}, "Could not identify the SphereWorld for this mesh. Select its root Empty together with the mesh.")
            return {"CANCELLED"}
        settings = root.swp_scatter_settings
        _ensure_tag_library(settings)
        tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(settings.active_tag_index)))
        try:
            count = _edit_face_masks(obj, context, "REMOVE", tag_index)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not remove Scatter tag: {exc}")
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, "No faces selected. In Edit Mode, select faces (or all edges/vertices of each face).")
            return {"CANCELLED"}
        try:
            _preview_active_tag(obj, tag_index, settings.tags[tag_index].color)
            _enable_vertex_color_view(context)
        except Exception as preview_exc:
            self.report({"WARNING"}, f"Tag removed, but preview could not refresh: {preview_exc}")
        self.report({"INFO"}, f"Removed Scatter tag {tag_index:02d} from {count} face(s)")
        return {"FINISHED"}


class SWP_OT_ClearScatterTags(bpy.types.Operator):
    bl_idname = "swp.clear_scatter_tags"
    bl_label = "Clear Scatter Tags from Faces"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (
            obj is not None
            and obj.type == "MESH"
            and not obj.name.lower().endswith("-col")
            and _find_world_root_for_object_context(obj, context) is not None
            and context.mode in {"OBJECT", "EDIT_MESH"}
        )

    def execute(self, context):
        obj = context.active_object
        try:
            count = _edit_face_masks(obj, context, "CLEAR_ALL")
        except Exception as exc:
            self.report({"ERROR"}, f"Could not clear Scatter tags: {exc}")
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, "No faces selected")
            return {"CANCELLED"}
        root = _find_world_root_for_object_context(obj, context)
        if root is not None:
            _ensure_tag_library(root.swp_scatter_settings)
            tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(root.swp_scatter_settings.active_tag_index)))
            try:
                _preview_active_tag(obj, tag_index, root.swp_scatter_settings.tags[tag_index].color)
                _enable_vertex_color_view(context)
            except Exception as preview_exc:
                self.report({"WARNING"}, f"Tags cleared, but preview could not refresh: {preview_exc}")
        self.report({"INFO"}, f"Cleared Scatter tags on {count} face(s)")
        return {"FINISHED"}


class SWP_OT_PreviewScatterTag(bpy.types.Operator):
    bl_idname = "swp.preview_scatter_tag"
    bl_label = "Preview Active Tag"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (
            obj is not None
            and obj.type == "MESH"
            and not obj.name.lower().endswith("-col")
            and _find_world_root_for_object_context(obj, context) is not None
        )

    def execute(self, context):
        obj = context.active_object
        root = _find_world_root_for_object_context(obj, context)
        if root is None:
            self.report({"ERROR"}, "Could not identify the SphereWorld for this mesh.")
            return {"CANCELLED"}
        settings = root.swp_scatter_settings
        _ensure_tag_library(settings)
        tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(settings.active_tag_index)))
        tag = settings.tags[tag_index]
        try:
            _preview_active_tag(obj, tag_index, tag.color)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not preview Scatter tag: {exc}")
            return {"CANCELLED"}
        _enable_vertex_color_view(context)
        self.report({"INFO"}, f"Showing Scatter tag {tag_index:02d}")
        return {"FINISHED"}


class SWP_OT_PrepareScatterExport(bpy.types.Operator):
    bl_idname = "swp.prepare_scatter_export"
    bl_label = "Prepare Scatter Data for Godot"
    bl_description = "Run the main SphereWorld unified export preparation (Surface + Scatter)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and _find_world_root(context) is not None

    def execute(self, context):
        """Compatibility shortcut to the primary add-on's unified exporter."""
        try:
            result = bpy.ops.swp.prepare_surface_export()
        except Exception as exc:
            self.report(
                {"ERROR"},
                "Unified export is provided by the main SphereWorld add-on. "
                f"Enable/update sphereworld_addon.py first. Details: {exc}",
            )
            return {"CANCELLED"}

        if "FINISHED" not in result:
            self.report({"ERROR"}, "SphereWorld unified export did not finish. Check the main add-on's error above.")
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            "Complete export prepared: UV0=authoring, UV1=Surface IDs, UV2-3=Scatter masks, COLOR0=Surface blend.",
        )
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# PANEL / REGISTRATION
# -----------------------------------------------------------------------------


class SWP_PT_ScatterWorkflowPanel(bpy.types.Panel):
    bl_label = "Scatter Rules"
    bl_idname = "SWP_PT_scatter_workflow"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):
        layout = self.layout
        root = _find_world_root(context)
        if root is None:
            layout.label(text="Select a mesh in a SphereWorld hierarchy or collection", icon="INFO")
            return

        settings = root.swp_scatter_settings
        library = layout.box()
        library.label(text=f"World: {root.name}", icon="WORLD")
        library.label(text="1. Scatter tag library", icon="GROUP_VERTEX")
        if len(settings.tags) < SCATTER_TAG_COUNT:
            library.label(text=f"Library contains {len(settings.tags)} / {SCATTER_TAG_COUNT} tags")
            library.operator("swp.initialize_scatter_library", text="Initialize 64 Scatter Tags", icon="ADD")
        else:
            library.template_list(
                "SWP_UL_scatter_library", "", settings, "tags",
                settings, "active_tag_index", rows=6
            )
            index = max(0, min(int(settings.active_tag_index), SCATTER_TAG_COUNT - 1))
            library.label(text=f"Active tag: {index:02d}")
            library.prop(settings.tags[index], "name", text="Name")
            library.prop(settings.tags[index], "color", text="Preview colour")

        assignment = layout.box()
        assignment.label(text="2. Assign tags to faces", icon="FACESEL")
        assignment.label(text="Edit Mode: selected faces. Object Mode: whole mesh.")
        assignment.label(text="In Vertex / Edge Select, all corners / edges of a face must be selected.")
        assignment.label(text="Add / Remove / Clear refresh the active-tag preview.")
        row = assignment.row(align=True)
        row.operator("swp.assign_scatter_tag", text="Add Tag", icon="ADD")
        row.operator("swp.remove_scatter_tag", text="Remove Tag", icon="REMOVE")
        row = assignment.row(align=True)
        row.operator("swp.clear_scatter_tags", text="Clear All Tags", icon="TRASH")
        row.operator("swp.preview_scatter_tag", text="Preview Active", icon="SHADING_SOLID")

        export = layout.box()
        export.label(text="3. Godot Export", icon="EXPORT")
        export.operator("swp.prepare_scatter_export", text="Prepare Full Godot Export", icon="EXPORT")
        export.label(text="The main add-on writes all UV channels in one pass.")
        export.label(text="This button forwards to the unified export operation.")


CLASSES = (
    SWP_ScatterTagEntry,
    SWP_ScatterSettings,
    SWP_UL_ScatterLibrary,
    SWP_OT_InitializeScatterLibrary,
    SWP_OT_AssignScatterTag,
    SWP_OT_RemoveScatterTag,
    SWP_OT_ClearScatterTags,
    SWP_OT_PreviewScatterTag,
    SWP_OT_PrepareScatterExport,
    SWP_PT_ScatterWorkflowPanel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.swp_scatter_settings = PointerProperty(type=SWP_ScatterSettings)


def unregister():
    if hasattr(bpy.types.Object, "swp_scatter_settings"):
        del bpy.types.Object.swp_scatter_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
