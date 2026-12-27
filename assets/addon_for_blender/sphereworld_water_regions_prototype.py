bl_info = {
    "name": "SphereWorld Water Regions Prototype",
    "author": "SphereWorld",
    "version": (0, 1, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SW Water",
    "description": "Paint face-based planet water regions and probe radial intersections",
    "category": "3D View",
}

"""SphereWorld Water Regions Prototype 0.1.0

This is an isolated prototype. It does NOT modify the existing SphereWorld or
SphereWorld Water add-ons.

Authoring data:
- Mesh face attribute SW_WaterRegionID (INT / FACE); 0 means unassigned.
- Root custom property sww_water_regions_v1 stores persistent region GUIDs.
- The active region ID and probe sample count are stored on the world root.

The radial probe builds a BVH from the evaluated planet mesh in SphereWorld-root
local space. It raycasts through the complete mesh and counts only intersections
whose evaluated face attribute equals the active region ID. This is important:
we do not stop at the first terrain hit, because arches and folded surfaces can
produce several intersections along one radial direction.

The prototype deliberately refuses to analyse an evaluated mesh if the face
attribute is missing or no longer has one value per evaluated polygon. It must
not silently associate stale polygon indices with different evaluated faces.
"""

import bpy
import bmesh
import json
import math
import uuid
from collections import Counter
from mathutils import Vector
from mathutils.bvhtree import BVHTree


WORLD_ROOT_FLAG = "swp_is_world_root"
PLANET_NAME_KEY = "swp_surface_mesh_name"
PLANET_ROLE_KEY = "swp_geometry_role"
PLANET_ROLE_VALUE = "planet_surface"

REGION_ATTRIBUTE = "SW_WaterRegionID"
REGION_REGISTRY_KEY = "sww_water_regions_v1"
ACTIVE_REGION_KEY = "sww_water_active_region_id"
SAMPLE_COUNT_KEY = "sww_water_probe_samples"
REGION_SCHEMA_VERSION = 1
MAX_REGION_ID = 65535
DEFAULT_SAMPLE_COUNT = 8192
MAX_SAMPLE_COUNT = 65536
MAX_RAY_HITS = 16
REPORT_TEXT_NAME = "SW_Water_Region_Probe_Report"


# -----------------------------------------------------------------------------
# SphereWorld lookup
# -----------------------------------------------------------------------------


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


def _iter_collection_objects(collection, visited=None):
    if visited is None:
        visited = set()
    if collection.name_full in visited:
        return
    visited.add(collection.name_full)
    for obj in collection.objects:
        yield obj
    for child in collection.children:
        yield from _iter_collection_objects(child, visited)


def _find_world_root(context):
    active = getattr(context, "active_object", None)
    root = _ancestor_world_root(active)
    if root is not None:
        return root

    for selected in getattr(context, "selected_objects", ()):
        root = _ancestor_world_root(selected)
        if root is not None:
            return root

    roots = [obj for obj in context.scene.objects if _is_world_root(obj)]
    if len(roots) == 1:
        return roots[0]

    if active is not None:
        active_collections = {c.name_full for c in getattr(active, "users_collection", ())}
        matches = []
        for candidate in roots:
            root_collections = {c.name_full for c in getattr(candidate, "users_collection", ())}
            if active_collections.intersection(root_collections):
                matches.append(candidate)
        if len(matches) == 1:
            return matches[0]
    return None


def _find_planet_surface(root, context):
    if root is None:
        return None

    expected_name = str(root.get(PLANET_NAME_KEY, ""))
    if expected_name:
        candidate = bpy.data.objects.get(expected_name)
        if candidate is not None and candidate.type == "MESH":
            return candidate

    # Fallback for renamed/missing metadata: search the root hierarchy first.
    stack = list(root.children)
    visited = set()
    while stack:
        obj = stack.pop()
        if obj.name_full in visited:
            continue
        visited.add(obj.name_full)
        if obj.type == "MESH" and obj.get(PLANET_ROLE_KEY) == PLANET_ROLE_VALUE:
            return obj
        stack.extend(obj.children)

    # Then inspect objects linked into the same collection tree.
    for collection in getattr(root, "users_collection", ()):
        for obj in _iter_collection_objects(collection):
            if obj.type == "MESH" and obj.get(PLANET_ROLE_KEY) == PLANET_ROLE_VALUE:
                return obj
    return None


def _resolve_world_and_planet(context):
    root = _find_world_root(context)
    if root is None:
        raise RuntimeError("SphereWorld Root not found. Select an object inside the SphereWorld hierarchy.")
    planet = _find_planet_surface(root, context)
    if planet is None:
        raise RuntimeError("Planet surface mesh not found via swp_surface_mesh_name / planet_surface role.")
    if planet.name not in context.view_layer.objects:
        raise RuntimeError("The referenced planet mesh is not available in the active view layer.")
    return root, planet


# -----------------------------------------------------------------------------
# Region metadata and mesh attribute
# -----------------------------------------------------------------------------


def _ensure_root_settings(root):
    if ACTIVE_REGION_KEY not in root:
        root[ACTIVE_REGION_KEY] = 1
    if SAMPLE_COUNT_KEY not in root:
        root[SAMPLE_COUNT_KEY] = DEFAULT_SAMPLE_COUNT

    try:
        root.id_properties_ui(ACTIVE_REGION_KEY).update(
            min=1,
            max=MAX_REGION_ID,
            soft_min=1,
            soft_max=128,
            default=1,
            description="Active SphereWorld Water Region ID. ID 0 is reserved for unassigned faces.",
        )
        root.id_properties_ui(SAMPLE_COUNT_KEY).update(
            min=256,
            max=MAX_SAMPLE_COUNT,
            soft_min=1024,
            soft_max=16384,
            default=DEFAULT_SAMPLE_COUNT,
            description="Number of Fibonacci-sphere directions used by the radial probe.",
        )
    except Exception:
        # The settings still work as ordinary ID properties on older Blender builds.
        pass


def _active_region_id(root):
    _ensure_root_settings(root)
    value = int(root.get(ACTIVE_REGION_KEY, 1))
    if value < 1 or value > MAX_REGION_ID:
        raise ValueError(f"Active Region ID must be in range 1..{MAX_REGION_ID}.")
    return value


def _load_region_registry(root):
    raw = root.get(REGION_REGISTRY_KEY, "")
    if not raw:
        return {"schema": REGION_SCHEMA_VERSION, "regions": []}
    try:
        data = json.loads(str(raw))
    except Exception as exc:
        raise RuntimeError(f"World root contains invalid {REGION_REGISTRY_KEY} JSON: {exc}")
    if not isinstance(data, dict) or not isinstance(data.get("regions"), list):
        raise RuntimeError(f"World root {REGION_REGISTRY_KEY} has an unsupported structure.")
    return data


def _ensure_region_record(root, region_id):
    registry = _load_region_registry(root)
    records = registry["regions"]
    for record in records:
        if int(record.get("id", -1)) == int(region_id):
            if not record.get("guid"):
                record["guid"] = uuid.uuid4().hex
            if not record.get("name"):
                record["name"] = f"Water Region {region_id}"
            root[REGION_REGISTRY_KEY] = json.dumps(registry, ensure_ascii=False, separators=(",", ":"))
            return record

    record = {
        "id": int(region_id),
        "guid": uuid.uuid4().hex,
        "name": f"Water Region {region_id}",
    }
    records.append(record)
    registry["schema"] = REGION_SCHEMA_VERSION
    root[REGION_REGISTRY_KEY] = json.dumps(registry, ensure_ascii=False, separators=(",", ":"))
    return record


def _find_region_record(root, region_id):
    registry = _load_region_registry(root)
    for record in registry["regions"]:
        if int(record.get("id", -1)) == int(region_id):
            return record
    return None


def _ensure_region_attribute(mesh):
    attribute = mesh.attributes.get(REGION_ATTRIBUTE)
    if attribute is None:
        attribute = mesh.attributes.new(name=REGION_ATTRIBUTE, type="INT", domain="FACE")
    elif attribute.domain != "FACE" or attribute.data_type != "INT":
        raise RuntimeError(
            f"Mesh attribute {REGION_ATTRIBUTE} already exists as {attribute.data_type}/{attribute.domain}; "
            "it was not replaced. Rename or inspect that attribute manually."
        )
    return attribute


def _get_region_attribute(mesh):
    attribute = mesh.attributes.get(REGION_ATTRIBUTE)
    if attribute is None:
        raise RuntimeError(
            f"Planet mesh has no {REGION_ATTRIBUTE} attribute yet. Assign at least one face to a region first."
        )
    if attribute.domain != "FACE" or attribute.data_type != "INT":
        raise RuntimeError(
            f"{REGION_ATTRIBUTE} must be INT/FACE, found {attribute.data_type}/{attribute.domain}."
        )
    return attribute


def _selected_edit_face_indices(obj):
    if obj is None or obj.type != "MESH" or obj.mode != "EDIT":
        raise RuntimeError("The planet must be in Edit Mode with faces selected.")
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    return [face.index for face in bm.faces if face.select and not face.hide]


def _set_selected_faces_region(context, root, planet, value):
    if context.mode != "EDIT_MESH" or context.active_object != planet:
        raise RuntimeError("Activate the Planet Surface mesh and select faces in Edit Mode first.")

    planet.update_from_editmode()
    selected_indices = _selected_edit_face_indices(planet)
    if not selected_indices:
        raise RuntimeError("No visible faces are selected.")

    was_edit = planet.mode == "EDIT"
    try:
        bpy.ops.object.mode_set(mode="OBJECT")
        attribute = _ensure_region_attribute(planet.data)
        changed = 0
        for index in selected_indices:
            if 0 <= index < len(attribute.data):
                attribute.data[index].value = int(value)
                changed += 1
        planet.data.update()
        if changed != len(selected_indices):
            raise RuntimeError("Some selected face indices were outside the mesh attribute range; assignment was stopped.")
    finally:
        if was_edit and planet.name in context.view_layer.objects and planet.mode != "EDIT":
            bpy.ops.object.mode_set(mode="EDIT")

    if value > 0:
        _ensure_region_record(root, value)
    return changed


# -----------------------------------------------------------------------------
# Radial probe
# -----------------------------------------------------------------------------


def _fibonacci_direction(index, count):
    z = 1.0 - (2.0 * (index + 0.5) / count)
    phi = math.pi * (3.0 - math.sqrt(5.0)) * index
    radius = math.sqrt(max(0.0, 1.0 - z * z))
    return Vector((radius * math.cos(phi), radius * math.sin(phi), z))


def _percentile(sorted_values, fraction):
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * fraction
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return float(sorted_values[low])
    blend = position - low
    return float(sorted_values[low] * (1.0 - blend) + sorted_values[high] * blend)


def _format_number(value):
    if value is None:
        return "n/a"
    return f"{value:.3f}"


def _build_region_probe_report(context, root, planet, region_id):
    depsgraph = context.evaluated_depsgraph_get()
    evaluated_object = planet.evaluated_get(depsgraph)
    evaluated_mesh = None
    try:
        evaluated_mesh = evaluated_object.to_mesh(
            preserve_all_data_layers=True,
            depsgraph=depsgraph,
        )
        if evaluated_mesh is None or len(evaluated_mesh.polygons) == 0:
            raise RuntimeError("Evaluated planet mesh is empty.")

        attribute = _get_region_attribute(evaluated_mesh)
        if len(attribute.data) != len(evaluated_mesh.polygons):
            raise RuntimeError(
                f"Evaluated {REGION_ATTRIBUTE} has {len(attribute.data)} values for "
                f"{len(evaluated_mesh.polygons)} polygons. The evaluated face mapping is not safe."
            )

        face_region_ids = [int(item.value) for item in attribute.data]
        region_face_count = sum(1 for value in face_region_ids if value == region_id)
        if region_face_count == 0:
            raise RuntimeError(
                f"No evaluated faces carry Region ID {region_id}. A topology-changing modifier may not be "
                "propagating the face attribute. The probe did not guess a mapping."
            )

        root_inverse = root.matrix_world.inverted_safe()
        planet_to_root = root_inverse @ evaluated_object.matrix_world
        vertices = [planet_to_root @ vertex.co for vertex in evaluated_mesh.vertices]
        polygons = [tuple(poly.vertices) for poly in evaluated_mesh.polygons]
        if not vertices or not polygons:
            raise RuntimeError("Could not build radial probe geometry from the evaluated mesh.")

        max_radius = max(vertex.length for vertex in vertices)
        if max_radius <= 1.0e-8:
            raise RuntimeError("Evaluated planet geometry is at or too close to the SphereWorld root origin.")

        bvh = BVHTree.FromPolygons(vertices, polygons, all_triangles=False, epsilon=0.0)
        if bvh is None:
            raise RuntimeError("Could not build BVH for the evaluated planet mesh.")

        sample_count = int(root.get(SAMPLE_COUNT_KEY, DEFAULT_SAMPLE_COUNT))
        sample_count = max(256, min(MAX_SAMPLE_COUNT, sample_count))
        ray_epsilon = max(1.0e-5, max_radius * 1.0e-7)
        max_distance = max_radius * 2.5 + 1.0

        hit_histogram = Counter()
        matched_radii = []
        multi_hit_gaps = []
        truncated_rays = 0
        region_hit_rays = 0
        ambiguous_rays = 0

        for ray_index in range(sample_count):
            direction = _fibonacci_direction(ray_index, sample_count)
            ray_origin = direction * ray_epsilon
            ray_region_radii = []

            for hit_index in range(MAX_RAY_HITS):
                location, _normal, face_index, _distance = bvh.ray_cast(
                    ray_origin,
                    direction,
                    max_distance,
                )
                if face_index is None:
                    break
                if 0 <= face_index < len(face_region_ids) and face_region_ids[face_index] == region_id:
                    radial_distance = float(location.length)
                    ray_region_radii.append(radial_distance)
                    matched_radii.append(radial_distance)
                ray_origin = location + direction * ray_epsilon
            else:
                truncated_rays += 1

            hit_count = len(ray_region_radii)
            hit_histogram[hit_count] += 1
            if hit_count > 0:
                region_hit_rays += 1
            if hit_count >= 2:
                ambiguous_rays += 1
                ray_region_radii.sort()
                multi_hit_gaps.extend(
                    ray_region_radii[i + 1] - ray_region_radii[i]
                    for i in range(len(ray_region_radii) - 1)
                )

        matched_radii.sort()
        multi_hit_gaps.sort()
        record = _find_region_record(root, region_id)
        region_guid = str(record.get("guid", "unknown")) if record else "missing registry entry"
        region_name = str(record.get("name", f"Water Region {region_id}")) if record else f"Water Region {region_id}"

        lines = [
            "SPHEREWORLD WATER REGION RADIAL PROBE",
            "=" * 46,
            f"World root: {root.name}",
            f"Planet mesh: {planet.name}",
            f"Region: {region_name}",
            f"Region ID: {region_id}",
            f"Region GUID: {region_guid}",
            "",
            "EVALUATED MESH",
            f"Vertices: {len(evaluated_mesh.vertices)}",
            f"Polygons: {len(evaluated_mesh.polygons)}",
            f"Faces assigned to this region: {region_face_count}",
            f"Maximum root-local vertex radius: {max_radius:.3f}",
            "",
            "RADIAL PROBE",
            f"Samples: {sample_count}",
            f"Directions with region hit: {region_hit_rays} ({100.0 * region_hit_rays / sample_count:.2f}%)",
            f"Directions with 2+ region hits: {ambiguous_rays} ({100.0 * ambiguous_rays / sample_count:.2f}% of all; "
            f"{(100.0 * ambiguous_rays / region_hit_rays if region_hit_rays else 0.0):.2f}% of hit directions)",
            f"Rays reaching {MAX_RAY_HITS} total mesh intersections: {truncated_rays}",
            "Region intersections per direction:",
        ]
        for count in sorted(hit_histogram):
            lines.append(f"  {count}: {hit_histogram[count]}")

        lines.extend([
            "",
            "REGION HIT RADIAL DISTANCE (root-local units)",
            f"Count: {len(matched_radii)}",
            f"Min: {_format_number(matched_radii[0] if matched_radii else None)}",
            f"P05: {_format_number(_percentile(matched_radii, 0.05))}",
            f"P25: {_format_number(_percentile(matched_radii, 0.25))}",
            f"Median: {_format_number(_percentile(matched_radii, 0.50))}",
            f"P75: {_format_number(_percentile(matched_radii, 0.75))}",
            f"P95: {_format_number(_percentile(matched_radii, 0.95))}",
            f"Max: {_format_number(matched_radii[-1] if matched_radii else None)}",
            "",
            "GAPS BETWEEN CONSECUTIVE HITS OF THIS REGION",
            f"Count: {len(multi_hit_gaps)}",
            f"Min: {_format_number(multi_hit_gaps[0] if multi_hit_gaps else None)}",
            f"Median: {_format_number(_percentile(multi_hit_gaps, 0.50))}",
            f"Max: {_format_number(multi_hit_gaps[-1] if multi_hit_gaps else None)}",
            "",
            "Notes:",
            "- Only faces carrying this Region ID are counted in the report.",
            "- The BVH still contains the complete planet mesh, so nearer non-region faces do not hide later region hits.",
            "- Multiple hits are geometric ambiguity indicators, not automatic proof of an invalid water region.",
            "- Distances are measured from the SphereWorld root origin in root-local coordinates.",
        ])
        if truncated_rays:
            lines.append(
                f"WARNING: {truncated_rays} direction(s) reached the {MAX_RAY_HITS}-hit safety cap; "
                "increase MAX_RAY_HITS in the script before relying on those directions."
            )

        return "\n".join(lines)
    finally:
        if evaluated_mesh is not None:
            evaluated_object.to_mesh_clear()


# -----------------------------------------------------------------------------
# Operators
# -----------------------------------------------------------------------------


class SWWR_OT_AssignSelectedFaces(bpy.types.Operator):
    bl_idname = "swwr.assign_selected_faces"
    bl_label = "Assign Selected Faces to Region"
    bl_description = "Store the active Region ID on selected Planet Surface faces"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        try:
            _root, planet = _resolve_world_and_planet(context)
            return context.mode == "EDIT_MESH" and context.active_object == planet
        except Exception:
            return False

    def execute(self, context):
        try:
            root, planet = _resolve_world_and_planet(context)
            region_id = _active_region_id(root)
            count = _set_selected_faces_region(context, root, planet, region_id)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Assigned {count} face(s) to Water Region {region_id}.")
        return {"FINISHED"}


class SWWR_OT_ClearSelectedFaces(bpy.types.Operator):
    bl_idname = "swwr.clear_selected_faces"
    bl_label = "Clear Region from Selected Faces"
    bl_description = "Set selected Planet Surface faces to Region ID 0 (unassigned)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        try:
            _root, planet = _resolve_world_and_planet(context)
            return context.mode == "EDIT_MESH" and context.active_object == planet
        except Exception:
            return False

    def execute(self, context):
        try:
            root, planet = _resolve_world_and_planet(context)
            count = _set_selected_faces_region(context, root, planet, 0)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Cleared Water Region ID from {count} face(s).")
        return {"FINISHED"}


class SWWR_OT_ProbeActiveRegion(bpy.types.Operator):
    bl_idname = "swwr.probe_active_region"
    bl_label = "Probe Active Region"
    bl_description = "Count radial intersections belonging only to the active Water Region"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        try:
            _resolve_world_and_planet(context)
            return context.mode == "OBJECT"
        except Exception:
            return False

    def execute(self, context):
        try:
            root, planet = _resolve_world_and_planet(context)
            region_id = _active_region_id(root)
            report = _build_region_probe_report(context, root, planet, region_id)
            text_block = bpy.data.texts.get(REPORT_TEXT_NAME)
            if text_block is None:
                text_block = bpy.data.texts.new(REPORT_TEXT_NAME)
            else:
                text_block.clear()
            text_block.write(report)
            print("\n" + report + "\n")
        except Exception as exc:
            self.report({"ERROR"}, f"Radial probe failed: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"Probe complete. Report: {REPORT_TEXT_NAME}")
        return {"FINISHED"}


class SWWR_OT_SelectActiveRegionFaces(bpy.types.Operator):
    bl_idname = "swwr.select_active_region_faces"
    bl_label = "Select Active Region Faces"
    bl_description = "Select all planet faces assigned to the active Water Region"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        try:
            _root, planet = _resolve_world_and_planet(context)
            return context.mode == "OBJECT" and context.active_object == planet
        except Exception:
            return False

    def execute(self, context):
        try:
            root, planet = _resolve_world_and_planet(context)
            region_id = _active_region_id(root)
            attribute = _get_region_attribute(planet.data)
            if len(attribute.data) != len(planet.data.polygons):
                raise RuntimeError("Source mesh region attribute does not match polygon count.")
            indices = [i for i, item in enumerate(attribute.data) if int(item.value) == region_id]
            if not indices:
                raise RuntimeError(f"No source faces are assigned to Region ID {region_id}.")

            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_mode(type="FACE")
            bpy.ops.mesh.select_all(action="DESELECT")
            bm = bmesh.from_edit_mesh(planet.data)
            bm.faces.ensure_lookup_table()
            bm.faces.index_update()
            for index in indices:
                if index < len(bm.faces):
                    bm.faces[index].select_set(True)
            bm.select_flush_mode()
            bmesh.update_edit_mesh(planet.data, loop_triangles=False, destructive=False)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Selected {len(indices)} face(s) from Water Region {region_id}.")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# UI
# -----------------------------------------------------------------------------


class SWWR_PT_WaterRegionsPanel(bpy.types.Panel):
    bl_label = "Water Regions (Prototype)"
    bl_idname = "SWWR_PT_water_regions_prototype"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SW Water"

    def draw(self, context):
        layout = self.layout
        try:
            root, planet = _resolve_world_and_planet(context)
        except Exception as exc:
            box = layout.box()
            box.label(text="SphereWorld planet not found", icon="INFO")
            box.label(text=str(exc))
            return

        _ensure_root_settings(root)
        region_id = int(root.get(ACTIVE_REGION_KEY, 1))
        record = _find_region_record(root, region_id)

        info = layout.box()
        info.label(text=f"World: {root.name}", icon="WORLD")
        info.label(text=f"Planet: {planet.name}", icon="OUTLINER_OB_MESH")

        settings = layout.box()
        settings.label(text="Region settings")
        settings.prop(root, f'["{ACTIVE_REGION_KEY}"]', text="Active Region ID")
        settings.prop(root, f'["{SAMPLE_COUNT_KEY}"]', text="Probe samples")
        if record:
            settings.label(text=f"GUID: {str(record.get('guid', ''))[:16]}…")
            settings.label(text=f"Name: {record.get('name', f'Water Region {region_id}')}")
        else:
            settings.label(text="GUID will be created on first face assignment", icon="INFO")

        author = layout.box()
        author.label(text="1. Paint region on the planet", icon="BRUSH_DATA")
        author.label(text="Select Planet Surface, enter Edit Mode, select faces.")
        row = author.row(align=True)
        row.operator("swwr.assign_selected_faces", text="Assign Selected", icon="ADD")
        row.operator("swwr.clear_selected_faces", text="Clear Selected", icon="REMOVE")
        author.operator("swwr.select_active_region_faces", text="Select Active Region", icon="RESTRICT_SELECT_OFF")

        probe = layout.box()
        probe.label(text="2. Check radial intersections", icon="TRACKING")
        probe.operator("swwr.probe_active_region", text="Probe Active Region", icon="VIEWZOOM")
        probe.label(text=f"Report: {REPORT_TEXT_NAME}")

        note = layout.box()
        note.label(text="Independent face attribute: SW_WaterRegionID", icon="INFO")
        note.label(text="Does not edit Surface ID, Scatter, materials or the old WaterBody workflow.")


CLASSES = (
    SWWR_OT_AssignSelectedFaces,
    SWWR_OT_ClearSelectedFaces,
    SWWR_OT_ProbeActiveRegion,
    SWWR_OT_SelectActiveRegionFaces,
    SWWR_PT_WaterRegionsPanel,
)


def register():
    # Allow running an updated copy from Blender's Text Editor without leaving
    # stale classes registered from the previous prototype version.
    for cls in reversed(CLASSES):
        registered_cls = getattr(bpy.types, cls.__name__, None)
        if registered_cls is not None:
            try:
                bpy.utils.unregister_class(registered_cls)
            except Exception:
                pass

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
    print(f"[SphereWorld Water Regions] Registered prototype {bl_info['version']}.")


def unregister():
    for cls in reversed(CLASSES):
        registered_cls = getattr(bpy.types, cls.__name__, None)
        if registered_cls is not None:
            try:
                bpy.utils.unregister_class(registered_cls)
            except Exception as exc:
                print(f"[SphereWorld Water Regions] Could not unregister {cls.__name__}: {exc}")


if __name__ == "__main__":
    register()
