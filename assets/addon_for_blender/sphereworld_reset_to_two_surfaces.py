"""SphereWorld: reset the active mesh to exactly two Surface IDs.

How to use:
1. Open the SphereWorld project in Blender.
2. Select the mesh object that is exported to Godot.
3. Enter Edit Mode and switch to Face Select.
4. Select the faces that should use SECONDARY_SURFACE_ID.
   Every unselected face will use PRIMARY_SURFACE_ID.
5. Run this script from Blender's Text Editor.

The script overwrites Surface ID / Target ID / Blend data on the active mesh.
It then regenerates transitions and prepares the SphereWorld export data.
It does NOT save the .blend file or export the GLB automatically.
"""

import bpy
import bmesh
from collections import Counter

# -----------------------------------------------------------------------------
# USER SETTINGS
# -----------------------------------------------------------------------------

PRIMARY_SURFACE_ID = 0
SECONDARY_SURFACE_ID = 1

# None = preserve the Transition Width set in the SphereWorld panel.
# Set a number here to override it for this run, in Blender scene units/metres.
TRANSITION_WIDTH_OVERRIDE = None

# -----------------------------------------------------------------------------
# VALIDATION
# -----------------------------------------------------------------------------

SURFACE_ID_ATTRIBUTE = "SW_SurfaceID"
TARGET_ID_ATTRIBUTE = "SW_SurfaceTargetID"
BLEND_ATTRIBUTE = "SW_SurfaceBlend"
PREVIEW_ATTRIBUTE = "SW_SurfacePreview"


def fail(message):
    raise RuntimeError("SphereWorld two-surface reset: " + message)


if not (0 <= PRIMARY_SURFACE_ID <= 63):
    fail("PRIMARY_SURFACE_ID must be between 0 and 63.")
if not (0 <= SECONDARY_SURFACE_ID <= 63):
    fail("SECONDARY_SURFACE_ID must be between 0 and 63.")
if PRIMARY_SURFACE_ID == SECONDARY_SURFACE_ID:
    fail("Primary and Secondary Surface IDs must be different.")

obj = bpy.context.active_object
if obj is None or obj.type != "MESH":
    fail("Select the world mesh object first.")
if bpy.context.mode != "EDIT_MESH":
    fail("Enter Edit Mode, switch to Face Select, and select the secondary-surface faces first.")

# Find the SphereWorld root and settings before changing any mesh data.
root = obj
while root is not None and not bool(root.get("swp_is_world_root", False)):
    root = root.parent

if root is None:
    fail("The active mesh is not parented under a SphereWorld world root.")

settings = getattr(root, "swp_world_settings", None)
if settings is None:
    fail("SphereWorld settings are unavailable. Check that the addon is enabled.")

# -----------------------------------------------------------------------------
# WRITE THE TWO IDS DIRECTLY INTO THE EDIT-MODE BMesh
# -----------------------------------------------------------------------------

bm = bmesh.from_edit_mesh(obj.data)
bm.faces.ensure_lookup_table()

selected_faces = [face for face in bm.faces if face.select]
if not selected_faces:
    fail("No faces are selected. Select the region for the secondary surface.")

source_layer = bm.faces.layers.int.get(SURFACE_ID_ATTRIBUTE)
if source_layer is None:
    source_layer = bm.faces.layers.int.new(SURFACE_ID_ATTRIBUTE)

target_layer = bm.faces.layers.int.get(TARGET_ID_ATTRIBUTE)
if target_layer is None:
    target_layer = bm.faces.layers.int.new(TARGET_ID_ATTRIBUTE)

blend_layer = bm.loops.layers.float_color.get(BLEND_ATTRIBUTE)
if blend_layer is None:
    blend_layer = bm.loops.layers.float_color.new(BLEND_ATTRIBUTE)

preview_layer = bm.loops.layers.float_color.get(PREVIEW_ATTRIBUTE)
if preview_layer is None:
    preview_layer = bm.loops.layers.float_color.new(PREVIEW_ATTRIBUTE)

# Use the configured colours from the Surface ID library when available.
def surface_color(surface_id):
    try:
        if len(settings.surfaces) > surface_id:
            return tuple(float(v) for v in settings.surfaces[surface_id].color)
    except Exception:
        pass
    # Fallback colours are only for Blender's viewport preview.
    fallback = {
        PRIMARY_SURFACE_ID: (0.25, 0.48, 0.20, 1.0),
        SECONDARY_SURFACE_ID: (0.55, 0.64, 0.32, 1.0),
    }
    return fallback.get(surface_id, (0.5, 0.5, 0.5, 1.0))

primary_color = surface_color(PRIMARY_SURFACE_ID)
secondary_color = surface_color(SECONDARY_SURFACE_ID)
selected_count = 0

for face in bm.faces:
    surface_id = SECONDARY_SURFACE_ID if face.select else PRIMARY_SURFACE_ID
    if face.select:
        selected_count += 1

    face[source_layer] = surface_id
    face[target_layer] = surface_id

    preview_color = secondary_color if face.select else primary_color
    for loop in face.loops:
        loop[blend_layer] = (0.0, 0.0, 0.0, 1.0)
        loop[preview_layer] = preview_color

bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)

# Return to Object Mode so the addon's transition/export operators can run.
bpy.ops.object.mode_set(mode="OBJECT")
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
obj.data["swp_surface_schema_version"] = 1
obj.data.update()

# Keep the existing width unless explicitly overridden above.
if TRANSITION_WIDTH_OVERRIDE is not None:
    settings.surface_transition_width = float(TRANSITION_WIDTH_OVERRIDE)

# -----------------------------------------------------------------------------
# REGENERATE TRANSITIONS AND PREPARE GODOT EXPORT DATA
# -----------------------------------------------------------------------------

result = bpy.ops.swp.generate_surface_transitions()
if "FINISHED" not in result:
    fail("The addon could not regenerate transitions. Check the Blender System Console.")

result = bpy.ops.swp.prepare_surface_export()
if "FINISHED" not in result:
    fail("The addon could not prepare the mesh for Godot export. Check the Blender System Console.")

# -----------------------------------------------------------------------------
# REPORT
# -----------------------------------------------------------------------------

source_attr = obj.data.attributes.get(SURFACE_ID_ATTRIBUTE)
target_attr = obj.data.attributes.get(TARGET_ID_ATTRIBUTE)
source_counts = Counter(int(item.value) for item in source_attr.data)
target_counts = Counter(int(item.value) for item in target_attr.data)

print("\n" + "=" * 68)
print("SphereWorld: two-surface reset completed")
print("Object:", obj.name)
print("Primary ID:", PRIMARY_SURFACE_ID)
print("Secondary ID:", SECONDARY_SURFACE_ID)
print("Selected faces assigned to secondary:", selected_count)
print("Primary ID distribution:", dict(sorted(source_counts.items())))
print("Target ID distribution:", dict(sorted(target_counts.items())))
print("Transition width:", float(settings.surface_transition_width))
print("Export data prepared: UV0=authoring, UV2=Surface IDs, COLOR0=blend")
print("Save the .blend file and export the GLB again.")
print("=" * 68 + "\n")
