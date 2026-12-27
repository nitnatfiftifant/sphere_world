bl_info = {
    "name": "SphereWorld",
    "author": "SphereWorld",
    "version": (1, 3, 2),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Single SphereWorld add-on: Surface IDs, Scatter tags, collision copies and Godot export",
    "category": "3D View",
}

"""SphereWorld 1.3.2

The Blender mesh is the source of truth. This addon does not unfold geometry,
rebuild topology, or restrict the world to a cube-sphere layout.

Biome palette encoding (8 x 8 matrix, 16 samples per pair):
- Palette image is 128 x 128 pixels. Each 16 x 16 tile is one ordered biome pair.
- UV V selects the source biome row.
- UV U selects the target biome tile and the blend position inside that tile.
- Every tile contains a horizontal gradient from source colour to target colour.
- Pure biome assignment uses source == target and blend == 0.
- UVs are stored on CORNER so neighbouring faces can have different biomes.

For viewport feedback, SW_BiomePreview is a CORNER colour attribute and is
recomputed from the UV encoding. The unified Godot export preparation orders
UV0 as the authoring map, UV1 as SW_SurfaceRuntime (Surface IDs), and UV2-UV3
as the two independent Scatter mask pairs. COLOR0 carries Surface blend data.

Restored utility features include packed RGBA surface masks with single-channel
Vertex Paint workflow, surface IDs, tint colours, collision suffix helpers,
area analysis, analysis reports, and export preparation.

1.1.2 fixed legacy biome UV migration in Edit Mode and stale corner layers.
1.2.1 adds the global 64-entry Surface ID library, automatic adjacent-surface transitions,
and checked addon registration with rollback on failure.
"""

import bpy
import bmesh
import json
import math
import colorsys
import heapq
from datetime import datetime
from mathutils import Vector
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)


# -----------------------------------------------------------------------------
# CONSTANTS
# -----------------------------------------------------------------------------

WORLD_ROOT_FLAG = "swp_is_world_root"
WORLD_MEMBER_FLAG = "swp_world_member"
EXCLUDE_AREA_FLAG = "swp_exclude_from_area"
# Godot's -colonly converts the helper mesh into collision and removes its visual
# mesh on import. Keep recognizing -col for projects that already contain copies
# created by SphereWorld 1.3.0/1.3.1.
COLLISION_SUFFIX = "-colonly"
LEGACY_COLLISION_SUFFIX = "-col"
COLLISION_SUFFIXES = (COLLISION_SUFFIX, LEGACY_COLLISION_SUFFIX)


def _collision_suffix_for_name(name):
    """Return the recognized collision suffix at the end of an object name."""
    lowered = str(name).lower()
    for suffix in COLLISION_SUFFIXES:  # longest suffix first
        if lowered.endswith(suffix):
            return suffix
    return None


def _is_collision_helper_name(name):
    return _collision_suffix_for_name(name) is not None

BIOME_UV_NAME = "SW_BiomePalette"
AUTHORING_UV_NAME = "SW_AuthoringUV"
SURFACE_RUNTIME_UV_NAME = "SW_SurfaceRuntime"
SCATTER_RUNTIME_UV0_NAME = "SW_ScatterRuntime0"
SCATTER_RUNTIME_UV1_NAME = "SW_ScatterRuntime1"
SCATTER_WORD_ATTRIBUTE_NAMES = tuple(f"SW_ScatterMask{index}" for index in range(4))
SCATTER_WORD_MAX = 65535
SCATTER_TAG_COUNT = 64
SCATTER_WORD_BITS = 16
SCATTER_PREVIEW_ATTRIBUTE = "SW_ScatterPreview"
SCATTER_SETTINGS_BACKUP_KEY = "swp_scatter_settings_backup_v1"
BIOME_PREVIEW_ATTRIBUTE = "SW_BiomePreview"
SURFACE_ID_ATTRIBUTE = "SW_SurfaceID"
SURFACE_ID_PREVIEW_ATTRIBUTE = "SW_SurfaceIDPreview"
SURFACE_TINT_ATTRIBUTE = "SW_SurfaceTint"
SURFACE_MASK_ATTRIBUTE = "sw_terrain_color"
SURFACE_MASK_PROXY_ATTRIBUTE = "sw_mask_paint_proxy"
PALETTE_IMAGE_TAG = "swp_generated_biome_matrix_for"
PALETTE_ENCODING_VERSION = 2
BIOME_LIMIT = 8
DEFAULT_PALETTE_STEPS = 16
PALETTE_IMAGE_SIZE = BIOME_LIMIT * DEFAULT_PALETTE_STEPS

MASK_CHANNELS = {"grass": 0, "rock": 1, "dirt": 2, "sand": 3}
MASK_NAMES = tuple(MASK_CHANNELS.keys())
DEFAULT_MASK_COLOR = (1.0, 0.0, 0.0, 0.0)

SURFACE_ID_PREVIEW_COLORS = (
    (0.25, 0.48, 0.20, 1.0),
    (0.55, 0.64, 0.32, 1.0),
    (0.48, 0.30, 0.16, 1.0),
    (0.32, 0.34, 0.37, 1.0),
    (0.42, 0.46, 0.50, 1.0),
    (0.63, 0.57, 0.43, 1.0),
    (0.82, 0.87, 0.91, 1.0),
    (0.55, 0.30, 0.68, 1.0),
)

SURFACE_SLOT_ITEMS = (
    ("0", "Base", "Primary biome surface"),
    ("1", "Secondary", "Secondary natural surface"),
    ("2", "Natural Road", "Natural path, trail or track"),
    ("3", "Artificial Road", "Constructed road or paved surface"),
    ("4", "Rock", "Exposed solid rock"),
    ("5", "Gravel", "Loose gravel and scree"),
    ("6", "Snow / Ice", "Snow or ice surface"),
    ("7", "Special", "Special-purpose surface"),
)

DEFAULT_BIOMES = (
    ("Grassland", (0.25, 0.48, 0.20, 1.0)),
    ("Desert", (0.66, 0.52, 0.25, 1.0)),
    ("Rockland", (0.34, 0.39, 0.43, 1.0)),
    ("Forest", (0.13, 0.29, 0.16, 1.0)),
)

DEFAULT_EXTRA_BIOME_COLORS = (
    (0.52, 0.58, 0.31, 1.0),
    (0.46, 0.31, 0.22, 1.0),
    (0.54, 0.62, 0.67, 1.0),
    (0.72, 0.72, 0.68, 1.0),
)

_paint_session = None


# -----------------------------------------------------------------------------
# GENERAL HELPERS
# -----------------------------------------------------------------------------


def _is_world_root(obj):
    return obj is not None and bool(obj.get(WORLD_ROOT_FLAG, False))


def _iter_root_collections(root):
    """Yield every collection linked to a world root and its nested collections."""
    stack = list(getattr(root, "users_collection", ()))
    visited = set()
    while stack:
        collection = stack.pop()
        if collection is None:
            continue
        key = collection.name_full
        if key in visited:
            continue
        visited.add(key)
        yield collection
        stack.extend(list(collection.children))


def find_world_root_from_object(obj):
    """Resolve a SphereWorld through parenting, collection ownership or one-root fallback."""
    current = obj
    visited = set()
    while current is not None and current.name_full not in visited:
        visited.add(current.name_full)
        if _is_world_root(current):
            return current
        current = current.parent

    if obj is None:
        return None

    scene = bpy.context.scene
    roots = [candidate for candidate in scene.objects if _is_world_root(candidate)] if scene else []
    object_collections = {collection.name_full for collection in getattr(obj, "users_collection", ())}
    matches = []
    if object_collections:
        for candidate in roots:
            if any(collection.name_full in object_collections for collection in _iter_root_collections(candidate)):
                matches.append(candidate)
    if len(matches) == 1:
        return matches[0]
    return roots[0] if len(roots) == 1 else None


def find_world_root_for_object_context(obj, context):
    root = find_world_root_from_object(obj) if obj is not None else None
    if root is not None:
        return root
    selected_roots = [candidate for candidate in getattr(context, "selected_objects", ()) if _is_world_root(candidate)]
    return selected_roots[0] if len(selected_roots) == 1 else None


def find_world_root(context):
    active = context.active_object
    root = find_world_root_for_object_context(active, context) if active else None
    if root is not None:
        return root
    for selected in getattr(context, "selected_objects", []):
        root = find_world_root_for_object_context(selected, context)
        if root is not None:
            return root
    roots = [obj for obj in context.scene.objects if _is_world_root(obj)]
    return roots[0] if len(roots) == 1 else None


def iter_descendants(root):
    stack = list(root.children)
    while stack:
        obj = stack.pop()
        yield obj
        stack.extend(obj.children)


def get_world_mesh_candidates(root):
    """Collect all mesh objects belonging to a world, including collision helpers."""
    scene = bpy.context.scene
    result = {}

    def add_mesh(obj):
        if obj is not None and obj.type == "MESH":
            result[obj.name_full] = obj

    for obj in iter_descendants(root):
        add_mesh(obj)

    # Objects linked to the root collection tree are world members even when
    # they are not parented to the root Empty.
    stack = list(getattr(root, "users_collection", ()))
    visited_collections = set()
    while stack:
        collection = stack.pop()
        if collection is None or collection.name_full in visited_collections:
            continue
        visited_collections.add(collection.name_full)
        for obj in collection.objects:
            add_mesh(obj)
        stack.extend(list(collection.children))

    roots = [obj for obj in scene.objects if _is_world_root(obj)] if scene is not None else []
    if len(roots) == 1 and roots[0] is root:
        for obj in scene.objects:
            add_mesh(obj)

    return list(result.values())


def get_world_mesh_objects(root):
    """Return render/source meshes used for Surface, Scatter, and area analysis."""
    return [obj for obj in get_world_mesh_candidates(root) if not _is_collision_helper_name(obj.name)]


def get_world_collision_mesh_objects(root):
    """Return collision helper meshes that must accompany source meshes in GLB export."""
    return [obj for obj in get_world_mesh_candidates(root) if _is_collision_helper_name(obj.name)]


def get_world_settings(root):
    return getattr(root, "swp_world_settings", None) if root is not None else None


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _format_number(value, decimals=2):
    return f"{value:,.{decimals}f}".replace(",", " ")


def _format_area(area_m2):
    if area_m2 >= 1_000_000.0:
        return f"{_format_number(area_m2 / 1_000_000.0, 3)} km²"
    if area_m2 >= 10_000.0:
        return f"{_format_number(area_m2, 0)} m²"
    return f"{_format_number(area_m2, 2)} m²"


def _root_center_world(root):
    return root.matrix_world.translation.copy()


def _get_selected_meshes(context):
    return [obj for obj in context.selected_objects if obj.type == "MESH"]


def _preserve_world_parent(obj, parent):
    world_matrix = obj.matrix_world.copy()
    obj.parent = parent
    obj.matrix_world = world_matrix
    obj[WORLD_MEMBER_FLAG] = True


def _set_active_uv_layer(mesh, layer_name):
    layer = mesh.uv_layers.get(layer_name)
    if layer is None:
        return
    try:
        mesh.uv_layers.active = layer
    except Exception:
        try:
            mesh.uv_layers.active_index = list(mesh.uv_layers).index(layer)
        except Exception:
            pass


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


def _reorder_uv_layers_for_godot(mesh, first_names):
    """Place SphereWorld runtime UVs in TEXCOORD_0 / TEXCOORD_1 order.

    Blender's glTF exporter writes UV layers as ordered TEXCOORD sets. Godot
    exposes the first sets as UV/UV2 and custom channels. The unified order is
    authoring UV, Surface IDs, then the two Scatter mask pairs. Extra artist UV
    maps are retained afterward.
    """
    snapshots = []
    active_name = mesh.uv_layers.active.name if mesh.uv_layers.active else None
    active_render_name = None

    for layer in mesh.uv_layers:
        values = [tuple(float(c) for c in item.uv) for item in layer.data]
        if getattr(layer, "active_render", False):
            active_render_name = layer.name
        snapshots.append((layer.name, values))

    expected_corners = len(mesh.loops)
    invalid_layers = [name for name, values in snapshots if len(values) != expected_corners]
    if invalid_layers:
        raise RuntimeError(
            "Export preparation stopped before modifying UV layers: invalid corner counts in "
            + ", ".join(invalid_layers)
        )

    by_name = {name: values for name, values in snapshots}
    ordered_names = []
    for name in first_names:
        if name in by_name and name not in ordered_names:
            ordered_names.append(name)
    for name, _values in snapshots:
        if name not in ordered_names:
            ordered_names.append(name)

    current_names = [layer.name for layer in mesh.uv_layers]
    if current_names != ordered_names:
        for layer in list(mesh.uv_layers):
            mesh.uv_layers.remove(layer)
        recreated = {}
        for name in ordered_names:
            layer = mesh.uv_layers.new(name=name)
            values = by_name[name]
            if len(values) != len(layer.data):
                raise RuntimeError(
                    f"UV layer {name} has {len(values)} stored values, "
                    f"but the mesh now has {len(layer.data)} corners."
                )
            for index, value in enumerate(values):
                layer.data[index].uv = value
            recreated[name] = layer
        if active_render_name in recreated:
            try:
                recreated[active_render_name].active_render = True
            except Exception:
                pass
        if active_name in recreated:
            try:
                mesh.uv_layers.active = recreated[active_name]
            except Exception:
                pass

    biome_layer = mesh.uv_layers.get(BIOME_UV_NAME)
    if biome_layer is not None:
        try:
            mesh.uv_layers.active = biome_layer
        except Exception:
            pass


def _enable_vertex_color_view(context):
    screen = getattr(context, "screen", None)
    if screen is None:
        return
    for area in screen.areas:
        if area.type != "VIEW_3D":
            continue
        try:
            shading = area.spaces.active.shading
            shading.type = "SOLID"
            shading.color_type = "VERTEX"
        except Exception:
            pass


def _select_only(context, objects, active=None):
    for obj in list(context.selected_objects):
        obj.select_set(False)
    for obj in objects:
        if obj.name in bpy.data.objects:
            obj.hide_set(False)
            obj.select_set(True)
    if active is not None and active.name in bpy.data.objects:
        context.view_layer.objects.active = active


# -----------------------------------------------------------------------------
# GEOMETRY CREATION
# -----------------------------------------------------------------------------


def _build_icosphere_geometry(radius, subdivisions, inward_normals=True):
    radius = float(radius)
    subdivisions = int(subdivisions)
    if radius <= 0.0:
        raise ValueError("Planet radius must be greater than zero")
    if not 1 <= subdivisions <= 8:
        raise ValueError("Icosphere subdivisions must be between 1 and 8")

    phi = (1.0 + math.sqrt(5.0)) * 0.5
    raw_vertices = [
        (-1, phi, 0), (1, phi, 0), (-1, -phi, 0), (1, -phi, 0),
        (0, -1, phi), (0, 1, phi), (0, -1, -phi), (0, 1, -phi),
        (phi, 0, -1), (phi, 0, 1), (-phi, 0, -1), (-phi, 0, 1),
    ]
    vertices = [Vector(v).normalized() * radius for v in raw_vertices]
    faces = [
        (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
        (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
        (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
        (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
    ]

    for _level in range(subdivisions):
        midpoint_cache = {}

        def midpoint_index(a, b):
            edge = (a, b) if a < b else (b, a)
            cached = midpoint_cache.get(edge)
            if cached is not None:
                return cached
            point = (vertices[a] + vertices[b]) * 0.5
            point.normalize()
            point *= radius
            index = len(vertices)
            vertices.append(point)
            midpoint_cache[edge] = index
            return index

        refined = []
        for a, b, c in faces:
            ab = midpoint_index(a, b)
            bc = midpoint_index(b, c)
            ca = midpoint_index(c, a)
            refined.extend(((a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)))
        faces = refined

    result_faces = []
    for a, b, c in faces:
        normal = (vertices[b] - vertices[a]).cross(vertices[c] - vertices[a])
        center = (vertices[a] + vertices[b] + vertices[c]) / 3.0
        points_outward = normal.dot(center) > 0.0
        if inward_normals:
            result_faces.append((a, c, b) if points_outward else (a, b, c))
        else:
            result_faces.append((a, b, c) if points_outward else (a, c, b))
    return [tuple(v) for v in vertices], result_faces


# -----------------------------------------------------------------------------
# BIOME PALETTE ENCODING AND PREVIEW
# -----------------------------------------------------------------------------


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, float(value)))


def _biome_color(settings, index):
    if not settings.biomes:
        return (1.0, 0.0, 1.0, 1.0)
    index = max(0, min(int(index), len(settings.biomes) - 1))
    return tuple(float(v) for v in settings.biomes[index].color)


def _palette_steps(settings):
    return max(2, min(64, int(settings.palette_steps)))


def _encode_biome_uv(source_index, target_index, blend, steps):
    source_index = max(0, min(BIOME_LIMIT - 1, int(source_index)))
    target_index = max(0, min(BIOME_LIMIT - 1, int(target_index)))
    blend = _clamp(blend)
    # Sample texel centres, not tile borders, to prevent linear filtering from
    # bleeding into the neighbouring target tile.
    in_tile = (0.5 + blend * (steps - 1)) / float(steps)
    u = (target_index + in_tile) / float(BIOME_LIMIT)
    v = (source_index + 0.5) / float(BIOME_LIMIT)
    return (u, v)


def _decode_biome_uv(uv, steps):
    u = _clamp(uv[0], 0.0, 1.0 - 1.0e-8)
    v = _clamp(uv[1], 0.0, 1.0 - 1.0e-8)
    source_index = min(BIOME_LIMIT - 1, int(v * BIOME_LIMIT))
    scaled_u = u * BIOME_LIMIT
    target_index = min(BIOME_LIMIT - 1, int(scaled_u))
    local = scaled_u - target_index
    blend = _clamp((local * steps - 0.5) / float(max(1, steps - 1)))
    return source_index, target_index, blend


def _mix_colors(a, b, factor):
    t = _clamp(factor)
    return tuple(float(a[i]) * (1.0 - t) + float(b[i]) * t for i in range(4))


def _biome_preview_color(settings, uv):
    source, target, blend = _decode_biome_uv(uv, _palette_steps(settings))
    if source >= len(settings.biomes):
        return (1.0, 0.0, 1.0, 1.0)
    if target >= len(settings.biomes):
        target = source
    return _mix_colors(_biome_color(settings, source), _biome_color(settings, target), blend)


def _mesh_domain_size(mesh, domain):
    """Return the expected attribute element count for a Blender mesh domain."""
    sizes = {
        "POINT": len(mesh.vertices),
        "EDGE": len(mesh.edges),
        "FACE": len(mesh.polygons),
        "CORNER": len(mesh.loops),
    }
    if domain not in sizes:
        raise ValueError(f"Unsupported mesh attribute domain: {domain}")
    return sizes[domain]


def _ensure_mesh_color_attribute(mesh, name, domain, default_color):
    attr = mesh.color_attributes.get(name)
    expected = _mesh_domain_size(mesh, domain)
    if attr is not None and (
        attr.domain != domain
        or attr.data_type != "FLOAT_COLOR"
        or len(attr.data) != expected
    ):
        # Blender can retain an attribute whose metadata is valid but whose
        # custom-data array no longer matches the mesh after external topology
        # edits or older addon operations. Recreate it rather than indexing stale data.
        mesh.color_attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.color_attributes.new(name=name, type="FLOAT_COLOR", domain=domain)
        for item in attr.data:
            item.color = default_color
    return attr


def _ensure_mesh_int_attribute(mesh, name, domain, default_value=0):
    attr = mesh.attributes.get(name)
    expected = _mesh_domain_size(mesh, domain)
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


def _ensure_mesh_biome_layers(mesh, settings):
    uv = mesh.uv_layers.get(BIOME_UV_NAME)
    expected = len(mesh.loops)
    if uv is not None and len(uv.data) != expected:
        # A UV layer with a stale corner count cannot be mapped reliably to the
        # new topology. Reinitialize it explicitly instead of failing later.
        mesh.uv_layers.remove(uv)
        uv = None
        mesh["swp_biome_uv_recreated_after_topology_change"] = True
    if uv is None:
        uv = mesh.uv_layers.new(name=BIOME_UV_NAME)
        default_uv = _encode_biome_uv(0, 0, 0.0, _palette_steps(settings))
        for item in uv.data:
            item.uv = default_uv
    preview = _ensure_mesh_color_attribute(
        mesh, BIOME_PREVIEW_ATTRIBUTE, "CORNER", _biome_color(settings, 0)
    )
    _set_active_uv_layer(mesh, BIOME_UV_NAME)
    return uv, preview


def _refresh_surface_id_preview(mesh):
    surface_id = _ensure_mesh_int_attribute(mesh, SURFACE_ID_ATTRIBUTE, "FACE", 0)
    preview = _ensure_mesh_color_attribute(
        mesh, SURFACE_ID_PREVIEW_ATTRIBUTE, "CORNER", SURFACE_ID_PREVIEW_COLORS[0]
    )
    for polygon in mesh.polygons:
        value = int(surface_id.data[polygon.index].value)
        value = max(0, min(len(SURFACE_ID_PREVIEW_COLORS) - 1, value))
        color = SURFACE_ID_PREVIEW_COLORS[value]
        for loop_index in polygon.loop_indices:
            preview.data[loop_index].color = color
    mesh.update()
    return preview


def _ensure_mesh_surface_layers(mesh):
    surface_id = _ensure_mesh_int_attribute(mesh, SURFACE_ID_ATTRIBUTE, "FACE", 0)
    tint = _ensure_mesh_color_attribute(mesh, SURFACE_TINT_ATTRIBUTE, "CORNER", (1.0, 1.0, 1.0, 1.0))
    masks = _ensure_mesh_color_attribute(mesh, SURFACE_MASK_ATTRIBUTE, "POINT", DEFAULT_MASK_COLOR)
    _refresh_surface_id_preview(mesh)
    return surface_id, tint, masks


def _refresh_biome_preview_for_mesh(mesh, settings):
    had_biome_uv = mesh.uv_layers.get(BIOME_UV_NAME) is not None
    uv, preview = _ensure_mesh_biome_layers(mesh, settings)
    if not had_biome_uv:
        mesh["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION
    expected = len(mesh.loops)
    uv_count = len(uv.data)
    preview_count = len(preview.data)
    if uv_count != expected or preview_count != expected:
        raise RuntimeError(
            f"Biome corner data mismatch on {mesh.name}: "
            f"UV={uv_count}, preview={preview_count}, mesh loops={expected}. "
            "The addon attempted to repair stale layers; if this persists, "
            "switch to Object Mode and use Refresh Biome Preview."
        )
    for loop_index in range(expected):
        preview.data[loop_index].color = _biome_preview_color(settings, uv.data[loop_index].uv)
    mesh.update()
    _set_active_color_attribute(mesh, BIOME_PREVIEW_ATTRIBUTE)


def _refresh_world_biome_preview(root, settings):
    count = 0
    for obj in get_world_mesh_objects(root):
        _refresh_biome_preview_for_mesh(obj.data, settings)
        count += 1
    root["swp_biome_preview_dirty"] = False
    return count


def _get_or_create_biome_matrix(root, settings):
    steps = _palette_steps(settings)
    size = BIOME_LIMIT * steps
    name = f"SW_BiomeMatrix_{root.name}"
    image = settings.palette_image
    if image is None or image.get(PALETTE_IMAGE_TAG, "") != root.name:
        image = bpy.data.images.new(
            name=name,
            width=size,
            height=size,
            alpha=True,
            float_buffer=True,
        )
        settings.palette_image = image
    elif tuple(image.size) != (size, size):
        image.scale(size, size)

    # Pixel order is bottom row to top row. Each matrix tile is 16 x 16 (or the
    # configured step count) and repeats the same horizontal gradient vertically.
    pixel_count = size * size
    pixels = [0.0] * (pixel_count * 4)
    for y in range(size):
        source_index = min(BIOME_LIMIT - 1, y // steps)
        source_color = _biome_color(settings, source_index) if source_index < len(settings.biomes) else (0.12, 0.12, 0.12, 1.0)
        for x in range(size):
            target_index = min(BIOME_LIMIT - 1, x // steps)
            target_color = _biome_color(settings, target_index) if target_index < len(settings.biomes) else (0.12, 0.12, 0.12, 1.0)
            t = (x % steps) / float(max(1, steps - 1))
            color = _mix_colors(source_color, target_color, t)
            offset = (y * size + x) * 4
            pixels[offset:offset + 4] = color
    image.pixels.foreach_set(pixels)
    image.update()
    image[PALETTE_IMAGE_TAG] = root.name
    image["swp_palette_layout"] = "8 source rows x 8 target columns; horizontal gradients"
    image["swp_palette_steps_per_pair"] = steps
    try:
        image.pack()
    except Exception:
        pass
    root["swp_biome_palette_image"] = image.name
    root["swp_biome_palette_size"] = size
    root["swp_biome_palette_steps"] = steps
    root["swp_biome_palette_dirty"] = False
    return image


def _sync_biome_metadata(root, mark_palette_dirty=False):
    settings = get_world_settings(root)
    if settings is None:
        return
    biome_data = []
    for index, item in enumerate(settings.biomes):
        biome_data.append({
            "index": index,
            "name": item.name,
            "color": [float(v) for v in item.color],
        })
    root["swp_schema_version"] = 2
    root["swp_biome_uv_layer"] = BIOME_UV_NAME
    root["swp_biome_preview_attribute"] = BIOME_PREVIEW_ATTRIBUTE
    root["swp_biome_palette_json"] = json.dumps(biome_data, ensure_ascii=False, separators=(",", ":"))
    root["swp_biome_palette_steps"] = _palette_steps(settings)
    if mark_palette_dirty:
        root["swp_biome_palette_dirty"] = True


def _initialize_world_settings(root, encoding_version=PALETTE_ENCODING_VERSION):
    settings = get_world_settings(root)
    if settings is None:
        raise RuntimeError("SphereWorld settings are unavailable. Disable and re-enable the addon.")
    if len(settings.biomes) == 0:
        for index, (name, color) in enumerate(DEFAULT_BIOMES):
            item = settings.biomes.add()
            item.name = name
            item.color = color
            item.position = 0.08 + index * (0.84 / max(1, len(DEFAULT_BIOMES) - 1))
    elif int(encoding_version) < PALETTE_ENCODING_VERSION:
        # A newly-created root may be wrapping meshes exported from the old 1D workflow.
        for index, item in enumerate(settings.biomes):
            item.position = 0.08 + index * (0.84 / max(1, len(settings.biomes) - 1))
    settings.active_biome_index = min(settings.active_biome_index, len(settings.biomes) - 1)
    settings.transition_target_index = min(1, len(settings.biomes) - 1)
    root["swp_palette_encoding_version"] = int(encoding_version)
    _sync_biome_metadata(root, mark_palette_dirty=True)


def _on_biome_value_changed(self, context):
    owner = getattr(self, "id_data", None)
    if owner is not None and _is_world_root(owner):
        try:
            _sync_biome_metadata(owner, mark_palette_dirty=True)
        except Exception:
            pass


def _legacy_u_to_matrix_uv(old_u, settings):
    """Convert one legacy 1D palette coordinate to the current matrix encoding."""
    if not settings.biomes:
        return _encode_biome_uv(0, 0, 0.0, _palette_steps(settings))
    ordered = sorted(
        [(index, item) for index, item in enumerate(settings.biomes)],
        key=lambda pair: float(getattr(pair[1], "position", pair[0] / max(1, len(settings.biomes) - 1))),
    )
    anchors = [(index, float(getattr(item, "position", index / max(1, len(ordered) - 1))))
               for index, item in ordered]
    old_u = _clamp(old_u)
    source = anchors[0][0]
    target = source
    blend = 0.0
    if old_u >= anchors[-1][1]:
        source = target = anchors[-1][0]
    elif old_u > anchors[0][1]:
        for left, right in zip(anchors[:-1], anchors[1:]):
            if left[1] <= old_u <= right[1]:
                source, target = left[0], right[0]
                blend = (old_u - left[1]) / max(1.0e-8, right[1] - left[1])
                if blend <= 1.0e-5:
                    target, blend = source, 0.0
                break
    return _encode_biome_uv(source, target, blend, _palette_steps(settings))


def _migrate_single_mesh_legacy_uv(mesh, settings):
    """Convert one mesh's 1D U-position data from addon 1.0.x."""
    uv = mesh.uv_layers.get(BIOME_UV_NAME)
    if uv is None:
        return 0
    expected = len(mesh.loops)
    if len(uv.data) != expected:
        raise RuntimeError(
            f"Cannot migrate legacy biome UV on {mesh.name}: "
            f"UV corners={len(uv.data)}, mesh loops={expected}. "
            "Switch to Object Mode and run Refresh Biome Preview."
        )
    changed = 0
    for item in uv.data:
        item.uv = _legacy_u_to_matrix_uv(item.uv.x, settings)
        changed += 1
    mesh["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION
    _refresh_biome_preview_for_mesh(mesh, settings)
    return changed


def _migrate_active_edit_mesh_legacy_uv(obj, settings):
    """Migrate the active legacy mesh through its live Edit Mode BMesh.

    Mesh datablocks can be stale while Blender is editing a live BMesh. Running
    the old Object-Mode migration in that state caused false CORNER data-length
    errors, so this path reads and writes the actual edit mesh.
    """
    mesh = obj.data
    if int(mesh.get("swp_palette_encoding_version", 1)) >= PALETTE_ENCODING_VERSION:
        return 0
    bm = bmesh.from_edit_mesh(mesh)
    uv_layer = bm.loops.layers.uv.get(BIOME_UV_NAME)
    if uv_layer is None:
        uv_layer = bm.loops.layers.uv.new(BIOME_UV_NAME)
        default_uv = _encode_biome_uv(0, 0, 0.0, _palette_steps(settings))
        for face in bm.faces:
            for loop in face.loops:
                loop[uv_layer].uv = default_uv
    preview_layer = _ensure_bmesh_float_color(bm, BIOME_PREVIEW_ATTRIBUTE)
    changed = 0
    for face in bm.faces:
        for loop in face.loops:
            loop[uv_layer].uv = _legacy_u_to_matrix_uv(loop[uv_layer].uv.x, settings)
            loop[preview_layer] = _biome_preview_color(settings, loop[uv_layer].uv)
            changed += 1
    bmesh.update_edit_mesh(mesh, loop_triangles=True, destructive=False)
    mesh["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION
    return changed


def _migrate_legacy_biome_uv(root, settings):
    """Convert only meshes explicitly still using the 1D palette encoding.

    A SphereWorld may contain meshes added at different addon versions, so the
    migration is tracked per mesh rather than assuming every UV layer in the
    world has the same encoding.
    """
    if not settings.biomes:
        for index, (name, color) in enumerate(DEFAULT_BIOMES):
            item = settings.biomes.add()
            item.name = name
            item.color = color
            item.position = 0.08 + index * (0.84 / max(1, len(DEFAULT_BIOMES) - 1))

    changed = 0
    old_meshes = 0
    for obj in get_world_mesh_objects(root):
        uv = obj.data.uv_layers.get(BIOME_UV_NAME)
        mesh_version = int(obj.data.get("swp_palette_encoding_version", 1))
        if uv is None:
            # Newly initialized meshes are already created with the current
            # encoding by _ensure_mesh_biome_layers; mark them explicitly.
            _ensure_mesh_biome_layers(obj.data, settings)
            obj.data["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION
            continue
        if mesh_version < PALETTE_ENCODING_VERSION:
            old_meshes += 1
            changed += _migrate_single_mesh_legacy_uv(obj.data, settings)
        else:
            obj.data["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION

    root["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION
    _sync_biome_metadata(root, mark_palette_dirty=bool(old_meshes))
    return changed


# -----------------------------------------------------------------------------
# MESH DATA / BMESH HELPERS
# -----------------------------------------------------------------------------


def _ensure_bmesh_float_color(bm, name):
    layer = bm.loops.layers.float_color.get(name)
    if layer is None:
        layer = bm.loops.layers.float_color.new(name)
    return layer


def _ensure_bmesh_uv(bm, name):
    layer = bm.loops.layers.uv.get(name)
    if layer is None:
        layer = bm.loops.layers.uv.new(name)
    return layer


def _ensure_bmesh_face_int(bm, name):
    layer = bm.faces.layers.int.get(name)
    if layer is None:
        layer = bm.faces.layers.int.new(name)
    return layer


def _apply_bmesh_edit(obj, context, callback):
    mesh = obj.data
    if context.mode == "EDIT_MESH":
        bm = bmesh.from_edit_mesh(mesh)
        result = callback(bm)
        bmesh.update_edit_mesh(mesh, loop_triangles=True, destructive=False)
    else:
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            result = callback(bm)
            bm.to_mesh(mesh)
            mesh.update()
        finally:
            bm.free()
    return result


def _ensure_mesh_world_data(mesh, settings):
    _ensure_surface_library(settings)
    _ensure_surface_mesh_data(mesh, settings)


def _create_base_planet_mesh(context, root, create_settings):
    radius = float(create_settings.planet_radius)
    subdivisions = int(create_settings.icosphere_subdivisions)
    inward_normals = bool(create_settings.inward_normals)
    smooth_shading = bool(create_settings.smooth_shading)
    vertices, faces = _build_icosphere_geometry(radius, subdivisions, inward_normals)
    mesh = bpy.data.meshes.new("SphereWorld_PlanetSurface_Mesh")
    try:
        mesh.from_pydata(vertices, [], faces)
        mesh.validate(verbose=False)
        mesh.update(calc_edges=True)
        for polygon in mesh.polygons:
            polygon.use_smooth = smooth_shading
        settings = get_world_settings(root)
        _ensure_mesh_world_data(mesh, settings)
        _refresh_biome_preview_for_mesh(mesh, settings)
        obj = bpy.data.objects.new("Planet_Surface", mesh)
        collection = root.users_collection[0] if root.users_collection else context.collection
        collection.objects.link(obj)
        obj.parent = root
        obj.matrix_world = root.matrix_world.copy()
        obj[WORLD_MEMBER_FLAG] = True
        obj["swp_geometry_role"] = "planet_surface"
        obj["swp_planet_radius_initial"] = radius
        obj["swp_icosphere_subdivisions_initial"] = subdivisions
        obj["swp_normals_inward"] = inward_normals
        root["swp_initial_planet_radius"] = radius
        root["swp_initial_icosphere_subdivisions"] = subdivisions
        root["swp_surface_mesh_name"] = obj.name
        return obj
    except Exception:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise


# -----------------------------------------------------------------------------
# WORLD GEOMETRY ANALYSIS
# -----------------------------------------------------------------------------


def _object_should_be_analyzed(obj):
    if obj.type != "MESH":
        return False
    if bool(obj.get(EXCLUDE_AREA_FLAG, False)) or bool(getattr(obj, "swp_exclude_from_area", False)):
        return False
    if _is_collision_helper_name(obj.name):
        return False
    return True


def analyze_world_geometry(context, root):
    if root is None or not _is_world_root(root):
        raise RuntimeError("No valid SphereWorld root was found")
    if context.mode != "OBJECT":
        raise RuntimeError("Switch to Object Mode before analyzing the world")

    depsgraph = context.evaluated_depsgraph_get()
    scale_length = _safe_float(context.scene.unit_settings.scale_length, 1.0)
    if scale_length <= 0.0:
        scale_length = 1.0
    area_scale = scale_length * scale_length

    total_area_bu2 = 0.0
    total_triangles = total_polygons = total_vertices = analyzed_objects = 0
    per_object = []
    bounds_min = Vector((float("inf"),) * 3)
    bounds_max = Vector((float("-inf"),) * 3)
    radial_min, radial_max = float("inf"), 0.0
    center = _root_center_world(root)
    excluded_collision = excluded_flagged = 0

    for source_obj in get_world_mesh_objects(root):
        if _is_collision_helper_name(source_obj.name):
            excluded_collision += 1
            continue
        if bool(source_obj.get(EXCLUDE_AREA_FLAG, False)) or bool(getattr(source_obj, "swp_exclude_from_area", False)):
            excluded_flagged += 1
            continue
        if not _object_should_be_analyzed(source_obj):
            continue

        evaluated_obj = source_obj.evaluated_get(depsgraph)
        evaluated_mesh = None
        try:
            evaluated_mesh = evaluated_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
            if evaluated_mesh is None:
                continue
            evaluated_mesh.calc_loop_triangles()
            matrix_world = evaluated_obj.matrix_world.copy()
            world_coords = [matrix_world @ vertex.co for vertex in evaluated_mesh.vertices]
            object_area = 0.0
            for triangle in evaluated_mesh.loop_triangles:
                p0, p1, p2 = (world_coords[i] for i in triangle.vertices)
                object_area += 0.5 * (p1 - p0).cross(p2 - p0).length

            used_vertices = {i for tri in evaluated_mesh.loop_triangles for i in tri.vertices}
            for index in used_vertices:
                point = world_coords[index]
                for axis in range(3):
                    bounds_min[axis] = min(bounds_min[axis], point[axis])
                    bounds_max[axis] = max(bounds_max[axis], point[axis])
                radial = (point - center).length
                radial_min = min(radial_min, radial)
                radial_max = max(radial_max, radial)

            triangles = len(evaluated_mesh.loop_triangles)
            polygons = len(evaluated_mesh.polygons)
            vertices_count = len(evaluated_mesh.vertices)
            total_area_bu2 += object_area
            total_triangles += triangles
            total_polygons += polygons
            total_vertices += vertices_count
            analyzed_objects += 1
            per_object.append({
                "object": source_obj.name,
                "area_m2": object_area * area_scale,
                "triangles": triangles,
                "polygons": polygons,
                "vertices": vertices_count,
            })
        finally:
            if evaluated_mesh is not None:
                evaluated_obj.to_mesh_clear()

    if analyzed_objects == 0:
        raise RuntimeError("The world contains no evaluated mesh surfaces to analyze")

    total_area_m2 = total_area_bu2 * area_scale
    dimensions_m = (bounds_max - bounds_min) * scale_length
    radial_min_m = radial_min * scale_length
    radial_max_m = radial_max * scale_length

    notes = [
        "Overlapping, internal, and duplicate surfaces are counted independently.",
        "This is geometric surface area, not the area of a 2D projection.",
    ]
    if excluded_collision:
        notes.append(f"Excluded {excluded_collision} collision helper mesh(es) (-colonly / legacy -col).")
    if excluded_flagged:
        notes.append(f"Excluded {excluded_flagged} mesh(es) marked to be excluded from analysis.")

    lines = [
        "SphereWorld Geometry Analysis",
        f"Calculated: {datetime.now().astimezone().isoformat(timespec='seconds')}",
        f"Surface area: {total_area_m2:.6f} m² ({total_area_m2 / 1_000_000.0:.6f} km²)",
        f"Area in Blender units: {total_area_bu2:.6f} BU²",
        f"Meshes: {analyzed_objects}",
        f"Vertices (evaluated): {total_vertices:,}",
        f"Polygons (evaluated): {total_polygons:,}",
        f"Triangles (evaluated): {total_triangles:,}",
        "",
        "World-space bounding dimensions (m):",
        f"X: {dimensions_m.x:.3f}",
        f"Y: {dimensions_m.y:.3f}",
        f"Z: {dimensions_m.z:.3f}",
        f"Distance from world root origin: {radial_min_m:.3f} .. {radial_max_m:.3f} m",
        "",
        "Per-object surface area:",
    ]
    for item in sorted(per_object, key=lambda value: value["area_m2"], reverse=True):
        lines.append(f"{item['object']}: {item['area_m2']:.6f} m² | {item['triangles']:,} tris")
    lines.extend(["", "Notes:"])
    lines.extend(f"- {note}" for note in notes)

    root["swp_analysis_area_m2"] = float(total_area_m2)
    root["swp_analysis_area_km2"] = float(total_area_m2 / 1_000_000.0)
    root["swp_analysis_area_bu2"] = float(total_area_bu2)
    root["swp_analysis_mesh_count"] = int(analyzed_objects)
    root["swp_analysis_vertex_count"] = int(total_vertices)
    root["swp_analysis_polygon_count"] = int(total_polygons)
    root["swp_analysis_triangle_count"] = int(total_triangles)
    root["swp_analysis_radial_min_m"] = float(radial_min_m)
    root["swp_analysis_radial_max_m"] = float(radial_max_m)
    root["swp_analysis_report"] = "\n".join(lines)
    root["swp_analysis_timestamp"] = datetime.now().astimezone().isoformat(timespec="seconds")
    root["swp_analysis_per_object_json"] = json.dumps(per_object, ensure_ascii=False, separators=(",", ":"))

    return {
        "area_m2": total_area_m2,
        "mesh_count": analyzed_objects,
        "vertices": total_vertices,
        "polygons": total_polygons,
        "triangles": total_triangles,
        "dimensions_m": dimensions_m,
        "radial_min_m": radial_min_m,
        "radial_max_m": radial_max_m,
    }


# -----------------------------------------------------------------------------
# SURFACE MASK PAINT WORKFLOW (RGBA, SINGLE CHANNEL AT A TIME)
# -----------------------------------------------------------------------------


def _ensure_surface_mask(mesh):
    attr = _ensure_mesh_color_attribute(mesh, SURFACE_MASK_ATTRIBUTE, "POINT", DEFAULT_MASK_COLOR)
    if len(attr.data) != len(mesh.vertices):
        raise RuntimeError(f"Surface mask point count mismatch on {mesh.name}")
    return attr


def _start_mask_paint(context, obj, mask_name):
    global _paint_session
    if mask_name not in MASK_CHANNELS:
        raise ValueError(f"Unknown surface mask: {mask_name}")
    if obj is None or obj.type != "MESH" or find_world_root_from_object(obj) is None:
        raise RuntimeError("Select a mesh belonging to a SphereWorld")
    if context.mode != "OBJECT":
        raise RuntimeError("Switch to Object Mode before starting a surface-mask paint session")
    if _paint_session is not None:
        previous = bpy.data.objects.get(_paint_session.get("object_name", ""))
        if previous is not None:
            _finish_mask_paint(previous)

    mask = _ensure_surface_mask(obj.data)
    proxy = obj.data.color_attributes.get(SURFACE_MASK_PROXY_ATTRIBUTE)
    if proxy is not None:
        obj.data.color_attributes.remove(proxy)
    proxy = obj.data.color_attributes.new(
        name=SURFACE_MASK_PROXY_ATTRIBUTE,
        type="FLOAT_COLOR",
        domain="POINT",
    )
    channel = MASK_CHANNELS[mask_name]
    for index in range(len(obj.data.vertices)):
        value = _clamp(mask.data[index].color[channel])
        proxy.data[index].color = (value, value, value, 1.0)
    _set_active_color_attribute(obj.data, SURFACE_MASK_PROXY_ATTRIBUTE)
    _paint_session = {"object_name": obj.name, "channel": channel, "mask_name": mask_name}

    paint = getattr(context.tool_settings, "vertex_paint", None)
    brush = getattr(paint, "brush", None) if paint else None
    if brush is not None:
        try:
            brush.color = (1.0, 1.0, 1.0)
            brush.secondary_color = (0.0, 0.0, 0.0)
        except Exception:
            pass
    bpy.ops.object.mode_set(mode="VERTEX_PAINT")
    _enable_vertex_color_view(context)


def _finish_mask_paint(obj):
    global _paint_session
    if _paint_session is None or obj is None or obj.name != _paint_session.get("object_name"):
        return False
    mesh = obj.data
    channel = int(_paint_session["channel"])
    mask = mesh.color_attributes.get(SURFACE_MASK_ATTRIBUTE)
    proxy = mesh.color_attributes.get(SURFACE_MASK_PROXY_ATTRIBUTE)
    if mask is not None and proxy is not None and len(mask.data) == len(mesh.vertices) == len(proxy.data):
        for index in range(len(mesh.vertices)):
            color = list(mask.data[index].color)
            color[channel] = _clamp(proxy.data[index].color[0])
            mask.data[index].color = tuple(color)
        mesh.color_attributes.remove(proxy)
        mesh.update()
    elif proxy is not None:
        mesh.color_attributes.remove(proxy)
    _set_active_color_attribute(mesh, SURFACE_MASK_ATTRIBUTE)
    _paint_session = None
    return True


def _paint_commit_timer():
    global _paint_session
    if _paint_session is None:
        return 0.5
    obj = bpy.data.objects.get(_paint_session.get("object_name", ""))
    if obj is None:
        _paint_session = None
        return 0.5
    if bpy.context.mode == "PAINT_VERTEX" and bpy.context.active_object == obj:
        return 0.25
    _finish_mask_paint(obj)
    return 0.5


# -----------------------------------------------------------------------------
# PROPERTY GROUPS
# -----------------------------------------------------------------------------


class SWP_CreateSettings(bpy.types.PropertyGroup):
    planet_radius: FloatProperty(name="Planet Radius", default=1000.0, min=0.001, max=100000000.0, precision=3)
    icosphere_subdivisions: IntProperty(name="Icosphere Subdivisions", default=5, min=1, max=8)
    inward_normals: BoolProperty(name="Inward-Facing Normals", default=True)
    smooth_shading: BoolProperty(name="Smooth Shading", default=True)
    use_cursor_location: BoolProperty(name="Place Center at 3D Cursor", default=False)


class SWP_BiomeEntry(bpy.types.PropertyGroup):
    name: StringProperty(name="Biome", default="Biome", update=_on_biome_value_changed)
    # Retained invisibly so existing 1.0.x files can migrate their old 1D UV values.
    position: FloatProperty(name="Legacy Palette U", default=0.5, min=0.0, max=1.0, options={"HIDDEN"})
    transition_width: FloatProperty(name="Legacy Transition Width", default=0.025, min=0.0, max=0.5, options={"HIDDEN"})
    color: FloatVectorProperty(
        name="Biome Color",
        subtype="COLOR",
        size=4,
        min=0.0,
        max=1.0,
        default=(0.3, 0.5, 0.3, 1.0),
        update=_on_biome_value_changed,
    )


class SWP_SurfaceEntry(bpy.types.PropertyGroup):
    name: StringProperty(name="Name", default="Surface")
    source_path: StringProperty(name="Source Texture", default="", options={"HIDDEN"})
    color: FloatVectorProperty(
        name="Preview Colour", subtype="COLOR", size=4,
        min=0.0, max=1.0, default=(0.5, 0.5, 0.5, 1.0)
    )


class SWP_WorldSettings(bpy.types.PropertyGroup):
    surfaces: CollectionProperty(type=SWP_SurfaceEntry)
    active_surface_index: IntProperty(name="Active Surface ID", default=0, min=0, max=63)
    surface_transition_width: FloatProperty(name="Transition Width", description="Total width of an automatic transition in metres", default=20.0, min=0.01, max=10000.0, unit="LENGTH")
    biomes: CollectionProperty(type=SWP_BiomeEntry)
    active_biome_index: IntProperty(name="Source Biome", default=0, min=0)
    transition_target_index: IntProperty(name="Target Biome", default=1, min=0)
    palette_steps: IntProperty(
        name="Samples per Gradient",
        description="Number of samples along each ordered biome-to-biome gradient",
        default=DEFAULT_PALETTE_STEPS,
        min=2,
        max=64,
        update=_on_biome_value_changed,
    )
    palette_image: PointerProperty(name="Generated Biome Matrix", type=bpy.types.Image)
    reference_palette_image: PointerProperty(name="Reference Palette Image", type=bpy.types.Image)
    # Retained for compatibility with the earlier 1D palette implementation.
    palette_width: IntProperty(name="Legacy Palette Width", default=256, min=8, max=4096, options={"HIDDEN"})
    palette_row: FloatProperty(name="Legacy Palette Row", default=0.5, min=0.0, max=1.0, options={"HIDDEN"})
    uv_layer_name: StringProperty(name="Biome UV Layer", default=BIOME_UV_NAME)
    transition_axis: EnumProperty(
        name="Gradient Axis",
        items=(("X", "World X", "Use world X coordinate"),
               ("Y", "World Y", "Use world Y coordinate"),
               ("Z", "World Z", "Use world Z coordinate")),
        default="X",
    )
    surface_slot: EnumProperty(name="Surface Slot", items=SURFACE_SLOT_ITEMS, default="0")
    surface_tint: FloatVectorProperty(
        name="Surface Tint",
        subtype="COLOR",
        size=4,
        min=0.0,
        max=1.0,
        default=(1.0, 1.0, 1.0, 1.0),
    )
    sample_u: FloatProperty(name="Sample U", default=0.5, min=0.0, max=1.0, precision=3)
    sample_v: FloatProperty(name="Sample V", default=0.5, min=0.0, max=1.0, precision=3)


# -----------------------------------------------------------------------------
# WORLD OPERATORS
# -----------------------------------------------------------------------------


class SWP_OT_CreatePlanet(bpy.types.Operator):
    bl_idname = "swp.create_planet"
    bl_label = "Create SphereWorld Planet"
    bl_description = "Create a world root and editable inward-facing icosphere mesh"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and find_world_root(context) is None

    def execute(self, context):
        create = context.scene.swp_create_settings
        collection = bpy.data.collections.new("SphereWorld")
        context.scene.collection.children.link(collection)
        root = bpy.data.objects.new("SphereWorld", None)
        collection.objects.link(root)
        root.empty_display_type = "SPHERE"
        root.empty_display_size = max(float(create.planet_radius) * 0.025, 1.0)
        root.show_name = True
        root[WORLD_ROOT_FLAG] = True
        root.location = context.scene.cursor.location.copy() if create.use_cursor_location else (0.0, 0.0, 0.0)
        try:
            _initialize_world_settings(root)
            obj = _create_base_planet_mesh(context, root, create)
            _get_or_create_biome_matrix(root, get_world_settings(root))
            _sync_biome_metadata(root)
        except Exception as exc:
            for item in list(collection.objects):
                bpy.data.objects.remove(item, do_unlink=True)
            if collection.name in bpy.data.collections:
                bpy.data.collections.remove(collection)
            self.report({"ERROR"}, f"Could not create planet: {exc}")
            return {"CANCELLED"}
        _select_only(context, [obj], obj)
        _enable_vertex_color_view(context)
        self.report({"INFO"}, f"Created editable planet: {len(obj.data.vertices):,} vertices, {len(obj.data.polygons):,} polygons")
        return {"FINISHED"}


class SWP_OT_AddBasePlanetMesh(bpy.types.Operator):
    bl_idname = "swp.add_base_planet_mesh"
    bl_label = "Create Base Planet Mesh"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = find_world_root(context)
        return context.mode == "OBJECT" and root is not None and not get_world_mesh_objects(root)

    def execute(self, context):
        root = find_world_root(context)
        try:
            _initialize_world_settings(root)
            obj = _create_base_planet_mesh(context, root, context.scene.swp_create_settings)
            _get_or_create_biome_matrix(root, get_world_settings(root))
        except Exception as exc:
            self.report({"ERROR"}, f"Could not create base mesh: {exc}")
            return {"CANCELLED"}
        _select_only(context, [obj], obj)
        _enable_vertex_color_view(context)
        return {"FINISHED"}


class SWP_OT_CreateWorld(bpy.types.Operator):
    bl_idname = "swp.create_world"
    bl_label = "Create World from Selection"
    bl_description = "Create a SphereWorld root and parent selected meshes without changing their world transforms"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and bool(_get_selected_meshes(context)) and find_world_root(context) is None

    def execute(self, context):
        meshes = _get_selected_meshes(context)
        collection = bpy.data.collections.new("SphereWorld")
        context.scene.collection.children.link(collection)
        root = bpy.data.objects.new("SphereWorld", None)
        collection.objects.link(root)
        root.empty_display_type = "SPHERE"
        root.empty_display_size = 25.0
        root.show_name = True
        root[WORLD_ROOT_FLAG] = True
        try:
            legacy_meshes = []
            for obj in meshes:
                had_biome_uv = obj.data.uv_layers.get(BIOME_UV_NAME) is not None
                mesh_version = int(obj.data.get("swp_palette_encoding_version", 1))
                if had_biome_uv and mesh_version < PALETTE_ENCODING_VERSION:
                    legacy_meshes.append(obj)
            _initialize_world_settings(
                root,
                encoding_version=1 if legacy_meshes else PALETTE_ENCODING_VERSION,
            )
            for obj in meshes:
                _preserve_world_parent(obj, root)
                _ensure_mesh_world_data(obj.data, get_world_settings(root))
                if obj not in legacy_meshes:
                    obj.data["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION
            _migrate_legacy_biome_uv(root, get_world_settings(root))
            for obj in meshes:
                _refresh_biome_preview_for_mesh(obj.data, get_world_settings(root))
            _get_or_create_biome_matrix(root, get_world_settings(root))
        except Exception as exc:
            self.report({"ERROR"}, f"Could not create world: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Created SphereWorld containing {len(meshes)} mesh(es)")
        return {"FINISHED"}


class SWP_OT_AddSelectedMeshes(bpy.types.Operator):
    bl_idname = "swp.add_selected_meshes"
    bl_label = "Add Selected Meshes"
    bl_description = "Add selected meshes to the active SphereWorld without changing their world transforms"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = find_world_root(context)
        return context.mode == "OBJECT" and root is not None and any(
            obj.type == "MESH" and find_world_root_from_object(obj) != root for obj in context.selected_objects
        )

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        _migrate_legacy_biome_uv(root, settings)
        added = []
        for obj in _get_selected_meshes(context):
            if find_world_root_from_object(obj) == root:
                continue
            old_mesh_encoding = int(obj.data.get("swp_palette_encoding_version", 1))
            has_biome_uv = obj.data.uv_layers.get(BIOME_UV_NAME) is not None
            _preserve_world_parent(obj, root)
            _ensure_mesh_world_data(obj.data, settings)
            # External meshes may carry the old 1D mapping. New/no-UV meshes
            # are initialized directly in the current matrix format.
            if has_biome_uv and old_mesh_encoding < PALETTE_ENCODING_VERSION:
                _migrate_single_mesh_legacy_uv(obj.data, settings)
            else:
                obj.data["swp_palette_encoding_version"] = PALETTE_ENCODING_VERSION
            _refresh_biome_preview_for_mesh(obj.data, settings)
            added.append(obj)
        self.report({"INFO"}, f"Added {len(added)} mesh(es) to {root.name}")
        return {"FINISHED"}


class SWP_OT_AnalyzeWorld(bpy.types.Operator):
    bl_idname = "swp.analyze_world"
    bl_label = "Analyze World Geometry"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and find_world_root(context) is not None

    def execute(self, context):
        try:
            result = analyze_world_geometry(context, find_world_root(context))
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Surface area: {_format_area(result['area_m2'])}; {result['triangles']:,} triangles")
        return {"FINISHED"}


class SWP_OT_ShowAnalysisReport(bpy.types.Operator):
    bl_idname = "swp.show_analysis_report"
    bl_label = "Write Full Analysis Report"
    bl_description = "Write the latest analysis report into a Blender Text datablock"

    @classmethod
    def poll(cls, context):
        root = find_world_root(context)
        return root is not None and bool(root.get("swp_analysis_report", ""))

    def execute(self, context):
        root = find_world_root(context)
        text_name = f"{root.name}_Geometry_Analysis.txt"
        block = bpy.data.texts.get(text_name) or bpy.data.texts.new(text_name)
        block.clear()
        block.write(str(root.get("swp_analysis_report", "No report available.")))
        self.report({"INFO"}, f"Report written to Text datablock: {text_name}")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# BIOME OPERATORS
# -----------------------------------------------------------------------------


class SWP_OT_AddBiome(bpy.types.Operator):
    bl_idname = "swp.add_biome"
    bl_label = "Add Biome"
    bl_description = "Add a biome to the 8 x 8 transition matrix"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        return context.mode == "OBJECT" and root is not None and settings is not None and len(settings.biomes) < BIOME_LIMIT

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        _migrate_legacy_biome_uv(root, settings)
        index = len(settings.biomes)
        item = settings.biomes.add()
        item.name = f"Biome {index + 1:02d}"
        item.color = DEFAULT_EXTRA_BIOME_COLORS[index - len(DEFAULT_BIOMES)] if index >= len(DEFAULT_BIOMES) else DEFAULT_BIOMES[index][1]
        settings.active_biome_index = index
        settings.transition_target_index = max(0, index - 1)
        _sync_biome_metadata(root, mark_palette_dirty=True)
        try:
            _get_or_create_biome_matrix(root, settings)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not regenerate palette: {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


def _remap_biome_uvs_after_removal(root, settings, removed_index, old_biome_count):
    steps = _palette_steps(settings)
    for obj in get_world_mesh_objects(root):
        uv = obj.data.uv_layers.get(BIOME_UV_NAME)
        if uv is None:
            continue
        for item in uv.data:
            source, target, blend = _decode_biome_uv(item.uv, steps)
            if source >= old_biome_count:
                source = old_biome_count - 1
            if target >= old_biome_count:
                target = source
            if source == removed_index:
                source = min(removed_index, len(settings.biomes) - 1)
            elif source > removed_index:
                source -= 1
            if target == removed_index:
                target = source
            elif target > removed_index:
                target -= 1
            item.uv = _encode_biome_uv(source, target, blend, steps)
        _refresh_biome_preview_for_mesh(obj.data, settings)


class SWP_OT_RemoveBiome(bpy.types.Operator):
    bl_idname = "swp.remove_biome"
    bl_label = "Remove Biome"
    bl_description = "Remove active biome and remap existing face UV assignments"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        return context.mode == "OBJECT" and settings is not None and len(settings.biomes) > 1

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        _migrate_legacy_biome_uv(root, settings)
        old_count = len(settings.biomes)
        removed = max(0, min(settings.active_biome_index, old_count - 1))
        settings.biomes.remove(removed)
        _remap_biome_uvs_after_removal(root, settings, removed, old_count)
        settings.active_biome_index = max(0, min(removed, len(settings.biomes) - 1))
        settings.transition_target_index = max(0, min(settings.transition_target_index, len(settings.biomes) - 1))
        _sync_biome_metadata(root, mark_palette_dirty=True)
        _get_or_create_biome_matrix(root, settings)
        self.report({"WARNING"}, "Biome removed. Existing references were remapped to the remaining biomes.")
        return {"FINISHED"}


class SWP_OT_GenerateBiomeMatrix(bpy.types.Operator):
    bl_idname = "swp.generate_biome_matrix"
    bl_label = "Generate 8 x 8 Biome Matrix"
    bl_description = "Generate a square matrix containing all ordered biome-to-biome gradients"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and find_world_root(context) is not None

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        try:
            _migrate_legacy_biome_uv(root, settings)
            _sync_biome_metadata(root)
            image = _get_or_create_biome_matrix(root, settings)
            count = _refresh_world_biome_preview(root, settings)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not generate matrix: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Generated {image.name}: {image.size[0]} x {image.size[1]}; refreshed {count} mesh(es)")
        _enable_vertex_color_view(context)
        return {"FINISHED"}


class SWP_OT_LoadReferencePalette(bpy.types.Operator):
    bl_idname = "swp.load_reference_palette"
    bl_label = "Load Reference Palette Image"
    bl_description = "Load an image as a visual reference for choosing biome colours"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype="FILE_PATH")
    filter_glob: StringProperty(default="*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.exr;*.bmp", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return find_world_root(context) is not None

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        root = find_world_root(context)
        try:
            image = bpy.data.images.load(self.filepath, check_existing=True)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not load palette reference: {exc}")
            return {"CANCELLED"}
        get_world_settings(root).reference_palette_image = image
        self.report({"INFO"}, f"Loaded reference image: {image.name}. Use it to pick biome colours.")
        return {"FINISHED"}


class SWP_OT_SampleBiomeColor(bpy.types.Operator):
    bl_idname = "swp.sample_biome_color"
    bl_label = "Sample Reference Colour"
    bl_description = "Sample the reference image at the specified normalized UV and apply it to the active biome"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        return settings is not None and settings.reference_palette_image is not None and bool(settings.biomes)

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        image = settings.reference_palette_image
        width, height = image.size[:]
        if width < 1 or height < 1:
            self.report({"ERROR"}, "Reference image is empty")
            return {"CANCELLED"}
        x = max(0, min(width - 1, int(_clamp(settings.sample_u) * (width - 1))))
        y = max(0, min(height - 1, int(_clamp(settings.sample_v) * (height - 1))))
        offset = (y * width + x) * 4
        pixels = image.pixels
        color = tuple(float(pixels[offset + i]) for i in range(4))
        index = max(0, min(settings.active_biome_index, len(settings.biomes) - 1))
        settings.biomes[index].color = color
        _sync_biome_metadata(root, mark_palette_dirty=True)
        self.report({"INFO"}, f"Sampled colour from {image.name} at ({x}, {y})")
        return {"FINISHED"}


class SWP_OT_AssignBiome(bpy.types.Operator):
    bl_idname = "swp.assign_biome"
    bl_label = "Assign Active Biome"
    bl_description = "Assign the active biome to selected faces in Edit Mode or all faces in Object Mode"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and find_world_root_for_object_context(obj, context) is not None and context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        obj = context.active_object
        root = find_world_root_from_object(obj)
        settings = get_world_settings(root)
        try:
            if context.mode == "EDIT_MESH":
                _migrate_active_edit_mesh_legacy_uv(obj, settings)
            else:
                _migrate_legacy_biome_uv(root, settings)
            source = max(0, min(settings.active_biome_index, len(settings.biomes) - 1))
            uv_value = _encode_biome_uv(source, source, 0.0, _palette_steps(settings))
            color = _biome_color(settings, source)

            def edit(bm):
                uv_layer = _ensure_bmesh_uv(bm, BIOME_UV_NAME)
                color_layer = _ensure_bmesh_float_color(bm, BIOME_PREVIEW_ATTRIBUTE)
                faces = [face for face in bm.faces if face.select] if context.mode == "EDIT_MESH" else list(bm.faces)
                if not faces:
                    return 0
                for face in faces:
                    for loop in face.loops:
                        loop[uv_layer].uv = uv_value
                        loop[color_layer] = color
                return len(faces)

            count = _apply_bmesh_edit(obj, context, edit)
            if count == 0:
                self.report({"WARNING"}, "No faces selected")
                return {"CANCELLED"}
            _set_active_color_attribute(obj.data, BIOME_PREVIEW_ATTRIBUTE)
            _set_active_uv_layer(obj.data, BIOME_UV_NAME)
            _sync_biome_metadata(root)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not assign biome: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Assigned {settings.biomes[source].name} to {count} face(s)")
        return {"FINISHED"}


class SWP_OT_AssignBiomeTransition(bpy.types.Operator):
    bl_idname = "swp.assign_biome_transition"
    bl_label = "Gradient Active to Target"
    bl_description = "Apply an active-to-target biome gradient over selected faces along a world axis"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and context.mode == "EDIT_MESH" and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        obj = context.active_object
        root = find_world_root_from_object(obj)
        settings = get_world_settings(root)
        source = max(0, min(settings.active_biome_index, len(settings.biomes) - 1))
        target = max(0, min(settings.transition_target_index, len(settings.biomes) - 1))
        if source == target:
            self.report({"ERROR"}, "Choose a different target biome")
            return {"CANCELLED"}
        axis_index = {"X": 0, "Y": 1, "Z": 2}[settings.transition_axis]
        steps = _palette_steps(settings)
        try:
            if context.mode == "EDIT_MESH":
                _migrate_active_edit_mesh_legacy_uv(obj, settings)
            else:
                _migrate_legacy_biome_uv(root, settings)

            def edit(bm):
                uv_layer = _ensure_bmesh_uv(bm, BIOME_UV_NAME)
                color_layer = _ensure_bmesh_float_color(bm, BIOME_PREVIEW_ATTRIBUTE)
                faces = [face for face in bm.faces if face.select]
                if not faces:
                    return 0
                selected_loops = [loop for face in faces for loop in face.loops]
                coords = [obj.matrix_world @ loop.vert.co for loop in selected_loops]
                lo = min(point[axis_index] for point in coords)
                hi = max(point[axis_index] for point in coords)
                span = hi - lo
                for loop, point in zip(selected_loops, coords):
                    blend = 0.5 if span <= 1.0e-8 else _clamp((point[axis_index] - lo) / span)
                    uv = _encode_biome_uv(source, target, blend, steps)
                    loop[uv_layer].uv = uv
                    loop[color_layer] = _mix_colors(_biome_color(settings, source), _biome_color(settings, target), blend)
                return len(faces)

            count = _apply_bmesh_edit(obj, context, edit)
            if count == 0:
                self.report({"WARNING"}, "No faces selected")
                return {"CANCELLED"}
            _set_active_color_attribute(obj.data, BIOME_PREVIEW_ATTRIBUTE)
            _set_active_uv_layer(obj.data, BIOME_UV_NAME)
            _sync_biome_metadata(root)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not apply biome gradient: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Applied {settings.biomes[source].name} → {settings.biomes[target].name} on {count} face(s)")
        return {"FINISHED"}


class SWP_OT_RefreshBiomePreview(bpy.types.Operator):
    bl_idname = "swp.refresh_biome_preview"
    bl_label = "Refresh Biome Preview"
    bl_description = "Recalculate mesh colour attributes from biome UVs and current biome colours"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and find_world_root(context) is not None

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        try:
            _migrate_legacy_biome_uv(root, settings)
            _sync_biome_metadata(root)
            image = _get_or_create_biome_matrix(root, settings)
            count = _refresh_world_biome_preview(root, settings)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not refresh biome preview: {exc}")
            return {"CANCELLED"}
        _enable_vertex_color_view(context)
        self.report({"INFO"}, f"Biome preview updated on {count} mesh(es); palette is {image.size[0]} x {image.size[1]}")
        return {"FINISHED"}


class SWP_OT_SelectBiomeFaces(bpy.types.Operator):
    bl_idname = "swp.select_biome_faces"
    bl_label = "Select Faces of Active Biome"
    bl_description = "Select faces whose UV data describes the active biome without a transition"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and context.mode == "EDIT_MESH" and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        obj = context.active_object
        root = find_world_root_from_object(obj)
        settings = get_world_settings(root)
        try:
            _migrate_active_edit_mesh_legacy_uv(obj, settings)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not upgrade biome data: {exc}")
            return {"CANCELLED"}
        target_biome = max(0, min(settings.active_biome_index, len(settings.biomes) - 1))
        steps = _palette_steps(settings)

        def edit(bm):
            uv_layer = bm.loops.layers.uv.get(BIOME_UV_NAME)
            if uv_layer is None:
                return 0
            count = 0
            for face in bm.faces:
                decoded = [_decode_biome_uv(loop[uv_layer].uv, steps) for loop in face.loops]
                pure = all(src == target_biome and dst == target_biome for src, dst, blend in decoded)
                if pure:
                    face.select_set(True)
                    count += 1
                else:
                    face.select_set(False)
            bm.select_flush_mode()
            return count

        count = _apply_bmesh_edit(obj, context, edit)
        self.report({"INFO"}, f"Selected {count} face(s) assigned to {settings.biomes[target_biome].name}")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# SURFACE DATA OPERATORS
# -----------------------------------------------------------------------------


class SWP_OT_AssignSurfaceID(bpy.types.Operator):
    bl_idname = "swp.assign_surface_id"
    bl_label = "Assign Surface ID"
    bl_description = "Assign the selected semantic surface slot to selected faces or the whole mesh"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and find_world_root_for_object_context(obj, context) is not None and context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        obj = context.active_object
        settings = get_world_settings(find_world_root_from_object(obj))
        value = int(settings.surface_slot)

        def edit(bm):
            layer = _ensure_bmesh_face_int(bm, SURFACE_ID_ATTRIBUTE)
            preview_layer = _ensure_bmesh_float_color(bm, SURFACE_ID_PREVIEW_ATTRIBUTE)
            preview_color = SURFACE_ID_PREVIEW_COLORS[max(0, min(len(SURFACE_ID_PREVIEW_COLORS) - 1, value))]
            faces = [face for face in bm.faces if face.select] if context.mode == "EDIT_MESH" else list(bm.faces)
            for face in faces:
                face[layer] = value
                for loop in face.loops:
                    loop[preview_layer] = preview_color
            return len(faces)

        try:
            count = _apply_bmesh_edit(obj, context, edit)
            _set_active_color_attribute(obj.data, SURFACE_ID_PREVIEW_ATTRIBUTE)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not assign surface ID: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Assigned Surface ID {value} to {count} face(s)")
        return {"FINISHED"}


class SWP_OT_ApplySurfaceTint(bpy.types.Operator):
    bl_idname = "swp.apply_surface_tint"
    bl_label = "Apply Tint"
    bl_description = "Apply the selected tint colour to selected face corners or the whole mesh"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and find_world_root_for_object_context(obj, context) is not None and context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        obj = context.active_object
        settings = get_world_settings(find_world_root_from_object(obj))
        color = tuple(float(v) for v in settings.surface_tint)

        def edit(bm):
            layer = _ensure_bmesh_float_color(bm, SURFACE_TINT_ATTRIBUTE)
            faces = [face for face in bm.faces if face.select] if context.mode == "EDIT_MESH" else list(bm.faces)
            for face in faces:
                for loop in face.loops:
                    loop[layer] = color
            return len(faces)

        try:
            count = _apply_bmesh_edit(obj, context, edit)
            _set_active_color_attribute(obj.data, SURFACE_TINT_ATTRIBUTE)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not apply tint: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Applied tint to {count} face(s)")
        return {"FINISHED"}


class SWP_OT_ShowColorAttribute(bpy.types.Operator):
    bl_idname = "swp.show_color_attribute"
    bl_label = "Show Colour Attribute"
    bl_description = "Make a SphereWorld colour attribute active in the solid viewport"
    bl_options = {"REGISTER", "UNDO"}

    attribute_name: StringProperty(default=BIOME_PREVIEW_ATTRIBUTE)

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        obj = context.active_object
        root = find_world_root_from_object(obj)
        settings = get_world_settings(root)
        name = self.attribute_name
        try:
            if name == BIOME_PREVIEW_ATTRIBUTE:
                if context.mode == "OBJECT":
                    if int(root.get("swp_palette_encoding_version", 1)) < PALETTE_ENCODING_VERSION:
                        _migrate_legacy_biome_uv(root, settings)
                    _refresh_biome_preview_for_mesh(obj.data, settings)
                elif obj.data.color_attributes.get(name) is None:
                    raise RuntimeError("Refresh the biome preview in Object Mode first")
            elif name == SURFACE_ID_PREVIEW_ATTRIBUTE:
                if context.mode == "OBJECT":
                    _refresh_surface_id_preview(obj.data)
                elif obj.data.color_attributes.get(name) is None:
                    raise RuntimeError("Surface ID preview is missing; switch to Object Mode and refresh it")
            elif name == SURFACE_TINT_ATTRIBUTE:
                _ensure_mesh_color_attribute(obj.data, name, "CORNER", (1.0, 1.0, 1.0, 1.0))
            elif name == SURFACE_MASK_ATTRIBUTE:
                _ensure_surface_mask(obj.data)
            else:
                raise RuntimeError(f"Unsupported preview attribute: {name}")
            _set_active_color_attribute(obj.data, name)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Viewport now displays {name}")
        return {"FINISHED"}


class SWP_OT_PaintSurfaceMask(bpy.types.Operator):
    bl_idname = "swp.paint_surface_mask"
    bl_label = "Paint Surface Mask"
    bl_description = "Enter Vertex Paint with one RGBA mask channel shown as grayscale; channel is merged on exit"
    bl_options = {"REGISTER", "UNDO"}

    mask_name: StringProperty(default="grass")

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return context.mode == "OBJECT" and obj is not None and obj.type == "MESH" and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        try:
            _start_mask_paint(context, context.active_object, self.mask_name)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Painting {self.mask_name}; changes merge into {SURFACE_MASK_ATTRIBUTE} when you leave Vertex Paint")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# EXPORT AND COLLISION HELPERS
# -----------------------------------------------------------------------------


class SWP_OT_PrepareExport(bpy.types.Operator):
    bl_idname = "swp.prepare_export"
    bl_label = "Prepare for Godot Export"
    bl_description = "Ensure world attributes, biome palette and metadata are ready; select world meshes for export"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and find_world_root(context) is not None

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        meshes = get_world_mesh_objects(root)
        if not meshes:
            collision_only = get_world_collision_mesh_objects(root)
            if collision_only:
                self.report({"ERROR"}, "No render/source meshes found. The only world mesh(es) are marked -colonly or legacy -col. Restore the render/source mesh name if it was marked accidentally; create collision geometry with 'Create -colonly Collision Copy'.")
            else:
                self.report({"ERROR"}, "No exportable world meshes found. Check the SphereWorld root, object parenting and linked collections.")
            return {"CANCELLED"}
        try:
            _migrate_legacy_biome_uv(root, settings)
            for obj in meshes:
                _ensure_mesh_world_data(obj.data, settings)
                _refresh_biome_preview_for_mesh(obj.data, settings)
                _prepare_runtime_surface_uv(obj.data)
                _set_active_uv_layer(obj.data, BIOME_UV_NAME)
                # COLOR_0 remains the legacy RGBA material-mask channel.
                # New biome/surface selection is carried by UV and UV2.
                _set_active_color_attribute(obj.data, SURFACE_MASK_ATTRIBUTE)
            _get_or_create_biome_matrix(root, settings)
            _sync_biome_metadata(root)
            root["swp_export_prepared"] = True
            root["swp_export_prepare_timestamp"] = datetime.now().astimezone().isoformat(timespec="seconds")
        except Exception as exc:
            self.report({"ERROR"}, f"Export preparation failed: {exc}")
            return {"CANCELLED"}
        collision_meshes = get_world_collision_mesh_objects(root)
        export_objects = meshes + collision_meshes
        _select_only(context, export_objects, meshes[0])
        self.report({"INFO"}, f"Prepared {len(meshes)} source mesh(es); selected {len(collision_meshes)} collision helper(s) too for GLB export.")
        return {"FINISHED"}


class SWP_OT_AddCollisionSuffix(bpy.types.Operator):
    bl_idname = "swp.add_collision_suffix"
    bl_label = "Create -colonly Collision Copy"
    bl_description = "Create a separate collision-only mesh copy. Godot removes its visual mesh on import; the original stays visible."
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sources = [
            obj for obj in context.selected_objects
            if obj.type == "MESH" and not _is_collision_helper_name(obj.name)
        ]
        if not sources:
            self.report({"WARNING"}, "Select one or more render meshes without a collision suffix.")
            return {"CANCELLED"}

        created = []
        try:
            for source in sources:
                base_name = source.name
                candidate = f"{base_name}{COLLISION_SUFFIX}"
                suffix_index = 1
                while bpy.data.objects.get(candidate) is not None:
                    candidate = f"{base_name}_{suffix_index:03d}{COLLISION_SUFFIX}"
                    suffix_index += 1

                collision_obj = source.copy()
                collision_obj.data = source.data.copy()
                collision_obj.name = candidate
                collision_obj.data.name = f"{candidate}_Mesh"
                collision_obj["swp_collision_copy"] = True
                collision_obj["swp_collision_source"] = source.name_full
                collision_obj["swp_collision_suffix_version"] = 2
                created.append(collision_obj)

                source_world = source.matrix_world.copy()
                linked_collections = list(source.users_collection)
                if not linked_collections:
                    raise RuntimeError(f"{source.name}: source mesh has no collection to link the collision copy.")
                for collection in linked_collections:
                    collection.objects.link(collision_obj)
                collision_obj.parent = source.parent
                collision_obj.matrix_world = source_world
        except Exception as exc:
            # Roll back only copies created by this invocation; source objects and meshes are untouched.
            for duplicate in created:
                mesh_data = duplicate.data if duplicate.type == "MESH" else None
                bpy.data.objects.remove(duplicate, do_unlink=True)
                if mesh_data is not None and mesh_data.users == 0:
                    bpy.data.meshes.remove(mesh_data)
            self.report({"ERROR"}, f"Could not create collision copies: {exc}")
            return {"CANCELLED"}

        _select_only(context, created, created[0])
        self.report({"INFO"}, f"Created {len(created)} separate -colonly collision-only copy/copies. Original meshes remain unchanged.")
        return {"FINISHED"}


class SWP_OT_ConvertLegacyCollisionSuffix(bpy.types.Operator):
    bl_idname = "swp.convert_legacy_collision_suffix"
    bl_label = "Convert Legacy -col Copies"
    bl_description = "Rename selected SphereWorld collision copies from -col to -colonly; skips unmarked objects to protect original meshes."
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        converted = 0
        skipped_unmarked = 0
        for obj in context.selected_objects:
            if obj.type != "MESH" or _collision_suffix_for_name(obj.name) != LEGACY_COLLISION_SUFFIX:
                continue
            # 1.3.1 collision duplicates carry this flag. Older objects without it
            # may actually be the original source mesh renamed by the old tool.
            if not bool(obj.get("swp_collision_copy", False)):
                skipped_unmarked += 1
                continue

            base_name = obj.name[:-len(LEGACY_COLLISION_SUFFIX)]
            candidate = f"{base_name}{COLLISION_SUFFIX}"
            suffix_index = 1
            while bpy.data.objects.get(candidate) not in (None, obj):
                candidate = f"{base_name}_{suffix_index:03d}{COLLISION_SUFFIX}"
                suffix_index += 1
            obj.name = candidate
            obj["swp_collision_suffix_version"] = 2
            converted += 1

        if converted and skipped_unmarked:
            self.report({"WARNING"}, f"Converted {converted} copy/copies. Skipped {skipped_unmarked} unmarked -col mesh(es) because they may be original source meshes.")
        elif converted:
            self.report({"INFO"}, f"Converted {converted} legacy collision copy/copies to -colonly.")
        elif skipped_unmarked:
            self.report({"WARNING"}, f"Skipped {skipped_unmarked} unmarked -col mesh(es). Confirm they are copies before renaming them.")
        else:
            self.report({"INFO"}, "No selected legacy -col collision copies found.")
        return {"FINISHED"}


class SWP_OT_RemoveCollisionSuffix(bpy.types.Operator):
    bl_idname = "swp.remove_collision_suffix"
    bl_label = "Remove Collision Suffix"
    bl_description = "Remove -colonly or legacy -col from selected objects; does not delete them."
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        changed = 0
        for obj in context.selected_objects:
            if obj.type != "MESH":
                continue
            suffix = _collision_suffix_for_name(obj.name)
            if suffix is not None:
                obj.name = obj.name[:-len(suffix)]
                changed += 1
        self.report({"INFO"}, f"Removed collision suffix from {changed} mesh(es)")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# UI
# -----------------------------------------------------------------------------


class SWP_UL_Biomes(bpy.types.UIList):
    bl_idname = "SWP_UL_biomes"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index, flt_flag=0):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)
            row.prop(item, "color", text="")
            row.prop(item, "name", text="", emboss=False)
            row.label(text=f"{index + 1}/8")
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.prop(item, "color", text="")


class SWP_PT_MainPanel(bpy.types.Panel):
    bl_label = "SphereWorld"
    bl_idname = "SWP_PT_main_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):
        layout = self.layout
        root = find_world_root(context)

        if root is None:
            create = layout.box()
            create.label(text="Create Planet Geometry", icon="MESH_ICOSPHERE")
            scene_settings = getattr(context.scene, "swp_create_settings", None)
            if scene_settings is not None:
                create.prop(scene_settings, "planet_radius")
                create.prop(scene_settings, "icosphere_subdivisions")
                create.prop(scene_settings, "inward_normals")
                create.prop(scene_settings, "smooth_shading")
                create.prop(scene_settings, "use_cursor_location")
            create.operator("swp.create_planet", text="Create SphereWorld Planet", icon="ADD")
            create.separator()
            create.label(text="Existing Geometry")
            create.label(text="Select meshes and organize them into a world.")
            create.operator("swp.create_world", text="Create World from Selection", icon="OUTLINER_COLLECTION")
            return

        settings = get_world_settings(root)
        if settings is None:
            layout.label(text="World settings are unavailable. Re-enable SphereWorld.", icon="ERROR")
            return

        world_box = layout.box()
        world_box.label(text="World", icon="WORLD")
        world_box.label(text=f"Root: {root.name}")
        world_box.label(text=f"Mesh objects: {len(get_world_mesh_objects(root))}")
        active_obj = context.active_object
        if active_obj is not None and active_obj.type == "MESH" and find_world_root_from_object(active_obj) == root:
            world_box.prop(active_obj, "swp_exclude_from_area", text="Exclude active mesh from area analysis")
        row = world_box.row(align=True)
        row.operator("swp.add_selected_meshes", text="Add Selected", icon="ADD")
        row.operator("swp.analyze_world", text="Analyze", icon="TRACKING")

        geometry_box = layout.box()
        geometry_box.label(text="Geometry", icon="MESH_DATA")
        if not get_world_mesh_objects(root):
            create = context.scene.swp_create_settings
            geometry_box.prop(create, "planet_radius")
            geometry_box.prop(create, "icosphere_subdivisions")
            geometry_box.operator("swp.add_base_planet_mesh", text="Create Base Planet Mesh", icon="MESH_ICOSPHERE")
        else:
            geometry_box.label(text="Master geometry is edited directly in Blender.")
            geometry_box.label(text="Topology is unrestricted; no flatten/rebuild operation.")

        if "swp_analysis_area_m2" in root:
            analysis = layout.box()
            analysis.label(text="Geometry Analysis", icon="DRIVER_DISTANCE")
            analysis.label(text=f"Surface Area: {_format_area(float(root.get('swp_analysis_area_m2', 0.0)))}")
            analysis.label(text=f"Triangles: {int(root.get('swp_analysis_triangle_count', 0)):,}")
            analysis.label(text=f"Vertices: {int(root.get('swp_analysis_vertex_count', 0)):,}")
            analysis.label(text=f"Meshes: {int(root.get('swp_analysis_mesh_count', 0)):,}")
            analysis.label(text=f"Distance from origin: {float(root.get('swp_analysis_radial_min_m', 0.0)):.1f} – {float(root.get('swp_analysis_radial_max_m', 0.0)):.1f} m")
            timestamp = root.get("swp_analysis_timestamp", "")
            if timestamp:
                analysis.label(text=f"Updated: {timestamp}")
            analysis.operator("swp.show_analysis_report", text="Write Full Analysis Report", icon="TEXT")

        biome_box = layout.box()
        biome_box.label(text="Biome Matrix Palette", icon="COLOR")
        biome_box.label(text=f"UV: {BIOME_UV_NAME} | Preview: {BIOME_PREVIEW_ATTRIBUTE}")
        biome_box.template_list("SWP_UL_biomes", "", settings, "biomes", settings, "active_biome_index", rows=4)
        row = biome_box.row(align=True)
        row.operator("swp.add_biome", text="Add", icon="ADD")
        row.operator("swp.remove_biome", text="Remove", icon="REMOVE")
        if settings.biomes:
            active_index = max(0, min(settings.active_biome_index, len(settings.biomes) - 1))
            active = settings.biomes[active_index]
            biome_box.prop(active, "name")
            biome_box.prop(active, "color")
            biome_box.prop(settings, "transition_target_index")
            biome_box.prop(settings, "transition_axis")
            row = biome_box.row(align=True)
            row.operator("swp.assign_biome", text="Assign Biome to Faces / Mesh", icon="FACESEL")
            row.operator("swp.select_biome_faces", text="Select Biome", icon="RESTRICT_SELECT_OFF")
            biome_box.operator("swp.assign_biome_transition", text="Gradient Active → Target", icon="MOD_VERTEX_WEIGHT")
            show_row = biome_box.row(align=True)
            show_op = show_row.operator("swp.show_color_attribute", text="Show Biomes on Mesh", icon="SHADING_SOLID")
            show_op.attribute_name = BIOME_PREVIEW_ATTRIBUTE
            show_row.operator("swp.refresh_biome_preview", text="Refresh Preview", icon="FILE_REFRESH")
        biome_box.separator()
        biome_box.prop(settings, "palette_steps")
        if settings.palette_image is not None:
            biome_box.label(text=f"Matrix image: {settings.palette_image.name} ({settings.palette_image.size[0]} x {settings.palette_image.size[1]})")
            biome_box.prop(settings, "palette_image", text="Generated Matrix")
        biome_box.operator("swp.generate_biome_matrix", text="Generate Matrix + Refresh Mesh Preview", icon="IMAGE_DATA")
        if root.get("swp_biome_palette_dirty", False):
            biome_box.label(text="Palette colours changed: refresh preview/matrix.", icon="INFO")
        biome_box.label(text="Rows = source biome; columns = target biome.")
        biome_box.label(text=f"8 x 8 matrix; each transition has {settings.palette_steps} samples.")
        biome_box.label(text=f"Generated texture: {BIOME_LIMIT * settings.palette_steps} x {BIOME_LIMIT * settings.palette_steps}.")
        biome_box.label(text="Object Mode assigns all faces; Edit Mode assigns selected faces.")
        biome_box.label(text="Use Face Select mode in Edit Mode for polygon assignment.")
        biome_box.label(text="Solid viewport displays SW_BiomePreview automatically.")
        reference = biome_box.box()
        reference.label(text="Reference Image (optional)")
        reference.prop(settings, "reference_palette_image")
        row = reference.row(align=True)
        row.operator("swp.load_reference_palette", text="Load Image", icon="FILE_FOLDER")
        reference.prop(settings, "sample_u")
        reference.prop(settings, "sample_v")
        reference.operator("swp.sample_biome_color", text="Sample into Active Biome", icon="EYEDROPPER")

        surface_box = layout.box()
        surface_box.label(text="Surface Data", icon="MATERIAL")
        surface_box.prop(settings, "surface_slot")
        surface_box.operator("swp.assign_surface_id", text="Assign Surface ID to Faces", icon="FACESEL")
        surface_box.prop(settings, "surface_tint")
        surface_box.operator("swp.apply_surface_tint", text="Apply Tint to Faces", icon="COLOR")
        row = surface_box.row(align=True)
        op = row.operator("swp.show_color_attribute", text="Show Biomes")
        op.attribute_name = BIOME_PREVIEW_ATTRIBUTE
        op = row.operator("swp.show_color_attribute", text="Show Surface IDs")
        op.attribute_name = SURFACE_ID_PREVIEW_ATTRIBUTE
        op = surface_box.operator("swp.show_color_attribute", text="Show Tint")
        op.attribute_name = SURFACE_TINT_ATTRIBUTE
        surface_box.separator()
        surface_box.label(text="Packed RGBA Surface Masks")
        for mask_name in MASK_NAMES:
            op = surface_box.operator("swp.paint_surface_mask", text=f"Paint {mask_name.capitalize()}", icon="BRUSH_DATA")
            op.mask_name = mask_name

        export_box = layout.box()
        export_box.label(text="Godot Export Utilities", icon="EXPORT")
        export_box.operator("swp.prepare_export", text="Prepare for Godot Export", icon="EXPORT")
        row = export_box.row(align=True)
        row.operator("swp.add_collision_suffix", text="Create -colonly Copy")
        row.operator("swp.remove_collision_suffix", text="Remove Collision Suffix")
        export_box.operator("swp.convert_legacy_collision_suffix", text="Convert Selected Legacy -col Copies")
        export_box.label(text="UV0 = authoring; UV1 = Surface IDs; UV2-3 = Scatter masks; COLOR0 = legacy RGBA masks.")

        if context.mode != "OBJECT":
            info = layout.box()
            info.label(text="Area analysis / matrix refresh require Object Mode.", icon="INFO")
            if context.mode == "EDIT_MESH":
                info.label(text="Biome and Surface assignment use selected faces.")


# -----------------------------------------------------------------------------
# REGISTRATION
# -----------------------------------------------------------------------------




# -----------------------------------------------------------------------------
# SURFACE LIBRARY AND AUTOMATIC PAIRWISE TRANSITIONS
# -----------------------------------------------------------------------------

SURFACE_LIMIT = 64
SURFACE_TARGET_ATTRIBUTE = "SW_SurfaceTargetID"
SURFACE_BLEND_ATTRIBUTE = "SW_SurfaceBlend"
SURFACE_PREVIEW_ATTRIBUTE = "SW_SurfacePreview"
SURFACE_RUNTIME_VERSION = 2


def _surface_default_color(index):
    """Deterministic viewport-only colour for a surface library entry."""
    hue = (int(index) * 0.618033988749895) % 1.0
    r, g, b = colorsys.hsv_to_rgb(hue, 0.52, 0.86)
    return (r, g, b, 1.0)


def _ensure_surface_library(settings):
    while len(settings.surfaces) < SURFACE_LIMIT:
        index = len(settings.surfaces)
        entry = settings.surfaces.add()
        entry.name = f"Surface {index:02d}"
        entry.source_path = f"assets/biome_textures/{index // 8:02d}/{index % 8:02d}.png"
        entry.color = _surface_default_color(index)
    return settings.surfaces


def _surface_color(settings, surface_id):
    surface_id = max(0, min(SURFACE_LIMIT - 1, int(surface_id)))
    if len(settings.surfaces) <= surface_id:
        return _surface_default_color(surface_id)
    return tuple(float(v) for v in settings.surfaces[surface_id].color)


def _migrate_legacy_biome_materials(mesh, settings, surface_ids, target_ids, blend, preview):
    """Convert the old Biome x Surface pair into two global Surface IDs once.

    Old layer = biome_id * 8 + legacy_surface_id. This keeps existing terrain
    appearance and old biome gradients while removing biome as a runtime axis.
    """
    if int(mesh.get("swp_surface_schema_version", 0)) >= 1:
        return

    biome_uv = mesh.uv_layers.get(BIOME_UV_NAME)
    valid_biome_uv = biome_uv is not None and len(biome_uv.data) == len(mesh.loops)
    steps = _palette_steps(settings)

    for polygon in mesh.polygons:
        raw_surface_id = int(surface_ids.data[polygon.index].value)
        if raw_surface_id >= 8:
            # A value outside the old 0..7 range is already a global Surface ID.
            source_id = max(0, min(SURFACE_LIMIT - 1, raw_surface_id))
            target_id = source_id
            corner_weights = {loop_index: 0.0 for loop_index in polygon.loop_indices}
        elif valid_biome_uv and polygon.loop_indices:
            decoded = {}
            pair_counts = {}
            for loop_index in polygon.loop_indices:
                source_biome, target_biome, weight = _decode_biome_uv(
                    biome_uv.data[loop_index].uv, steps
                )
                pair = (source_biome, target_biome)
                decoded[loop_index] = (pair, weight)
                pair_counts[pair] = pair_counts.get(pair, 0) + 1
            legacy_pair = min(
                pair_counts.keys(),
                key=lambda pair: (-pair_counts[pair], pair[0], pair[1]),
            )
            legacy_source, legacy_target = legacy_pair
            legacy_surface_id = max(0, min(7, raw_surface_id))
            source_id = legacy_source * 8 + legacy_surface_id
            target_id = legacy_target * 8 + legacy_surface_id
            corner_weights = {
                loop_index: (weight if pair == legacy_pair else 0.0)
                for loop_index, (pair, weight) in decoded.items()
            }
        else:
            source_id = max(0, min(SURFACE_LIMIT - 1, raw_surface_id))
            target_id = source_id
            corner_weights = {loop_index: 0.0 for loop_index in polygon.loop_indices}

        surface_ids.data[polygon.index].value = source_id
        target_ids.data[polygon.index].value = target_id
        source_color = _surface_color(settings, source_id)
        target_color = _surface_color(settings, target_id)
        for loop_index in polygon.loop_indices:
            weight = _clamp(corner_weights.get(loop_index, 0.0))
            blend.data[loop_index].color = (weight, 0.0, 0.0, 1.0)
            preview.data[loop_index].color = _mix_colors(source_color, target_color, weight)

    mesh["swp_surface_schema_version"] = 1


def _ensure_surface_mesh_data(mesh, settings):
    """Ensure source IDs, generated target IDs and corner blend/preview data."""
    surface_ids = _ensure_mesh_int_attribute(mesh, SURFACE_ID_ATTRIBUTE, "FACE", 0)
    target_attr = mesh.attributes.get(SURFACE_TARGET_ATTRIBUTE)
    target_was_missing = (
        target_attr is None
        or target_attr.domain != "FACE"
        or target_attr.data_type != "INT"
        or len(target_attr.data) != len(mesh.polygons)
    )
    target_ids = _ensure_mesh_int_attribute(
        mesh, SURFACE_TARGET_ATTRIBUTE, "FACE", 0
    )
    blend_attr = mesh.color_attributes.get(SURFACE_BLEND_ATTRIBUTE)
    blend_was_missing = (
        blend_attr is None
        or blend_attr.domain != "CORNER"
        or blend_attr.data_type != "FLOAT_COLOR"
        or len(blend_attr.data) != len(mesh.loops)
    )
    preview_attr = mesh.color_attributes.get(SURFACE_PREVIEW_ATTRIBUTE)
    preview_was_missing = (
        preview_attr is None
        or preview_attr.domain != "CORNER"
        or preview_attr.data_type != "FLOAT_COLOR"
        or len(preview_attr.data) != len(mesh.loops)
    )
    blend = _ensure_mesh_color_attribute(
        mesh, SURFACE_BLEND_ATTRIBUTE, "CORNER", (0.0, 0.0, 0.0, 1.0)
    )
    preview = _ensure_mesh_color_attribute(
        mesh, SURFACE_PREVIEW_ATTRIBUTE, "CORNER", _surface_color(settings, 0)
    )

    for polygon in mesh.polygons:
        source_id = max(0, min(SURFACE_LIMIT - 1, int(surface_ids.data[polygon.index].value)))
        surface_ids.data[polygon.index].value = source_id
        if target_was_missing:
            target_ids.data[polygon.index].value = source_id
        else:
            target_ids.data[polygon.index].value = max(
                0, min(SURFACE_LIMIT - 1, int(target_ids.data[polygon.index].value))
            )
        target_id = int(target_ids.data[polygon.index].value)
        for loop_index in polygon.loop_indices:
            if target_was_missing or blend_was_missing:
                blend.data[loop_index].color = (0.0, 0.0, 0.0, 1.0)
            if target_was_missing or preview_was_missing:
                weight = float(blend.data[loop_index].color[0])
                preview.data[loop_index].color = _mix_colors(
                    _surface_color(settings, source_id),
                    _surface_color(settings, target_id),
                    weight,
                )

    _migrate_legacy_biome_materials(mesh, settings, surface_ids, target_ids, blend, preview)
    mesh.update()
    return surface_ids, target_ids, blend, preview


def _ensure_runtime_uv_layer(mesh, name):
    layer = mesh.uv_layers.get(name)
    if layer is not None and len(layer.data) != len(mesh.loops):
        mesh.uv_layers.remove(layer)
        layer = None
    if layer is None:
        layer = mesh.uv_layers.new(name=name)
    return layer


def _prepare_runtime_surface_uv(mesh):
    """Prepare the complete Godot UV contract: authoring, Surface and Scatter.

    UV0 = authoring map; UV1 = Surface source/target IDs; UV2 and UV3 = four
    16-bit Scatter mask words. Both add-ons use this single implementation so
    running either export button repeatedly cannot reorder or overwrite the
    other add-on's channels.
    """
    surface_ids = _ensure_mesh_int_attribute(mesh, SURFACE_ID_ATTRIBUTE, "FACE", 0)
    target_ids = _ensure_mesh_int_attribute(mesh, SURFACE_TARGET_ATTRIBUTE, "FACE", 0)

    if len(surface_ids.data) != len(mesh.polygons) or len(target_ids.data) != len(mesh.polygons):
        raise RuntimeError(f"Surface ID data is invalid on {mesh.name}.")

    # Resolve UV0 by semantic name, never by whichever layer happens to be
    # first. The Scatter runtime layers are explicitly excluded from this scan.
    runtime_names = {
        BIOME_UV_NAME,
        SURFACE_RUNTIME_UV_NAME,
        SCATTER_RUNTIME_UV0_NAME,
        SCATTER_RUNTIME_UV1_NAME,
    }
    uv0 = next((layer for layer in mesh.uv_layers if layer.name not in runtime_names), None)
    if uv0 is None:
        uv0 = mesh.uv_layers.get(BIOME_UV_NAME)
    if uv0 is None:
        uv0 = _ensure_runtime_uv_layer(mesh, AUTHORING_UV_NAME)
    uv0_name = uv0.name

    surface_uv = _ensure_runtime_uv_layer(mesh, SURFACE_RUNTIME_UV_NAME)
    scatter_uv0 = _ensure_runtime_uv_layer(mesh, SCATTER_RUNTIME_UV0_NAME)
    scatter_uv1 = _ensure_runtime_uv_layer(mesh, SCATTER_RUNTIME_UV1_NAME)

    scatter_words = [
        _ensure_mesh_int_attribute(mesh, name, "FACE", 0)
        for name in SCATTER_WORD_ATTRIBUTE_NAMES
    ]
    for index, attribute in enumerate(scatter_words):
        if len(attribute.data) != len(mesh.polygons):
            raise RuntimeError(f"Scatter mask {SCATTER_WORD_ATTRIBUTE_NAMES[index]} is invalid on {mesh.name}.")

    for polygon in mesh.polygons:
        polygon_index = polygon.index
        source_id = max(0, min(SURFACE_LIMIT - 1, int(surface_ids.data[polygon_index].value)))
        target_id = max(0, min(SURFACE_LIMIT - 1, int(target_ids.data[polygon_index].value)))
        surface_pair = (
            (source_id + 0.5) / float(SURFACE_LIMIT),
            (target_id + 0.5) / float(SURFACE_LIMIT),
        )

        encoded_words = [
            max(0, min(SCATTER_WORD_MAX, int(attribute.data[polygon_index].value)))
            / float(SCATTER_WORD_MAX)
            for attribute in scatter_words
        ]
        # glTF export flips V. Pre-invert the second component of each pair so
        # Godot receives the original normalized UINT16 words in CUSTOM0 RGBA.
        scatter_pair0 = (encoded_words[0], 1.0 - encoded_words[1])
        scatter_pair1 = (encoded_words[2], 1.0 - encoded_words[3])

        for loop_index in polygon.loop_indices:
            surface_uv.data[loop_index].uv = surface_pair
            scatter_uv0.data[loop_index].uv = scatter_pair0
            scatter_uv1.data[loop_index].uv = scatter_pair1

    _reorder_uv_layers_for_godot(
        mesh,
        (uv0_name, SURFACE_RUNTIME_UV_NAME, SCATTER_RUNTIME_UV0_NAME, SCATTER_RUNTIME_UV1_NAME),
    )
    _set_active_uv_layer(mesh, uv0_name)
    mesh["swp_surface_runtime_uv_version"] = SURFACE_RUNTIME_VERSION
    mesh["swp_scatter_runtime_uv_version"] = 1
    mesh.update()


def _smoothstep01(value):
    t = _clamp(value)
    return t * t * (3.0 - 2.0 * t)


def _generate_surface_transitions(obj, settings, transition_width):
    """Generate symmetric vertex-colour transitions from topological adjacency.

    Surface IDs remain face-level source data. For every pair of adjacent IDs,
    distances are propagated only along edges belonging to the source material.
    Both sides of a seam receive weight 0.5 at the seam, so A->B and B->A
    evaluate to the same material there.
    """
    mesh = obj.data
    _ensure_surface_library(settings)
    surface_ids_attr = _ensure_mesh_int_attribute(mesh, SURFACE_ID_ATTRIBUTE, "FACE", 0)
    target_ids_attr = _ensure_mesh_int_attribute(mesh, SURFACE_TARGET_ATTRIBUTE, "FACE", 0)
    blend_attr = _ensure_mesh_color_attribute(
        mesh, SURFACE_BLEND_ATTRIBUTE, "CORNER", (0.0, 0.0, 0.0, 1.0)
    )
    preview_attr = _ensure_mesh_color_attribute(
        mesh, SURFACE_PREVIEW_ATTRIBUTE, "CORNER", _surface_color(settings, 0)
    )

    if not mesh.polygons:
        return 0, 0

    half_width = max(float(transition_width) * 0.5, 1.0e-5)
    scene = bpy.context.scene
    unit_scale = max(float(scene.unit_settings.scale_length), 1.0e-8) if scene else 1.0
    world_positions = [obj.matrix_world @ vertex.co for vertex in mesh.vertices]
    face_ids = [
        max(0, min(SURFACE_LIMIT - 1, int(surface_ids_attr.data[p.index].value)))
        for p in mesh.polygons
    ]

    edge_faces = {}
    graph_by_surface = {}
    for polygon in mesh.polygons:
        source_id = face_ids[polygon.index]
        graph = graph_by_surface.setdefault(source_id, {})
        for edge in polygon.edge_keys:
            a, b = int(edge[0]), int(edge[1])
            key = (a, b) if a < b else (b, a)
            edge_faces.setdefault(key, set()).add(polygon.index)
            if key not in graph:
                length = (world_positions[a] - world_positions[b]).length * unit_scale
                graph[key] = length

    # Multi-source boundary propagation. One Dijkstra run per primary Surface ID
    # is enough, even when that material borders several other IDs.
    seeds_by_source = {}
    boundary_edge_count = 0
    for edge, incident_faces in edge_faces.items():
        if len(incident_faces) < 2:
            continue
        ids_here = sorted({face_ids[index] for index in incident_faces})
        if len(ids_here) < 2:
            continue
        boundary_edge_count += 1
        for source_id in ids_here:
            target_ids = [value for value in ids_here if value != source_id]
            for vertex_index in edge:
                vertex_seeds = seeds_by_source.setdefault(source_id, {})
                vertex_seeds.setdefault(vertex_index, set()).update(target_ids)

    if not seeds_by_source:
        for polygon in mesh.polygons:
            sid = face_ids[polygon.index]
            target_ids_attr.data[polygon.index].value = sid
            for loop_index in polygon.loop_indices:
                blend_attr.data[loop_index].color = (0.0, 0.0, 0.0, 1.0)
                preview_attr.data[loop_index].color = _surface_color(settings, sid)
        mesh.update()
        return 0, 0

    # Reconstitute adjacency lists, deduplicated per surface ID.
    adjacency_by_surface = {}
    for source_id, edge_lengths in graph_by_surface.items():
        adjacency = {}
        for (a, b), length in edge_lengths.items():
            adjacency.setdefault(a, []).append((b, length))
            adjacency.setdefault(b, []).append((a, length))
        adjacency_by_surface[source_id] = adjacency

    distances_by_source = {}
    nearest_target_by_source = {}
    for source_id, vertex_seeds in seeds_by_source.items():
        adjacency = adjacency_by_surface.get(source_id, {})
        distances = {}
        nearest_targets = {}
        queue = []
        for vertex_index, target_set in vertex_seeds.items():
            # Equal-distance ties are resolved by ID for deterministic output.
            target_id = min(target_set)
            distances[vertex_index] = 0.0
            nearest_targets[vertex_index] = target_id
            heapq.heappush(queue, (0.0, target_id, vertex_index))
        while queue:
            distance, target_id, vertex_index = heapq.heappop(queue)
            if distance != distances.get(vertex_index) or target_id != nearest_targets.get(vertex_index):
                continue
            if distance > half_width:
                continue
            for neighbor, edge_length in adjacency.get(vertex_index, ()):
                next_distance = distance + edge_length
                if next_distance > half_width:
                    continue
                old_distance = distances.get(neighbor, float("inf"))
                old_target = nearest_targets.get(neighbor, SURFACE_LIMIT)
                is_better = (
                    next_distance + 1.0e-9 < old_distance
                    or (abs(next_distance - old_distance) <= 1.0e-9 and target_id < old_target)
                )
                if is_better:
                    distances[neighbor] = next_distance
                    nearest_targets[neighbor] = target_id
                    heapq.heappush(queue, (next_distance, target_id, neighbor))
        distances_by_source[source_id] = distances
        nearest_target_by_source[source_id] = nearest_targets

    changed_faces = 0
    for polygon in mesh.polygons:
        source_id = face_ids[polygon.index]
        distances = distances_by_source.get(source_id, {})
        nearest_targets = nearest_target_by_source.get(source_id, {})
        candidates = [
            (distances[vertex_index], nearest_targets[vertex_index])
            for vertex_index in polygon.vertices
            if vertex_index in distances
        ]

        if candidates:
            min_distance, target_id = min(candidates, key=lambda item: (item[0], item[1]))
            if min_distance <= half_width:
                changed_faces += 1
            else:
                target_id = source_id
        else:
            target_id = source_id

        target_ids_attr.data[polygon.index].value = target_id
        source_color = _surface_color(settings, source_id)
        target_color = _surface_color(settings, target_id)
        for loop_index in polygon.loop_indices:
            vertex_index = mesh.loops[loop_index].vertex_index
            distance = distances.get(vertex_index, half_width)
            vertex_target = nearest_targets.get(vertex_index, source_id)
            if target_id == source_id or vertex_target != target_id:
                weight = 0.0
            else:
                weight = 0.5 * (1.0 - _smoothstep01(distance / half_width))
            blend_attr.data[loop_index].color = (weight, 0.0, 0.0, 1.0)
            preview_attr.data[loop_index].color = _mix_colors(source_color, target_color, weight)

    mesh.update()
    return changed_faces, boundary_edge_count


class SWP_OT_InitializeSurfaceLibrary(bpy.types.Operator):
    bl_idname = "swp.initialize_surface_library"
    bl_label = "Initialize 64 Surface IDs"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        if settings is None:
            self.report({"ERROR"}, "SphereWorld settings not found")
            return {"CANCELLED"}
        _ensure_surface_library(settings)
        root["swp_surface_schema_version"] = 1
        self.report({"INFO"}, "Initialized 64 global Surface IDs")
        return {"FINISHED"}


class SWP_UL_SurfaceLibrary(bpy.types.UIList):
    bl_idname = "SWP_UL_surface_library"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index, flt_flag=0):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)
            row.prop(item, "color", text="")
            row.label(text=f"{index:02d}")
            row.prop(item, "name", text="", emboss=False)
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.prop(item, "color", text="")


class SWP_OT_AssignSurfaceMaterial(bpy.types.Operator):
    bl_idname = "swp.assign_surface_material"
    bl_label = "Assign Surface to Faces"
    bl_description = "Assign the selected Surface ID to selected faces, or the whole mesh in Object Mode"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and find_world_root_for_object_context(obj, context) is not None and context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        obj = context.active_object
        settings = get_world_settings(find_world_root_from_object(obj))
        _ensure_surface_library(settings)
        was_edit_mode = context.mode == "EDIT_MESH"
        surface_id = max(0, min(SURFACE_LIMIT - 1, int(settings.active_surface_index)))
        color = _surface_color(settings, surface_id)

        def edit(bm):
            id_layer = _ensure_bmesh_face_int(bm, SURFACE_ID_ATTRIBUTE)
            target_layer = _ensure_bmesh_face_int(bm, SURFACE_TARGET_ATTRIBUTE)
            blend_layer = _ensure_bmesh_float_color(bm, SURFACE_BLEND_ATTRIBUTE)
            preview_layer = _ensure_bmesh_float_color(bm, SURFACE_PREVIEW_ATTRIBUTE)
            faces = [face for face in bm.faces if face.select] if was_edit_mode else list(bm.faces)
            for face in faces:
                face[id_layer] = surface_id
                face[target_layer] = surface_id
                for loop in face.loops:
                    loop[blend_layer] = (0.0, 0.0, 0.0, 1.0)
                    loop[preview_layer] = color
            return len(faces)

        try:
            if was_edit_mode:
                bpy.ops.object.mode_set(mode="OBJECT")
            _ensure_surface_mesh_data(obj.data, settings)
            if was_edit_mode:
                bpy.ops.object.mode_set(mode="EDIT")
            count = _apply_bmesh_edit(obj, context, edit)
            if count == 0:
                self.report({"WARNING"}, "No faces selected")
                return {"CANCELLED"}
            obj.data["swp_surface_schema_version"] = 1
            _set_active_color_attribute(obj.data, SURFACE_PREVIEW_ATTRIBUTE)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not assign Surface ID: {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"Assigned Surface {surface_id:02d} to {count} face(s)")
        return {"FINISHED"}


class SWP_OT_GenerateSurfaceTransitions(bpy.types.Operator):
    bl_idname = "swp.generate_surface_transitions"
    bl_label = "Generate Automatic Transitions"
    bl_description = "Build pairwise material blends across adjacent Surface IDs using mesh connectivity"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and context.mode == "OBJECT" and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        obj = context.active_object
        settings = get_world_settings(find_world_root_from_object(obj))
        _ensure_surface_library(settings)
        width = max(0.01, float(settings.surface_transition_width))
        try:
            _ensure_surface_mesh_data(obj.data, settings)
            changed_faces, boundary_edges = _generate_surface_transitions(obj, settings, width)
            _set_active_color_attribute(obj.data, SURFACE_PREVIEW_ATTRIBUTE)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, f"Transition generation failed: {exc}")
            return {"CANCELLED"}

        if boundary_edges == 0:
            self.report({"WARNING"}, "No adjacent faces with different Surface IDs were found")
        else:
            self.report({"INFO"}, f"Generated {changed_faces} transition faces from {boundary_edges} boundary edges")
        return {"FINISHED"}


class SWP_OT_ClearSurfaceTransitions(bpy.types.Operator):
    bl_idname = "swp.clear_surface_transitions"
    bl_label = "Clear Transitions"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and context.mode == "OBJECT" and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        obj = context.active_object
        settings = get_world_settings(find_world_root_from_object(obj))
        _ensure_surface_library(settings)
        ids, targets, blend, preview = _ensure_surface_mesh_data(obj.data, settings)
        for polygon in obj.data.polygons:
            sid = max(0, min(SURFACE_LIMIT - 1, int(ids.data[polygon.index].value)))
            targets.data[polygon.index].value = sid
            color = _surface_color(settings, sid)
            for loop_index in polygon.loop_indices:
                blend.data[loop_index].color = (0.0, 0.0, 0.0, 1.0)
                preview.data[loop_index].color = color
        obj.data.update()
        _set_active_color_attribute(obj.data, SURFACE_PREVIEW_ATTRIBUTE)
        _enable_vertex_color_view(context)
        self.report({"INFO"}, "Cleared transition data")
        return {"FINISHED"}


class SWP_OT_PreviewSurfaceData(bpy.types.Operator):
    bl_idname = "swp.preview_surface_data"
    bl_label = "Preview Surface Data"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Preview",
        items=(("IDS", "Surface IDs", "Show the authoring Surface ID colours"),
               ("BLEND", "Blend Weights", "Show the exported blend weight in red")),
        default="IDS",
    )

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, "Select a SphereWorld mesh")
            return {"CANCELLED"}
        name = SURFACE_PREVIEW_ATTRIBUTE if self.mode == "IDS" else SURFACE_BLEND_ATTRIBUTE
        attr = obj.data.color_attributes.get(name)
        if attr is None:
            self.report({"ERROR"}, f"Missing attribute {name}; initialize or assign Surface IDs first")
            return {"CANCELLED"}
        _set_active_color_attribute(obj.data, name)
        _enable_vertex_color_view(context)
        self.report({"INFO"}, f"Showing {self.mode.lower()} preview")
        return {"FINISHED"}


class SWP_OT_PaintSurfaceBlend(bpy.types.Operator):
    bl_idname = "swp.paint_surface_blend"
    bl_label = "Paint Blend Weights"
    bl_description = "Enter Vertex Paint with SW_SurfaceBlend active; paint the red channel from 0 to 1"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and context.mode == "OBJECT" and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        obj = context.active_object
        settings = get_world_settings(find_world_root_from_object(obj))
        _ensure_surface_mesh_data(obj.data, settings)
        _set_active_color_attribute(obj.data, SURFACE_BLEND_ATTRIBUTE)
        _enable_vertex_color_view(context)
        try:
            bpy.ops.object.mode_set(mode="VERTEX_PAINT")
        except Exception as exc:
            self.report({"ERROR"}, f"Could not enter Vertex Paint: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, "Paint the red channel: 0 = primary, 1 = target")
        return {"FINISHED"}


class SWP_OT_PrepareSurfaceExport(bpy.types.Operator):
    bl_idname = "swp.prepare_surface_export"
    bl_label = "Prepare Surface Data for Godot"
    bl_description = "Prepare authoring UV, Surface IDs, Scatter masks, and COLOR0 blend data in one shared export pass"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and find_world_root(context) is not None

    def execute(self, context):
        root = find_world_root(context)
        settings = get_world_settings(root)
        meshes = get_world_mesh_objects(root)
        if not meshes:
            collision_only = get_world_collision_mesh_objects(root)
            if collision_only:
                self.report({"ERROR"}, "No surface source mesh found: the world mesh is marked -colonly or legacy -col. Select the render/source mesh and use 'Remove Collision Suffix' only if it was marked accidentally.")
            else:
                self.report({"ERROR"}, "No exportable world meshes found. Check the SphereWorld root and linked collections.")
            return {"CANCELLED"}
        if settings is None:
            try:
                _initialize_world_settings(root)
                settings = get_world_settings(root)
            except Exception as exc:
                self.report({"ERROR"}, f"Could not initialize SphereWorld settings: {exc}")
                return {"CANCELLED"}
        try:
            _ensure_surface_library(settings)
            for obj in meshes:
                _ensure_surface_mesh_data(obj.data, settings)
                _prepare_runtime_surface_uv(obj.data)
                _set_active_color_attribute(obj.data, SURFACE_BLEND_ATTRIBUTE)
            root["swp_surface_schema_version"] = 1
            root["swp_export_prepared"] = True
            root["swp_export_prepare_timestamp"] = datetime.now().astimezone().isoformat(timespec="seconds")
        except Exception as exc:
            self.report({"ERROR"}, f"Surface export preparation failed: {exc}")
            return {"CANCELLED"}
        collision_meshes = get_world_collision_mesh_objects(root)
        export_objects = meshes + collision_meshes
        _select_only(context, export_objects, meshes[0])
        self.report({"INFO"}, f"Prepared {len(meshes)} source mesh(es); selected {len(collision_meshes)} collision helper(s) too for GLB export.")
        return {"FINISHED"}


class SWP_PT_SurfaceWorkflowPanel(bpy.types.Panel):
    bl_label = "SphereWorld"
    bl_idname = "SWP_PT_surface_workflow"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):
        layout = self.layout
        root = find_world_root(context)
        if root is None:
            create = layout.box()
            create.label(text="Create or organize the world", icon="MESH_ICOSPHERE")
            scene_settings = getattr(context.scene, "swp_create_settings", None)
            if scene_settings is not None:
                create.prop(scene_settings, "planet_radius")
                create.prop(scene_settings, "icosphere_subdivisions")
                create.prop(scene_settings, "inward_normals")
                create.prop(scene_settings, "smooth_shading")
                create.prop(scene_settings, "use_cursor_location")
            create.operator("swp.create_planet", text="Create Planet", icon="ADD")
            create.operator("swp.create_world", text="Create World from Selection", icon="OUTLINER_COLLECTION")
            return

        settings = get_world_settings(root)
        if settings is None:
            layout.label(text="SphereWorld settings are unavailable", icon="ERROR")
            return

        world = layout.box()
        world.label(text=f"World: {root.name}", icon="WORLD")
        world.label(text=f"Mesh objects: {len(get_world_mesh_objects(root))}")
        row = world.row(align=True)
        row.operator("swp.add_selected_meshes", text="Add Selected", icon="ADD")
        row.operator("swp.analyze_world", text="Analyze", icon="TRACKING")

        library = layout.box()
        library.label(text="1. Surface Library", icon="MATERIAL")
        if len(settings.surfaces) < SURFACE_LIMIT:
            library.label(text=f"Library contains {len(settings.surfaces)} / {SURFACE_LIMIT} IDs")
            library.operator("swp.initialize_surface_library", text="Initialize 64 Surface IDs", icon="ADD")
        else:
            library.template_list(
                "SWP_UL_surface_library", "", settings, "surfaces",
                settings, "active_surface_index", rows=6
            )
            index = max(0, min(int(settings.active_surface_index), SURFACE_LIMIT - 1))
            entry = settings.surfaces[index]
            library.label(text=f"Texture array layer / Surface ID: {index}")
            library.label(text=f"Source: {entry.source_path}")
            library.prop(entry, "name", text="Name")
            library.prop(entry, "color", text="Viewport colour")

        assign = layout.box()
        assign.label(text="2. Assign", icon="FACESEL")
        assign.label(text="Edit Mode: selected faces. Object Mode: whole mesh.")
        assign.operator("swp.assign_surface_material", text="Assign Active Surface", icon="CHECKMARK")

        blend = layout.box()
        blend.label(text="3. Material Transitions", icon="MOD_VERTEX_WEIGHT")
        blend.label(text="Object Mode; recalculates the active mesh only.")
        blend.prop(settings, "surface_transition_width", text="Total width (m)")
        blend.operator("swp.generate_surface_transitions", text="Generate from Adjacent IDs", icon="AUTOMERGE_ON")
        blend.operator("swp.clear_surface_transitions", text="Clear Transitions", icon="X")
        row = blend.row(align=True)
        op = row.operator("swp.preview_surface_data", text="Preview IDs")
        op.mode = "IDS"
        op = row.operator("swp.preview_surface_data", text="Preview Weights")
        op.mode = "BLEND"
        blend.operator("swp.paint_surface_blend", text="Paint Blend Weights", icon="BRUSH_DATA")
        blend.label(text="Red channel: 0 = primary, 1 = target; brush brightness sets the value.")

        export = layout.box()
        export.label(text="4. Godot Export", icon="EXPORT")
        export.operator("swp.prepare_surface_export", text="Prepare for Godot Export", icon="EXPORT")
        row = export.row(align=True)
        row.operator("swp.add_collision_suffix", text="Create -colonly Copy")
        row.operator("swp.remove_collision_suffix", text="Remove Collision Suffix")
        export.operator("swp.convert_legacy_collision_suffix", text="Convert Selected Legacy -col Copies")
        export.label(text="UV0 = authoring; UV1 = Surface IDs; UV2-3 = Scatter masks; COLOR0 = blend weight.")
        export.label(text="-colonly copies stay selected for GLB export; Godot converts them to collision only.", icon="INFO")
        export.label(text="glTF export: Vertex Colors = Active (SW_SurfaceBlend -> COLOR0).", icon="INFO")

        analysis = layout.box()
        analysis.label(text="World Geometry", icon="MESH_DATA")
        if "swp_analysis_area_m2" in root:
            analysis.label(text=f"Surface area: {_format_area(float(root.get('swp_analysis_area_m2', 0.0)))}")
            analysis.label(text=f"Triangles: {int(root.get('swp_analysis_triangle_count', 0)):,}")
        else:
            analysis.label(text="Run Analyze to inspect mesh density.")
        analysis.operator("swp.show_analysis_report", text="Write Analysis Report", icon="TEXT")



# -----------------------------------------------------------------------------
# SCATTER TAG WORKFLOW (INTEGRATED; NO SECOND ADD-ON DEPENDENCY)
# -----------------------------------------------------------------------------


def _ensure_scatter_tag_library(settings):
    while len(settings.tags) < SCATTER_TAG_COUNT:
        index = len(settings.tags)
        hue = (index * 0.618033988749895) % 1.0
        color = colorsys.hsv_to_rgb(hue, 0.58, 0.92)
        entry = settings.tags.add()
        entry.name = f"Scatter {index:02d}"
        entry.color = (color[0], color[1], color[2], 1.0)
    return settings.tags


def _backup_scatter_settings_for_root(root, settings=None):
    """Persist one world's Scatter library as a plain Object custom property."""
    if root is None or not _is_world_root(root):
        return False
    try:
        if settings is None:
            settings = getattr(root, "swp_scatter_settings", None)
        if settings is None:
            return False
        payload = {
            "active_tag_index": int(settings.active_tag_index),
            "tags": [
                {"name": str(entry.name), "color": [float(v) for v in entry.color]}
                for entry in settings.tags
            ],
        }
        root[SCATTER_SETTINGS_BACKUP_KEY] = json.dumps(payload, ensure_ascii=False)
        return True
    except Exception as exc:
        root_name = getattr(root, "name", "<unknown>")
        print(f"[SphereWorld] Scatter settings backup warning for {root_name}: {exc}")
        return False


def _backup_scatter_settings_from_property_update(self, context):
    """Property callback: keep the backup current without relying on unregister()."""
    try:
        root = getattr(self, "id_data", None)
        if root is not None:
            _backup_scatter_settings_for_root(root)
    except Exception as exc:
        print(f"[SphereWorld] Scatter settings update backup warning: {exc}")


def _backup_scatter_settings_to_idprops():
    """Back up all worlds when Blender exposes the data API.

    Blender's add-on enable path may call register() with a restricted bpy.data
    proxy that deliberately has no .objects collection. This function is
    therefore best-effort and must never make registration fail.
    """
    try:
        objects = bpy.data.objects
    except Exception:
        return False
    try:
        for root in tuple(objects):
            _backup_scatter_settings_for_root(root)
        return True
    except Exception as exc:
        print(f"[SphereWorld] Scatter settings backup skipped: {exc}")
        return False


def _restore_scatter_settings_from_idprops():
    """Restore Scatter settings after Blender has left its restricted register context."""
    try:
        objects = bpy.data.objects
    except Exception:
        # Returning a delay keeps the timer alive for a later, unrestricted tick.
        return 0.5

    for root in tuple(objects):
        if not _is_world_root(root) or not hasattr(root, "swp_scatter_settings"):
            continue
        raw = root.get(SCATTER_SETTINGS_BACKUP_KEY, "")
        try:
            payload = json.loads(raw) if isinstance(raw, str) and raw else {}
            # Migration fallback: older standalone Scatter versions stored a
            # PropertyGroup directly on Object. Blender normally reattaches
            # that IDPropertyGroup when the same PointerProperty is registered.
            if not payload:
                legacy = root.get("swp_scatter_settings")
                if legacy is not None and hasattr(legacy, "get"):
                    payload = {
                        "active_tag_index": int(legacy.get("active_tag_index", 0)),
                        "tags": [
                            {
                                "name": str(entry.get("name", "Scatter Tag")),
                                "color": [float(v) for v in entry.get("color", [0.5, 0.7, 0.35, 1.0])],
                            }
                            for entry in legacy.get("tags", [])
                        ],
                    }
            settings = root.swp_scatter_settings
            if len(settings.tags) == 0:
                for saved in payload.get("tags", []):
                    entry = settings.tags.add()
                    entry.name = str(saved.get("name", "Scatter Tag"))
                    colour = saved.get("color", [0.5, 0.7, 0.35, 1.0])
                    entry.color = tuple(float(v) for v in colour[:4])
            settings.active_tag_index = max(
                0,
                min(SCATTER_TAG_COUNT - 1, int(payload.get("active_tag_index", 0))),
            )
            _ensure_scatter_tag_library(settings)
            # Collection insertion does not reliably invoke property callbacks;
            # write one complete snapshot after the library has been restored.
            _backup_scatter_settings_for_root(root, settings)
        except Exception as exc:
            print(f"[SphereWorld] Scatter settings restore warning for {root.name}: {exc}")

    # One-shot timer callback.
    return None


def _selected_faces_for_scatter_tagging(bm, context):
    try:
        vertex_mode, edge_mode, face_mode = context.tool_settings.mesh_select_mode
    except Exception:
        vertex_mode, edge_mode, face_mode = (False, False, True)
    if face_mode:
        return [face for face in bm.faces if face.select]
    if edge_mode:
        return [face for face in bm.faces if face.edges and all(edge.select for edge in face.edges)]
    if vertex_mode:
        return [face for face in bm.faces if face.verts and all(vertex.select for vertex in face.verts)]
    return [face for face in bm.faces if face.select]


def _edit_scatter_face_masks(obj, context, operation, tag_index=None):
    was_edit_mode = getattr(obj, "mode", "OBJECT") == "EDIT"
    if was_edit_mode:
        edit_bm = bmesh.from_edit_mesh(obj.data)
        edit_bm.faces.ensure_lookup_table()
        edit_bm.faces.index_update()
        selected_indices = [face.index for face in _selected_faces_for_scatter_tagging(edit_bm, context)]
        if not selected_indices:
            return 0
        bpy.ops.object.mode_set(mode="OBJECT")
    else:
        selected_indices = list(range(len(obj.data.polygons)))

    try:
        mesh = obj.data
        attributes = [_ensure_mesh_int_attribute(mesh, name, "FACE", 0) for name in SCATTER_WORD_ATTRIBUTE_NAMES]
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


def _preview_scatter_tag(obj, tag_index, tag_color):
    was_edit_mode = getattr(obj, "mode", "OBJECT") == "EDIT"
    if was_edit_mode:
        bpy.ops.object.mode_set(mode="OBJECT")
    try:
        mesh = obj.data
        words = [_ensure_mesh_int_attribute(mesh, name, "FACE", 0) for name in SCATTER_WORD_ATTRIBUTE_NAMES]
        preview = _ensure_mesh_color_attribute(mesh, SCATTER_PREVIEW_ATTRIBUTE, "CORNER", (0.025, 0.025, 0.025, 1.0))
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


class SWP_ScatterTagEntry(bpy.types.PropertyGroup):
    name: StringProperty(
        name="Name", default="Scatter Tag",
        update=_backup_scatter_settings_from_property_update,
    )
    color: FloatVectorProperty(
        name="Preview Colour", subtype="COLOR", size=4,
        min=0.0, max=1.0, default=(0.5, 0.7, 0.35, 1.0),
        update=_backup_scatter_settings_from_property_update,
    )


class SWP_ScatterSettings(bpy.types.PropertyGroup):
    tags: CollectionProperty(type=SWP_ScatterTagEntry)
    active_tag_index: IntProperty(
        name="Active Scatter Tag", default=0, min=0, max=63,
        update=_backup_scatter_settings_from_property_update,
    )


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


class SWP_OT_InitializeScatterLibrary(bpy.types.Operator):
    bl_idname = "swp.initialize_scatter_library"
    bl_label = "Initialize 64 Scatter Tags"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        root = find_world_root(context)
        if root is None:
            self.report({"ERROR"}, "No SphereWorld root found")
            return {"CANCELLED"}
        _ensure_scatter_tag_library(root.swp_scatter_settings)
        _backup_scatter_settings_to_idprops()
        self.report({"INFO"}, "Initialized 64 independent Scatter tags")
        return {"FINISHED"}


class SWP_OT_AssignScatterTag(bpy.types.Operator):
    bl_idname = "swp.assign_scatter_tag"
    bl_label = "Add Active Tag to Faces"
    bl_description = "Edit Mode: selected faces; Object Mode: all faces on the active mesh."
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and not _is_collision_helper_name(obj.name) and find_world_root_for_object_context(obj, context) is not None and context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        obj = context.active_object
        root = find_world_root_for_object_context(obj, context)
        if root is None:
            self.report({"ERROR"}, "Could not identify SphereWorld for this mesh. Select the world root and mesh together.")
            return {"CANCELLED"}
        settings = root.swp_scatter_settings
        _ensure_scatter_tag_library(settings)
        tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(settings.active_tag_index)))
        try:
            count = _edit_scatter_face_masks(obj, context, "ADD", tag_index)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not assign Scatter tag: {exc}")
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, "No faces selected. In Edit Mode select faces, or fully selected edges/vertices.")
            return {"CANCELLED"}
        try:
            _preview_scatter_tag(obj, tag_index, settings.tags[tag_index].color)
            _enable_vertex_color_view(context)
        except Exception as preview_exc:
            self.report({"WARNING"}, f"Tag assigned, but preview failed: {preview_exc}")
        _backup_scatter_settings_to_idprops()
        self.report({"INFO"}, f"Added Scatter tag {tag_index:02d} to {count} face(s)")
        return {"FINISHED"}


class SWP_OT_RemoveScatterTag(bpy.types.Operator):
    bl_idname = "swp.remove_scatter_tag"
    bl_label = "Remove Active Tag from Faces"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and not _is_collision_helper_name(obj.name) and find_world_root_for_object_context(obj, context) is not None and context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        obj = context.active_object
        root = find_world_root_for_object_context(obj, context)
        if root is None:
            self.report({"ERROR"}, "Could not identify SphereWorld for this mesh.")
            return {"CANCELLED"}
        settings = root.swp_scatter_settings
        _ensure_scatter_tag_library(settings)
        tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(settings.active_tag_index)))
        try:
            count = _edit_scatter_face_masks(obj, context, "REMOVE", tag_index)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not remove Scatter tag: {exc}")
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, "No faces selected.")
            return {"CANCELLED"}
        try:
            _preview_scatter_tag(obj, tag_index, settings.tags[tag_index].color)
            _enable_vertex_color_view(context)
        except Exception as preview_exc:
            self.report({"WARNING"}, f"Tag removed, but preview failed: {preview_exc}")
        self.report({"INFO"}, f"Removed Scatter tag {tag_index:02d} from {count} face(s)")
        return {"FINISHED"}


class SWP_OT_ClearScatterTags(bpy.types.Operator):
    bl_idname = "swp.clear_scatter_tags"
    bl_label = "Clear Scatter Tags from Faces"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and not _is_collision_helper_name(obj.name) and find_world_root_for_object_context(obj, context) is not None and context.mode in {"OBJECT", "EDIT_MESH"}

    def execute(self, context):
        obj = context.active_object
        try:
            count = _edit_scatter_face_masks(obj, context, "CLEAR_ALL")
        except Exception as exc:
            self.report({"ERROR"}, f"Could not clear Scatter tags: {exc}")
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, "No faces selected.")
            return {"CANCELLED"}
        root = find_world_root_for_object_context(obj, context)
        if root is not None:
            settings = root.swp_scatter_settings
            _ensure_scatter_tag_library(settings)
            tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(settings.active_tag_index)))
            try:
                _preview_scatter_tag(obj, tag_index, settings.tags[tag_index].color)
                _enable_vertex_color_view(context)
            except Exception as preview_exc:
                self.report({"WARNING"}, f"Tags cleared, but preview failed: {preview_exc}")
        self.report({"INFO"}, f"Cleared Scatter tags on {count} face(s)")
        return {"FINISHED"}


class SWP_OT_PreviewScatterTag(bpy.types.Operator):
    bl_idname = "swp.preview_scatter_tag"
    bl_label = "Preview Active Scatter Tag"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and not _is_collision_helper_name(obj.name) and find_world_root_for_object_context(obj, context) is not None

    def execute(self, context):
        obj = context.active_object
        root = find_world_root_for_object_context(obj, context)
        if root is None:
            self.report({"ERROR"}, "Could not identify SphereWorld for this mesh.")
            return {"CANCELLED"}
        settings = root.swp_scatter_settings
        _ensure_scatter_tag_library(settings)
        tag_index = max(0, min(SCATTER_TAG_COUNT - 1, int(settings.active_tag_index)))
        try:
            _preview_scatter_tag(obj, tag_index, settings.tags[tag_index].color)
            _enable_vertex_color_view(context)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not preview Scatter tag: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Showing Scatter tag {tag_index:02d}")
        return {"FINISHED"}


class SWP_PT_ScatterWorkflowPanel(bpy.types.Panel):
    bl_label = "Scatter Rules"
    bl_idname = "SWP_PT_scatter_workflow"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SphereWorld"

    def draw(self, context):
        layout = self.layout
        root = find_world_root(context)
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
            library.template_list("SWP_UL_scatter_library", "", settings, "tags", settings, "active_tag_index", rows=6)
            index = max(0, min(int(settings.active_tag_index), SCATTER_TAG_COUNT - 1))
            library.label(text=f"Active tag: {index:02d}")
            library.prop(settings.tags[index], "name", text="Name")
            library.prop(settings.tags[index], "color", text="Preview colour")
        assignment = layout.box()
        assignment.label(text="2. Assign tags to faces", icon="FACESEL")
        assignment.label(text="Edit Mode: selected faces. Object Mode: whole mesh.")
        assignment.label(text="Vertex/Edge Select requires the whole face to be selected.")
        row = assignment.row(align=True)
        row.operator("swp.assign_scatter_tag", text="Add Tag", icon="ADD")
        row.operator("swp.remove_scatter_tag", text="Remove Tag", icon="REMOVE")
        row = assignment.row(align=True)
        row.operator("swp.clear_scatter_tags", text="Clear Selected Tags", icon="TRASH")
        row.operator("swp.preview_scatter_tag", text="Preview Active", icon="SHADING_SOLID")
        note = layout.box()
        note.label(text="Godot export is in the main SphereWorld panel.", icon="INFO")
        note.label(text="One unified export button prepares Surface + Scatter channels.")


CLASSES = (
    SWP_ScatterTagEntry,
    SWP_ScatterSettings,
    SWP_UL_ScatterLibrary,
    SWP_OT_InitializeScatterLibrary,
    SWP_OT_AssignScatterTag,
    SWP_OT_RemoveScatterTag,
    SWP_OT_ClearScatterTags,
    SWP_OT_PreviewScatterTag,
    SWP_PT_ScatterWorkflowPanel,
    SWP_CreateSettings,
    SWP_BiomeEntry,  # legacy saved-setting type; no biome workflow is exposed
    SWP_SurfaceEntry,
    SWP_WorldSettings,
    SWP_OT_CreatePlanet,
    SWP_OT_AddBasePlanetMesh,
    SWP_OT_CreateWorld,
    SWP_OT_AddSelectedMeshes,
    SWP_OT_AnalyzeWorld,
    SWP_OT_ShowAnalysisReport,
    SWP_OT_InitializeSurfaceLibrary,
    SWP_OT_AssignSurfaceMaterial,
    SWP_OT_GenerateSurfaceTransitions,
    SWP_OT_ClearSurfaceTransitions,
    SWP_OT_PreviewSurfaceData,
    SWP_OT_PaintSurfaceBlend,
    SWP_OT_PrepareSurfaceExport,
    SWP_OT_AddCollisionSuffix,
    SWP_OT_ConvertLegacyCollisionSuffix,
    SWP_OT_RemoveCollisionSuffix,
    SWP_UL_SurfaceLibrary,
    SWP_PT_SurfaceWorkflowPanel,
)


def _remove_swp_rna_properties():
    """Remove RNA descriptors only; saved mesh attributes and ID properties remain intact."""
    for prop_name, owner in (
        ("swp_create_settings", bpy.types.Scene),
        ("swp_world_settings", bpy.types.Object),
        ("swp_scatter_settings", bpy.types.Object),
        ("swp_exclude_from_area", bpy.types.Object),
    ):
        if hasattr(owner, prop_name):
            delattr(owner, prop_name)


def _unregister_class_names(class_names, *, strict):
    """Unregister classes left by this or an older SphereWorld version."""
    for class_name in class_names:
        registered_cls = getattr(bpy.types, class_name, None)
        if registered_cls is None:
            continue
        try:
            bpy.utils.unregister_class(registered_cls)
        except Exception as exc:
            message = f"Could not unregister stale SphereWorld class {class_name}: {exc}"
            if strict:
                raise RuntimeError(message) from exc
            print(f"[SphereWorld] WARNING: {message}")


LEGACY_CLASS_NAMES = (
    # UI and operators from the biome-first 1.1.x workflow.
    "SWP_PT_MainPanel",
    "SWP_UL_Biomes",
    "SWP_OT_AddBiome",
    "SWP_OT_RemoveBiome",
    "SWP_OT_GenerateBiomeMatrix",
    "SWP_OT_LoadReferencePalette",
    "SWP_OT_SampleBiomeColor",
    "SWP_OT_AssignBiome",
    "SWP_OT_AssignBiomeTransition",
    "SWP_OT_RefreshBiomePreview",
    "SWP_OT_SelectBiomeFaces",
    "SWP_OT_AssignSurfaceID",
    "SWP_OT_ApplySurfaceTint",
    "SWP_OT_ShowColorAttribute",
    "SWP_OT_PaintSurfaceMask",
    "SWP_OT_PrepareExport",
    # Previous standalone Scatter add-on classes. The workflows now live here.
    "SWP_ScatterTagEntry",
    "SWP_ScatterSettings",
    "SWP_UL_ScatterLibrary",
    "SWP_UL_scatter_library",
    "SWP_OT_InitializeScatterLibrary",
    "SWP_OT_AssignScatterTag",
    "SWP_OT_RemoveScatterTag",
    "SWP_OT_ClearScatterTags",
    "SWP_OT_PreviewScatterTag",
    "SWP_OT_PrepareScatterExport",
    "SWP_PT_ScatterWorkflowPanel",
    "SWP_PT_scatter_workflow",
)


def register():
    """Register the unified add-on without deleting authored mesh data."""
    _backup_scatter_settings_to_idprops()
    _remove_swp_rna_properties()

    # Remove currently registered classes in dependency-safe reverse order,
    # followed by UI/operator classes left by the old biome-first interface.
    class_names = [cls.__name__ for cls in reversed(CLASSES)]
    class_names.extend(LEGACY_CLASS_NAMES)
    _unregister_class_names(class_names, strict=True)

    registered_classes = []
    try:
        for cls in CLASSES:
            bpy.utils.register_class(cls)
            registered_classes.append(cls)

        bpy.types.Scene.swp_create_settings = PointerProperty(type=SWP_CreateSettings)
        bpy.types.Object.swp_world_settings = PointerProperty(type=SWP_WorldSettings)
        bpy.types.Object.swp_scatter_settings = PointerProperty(type=SWP_ScatterSettings)
        bpy.types.Object.swp_exclude_from_area = BoolProperty(
            name="Exclude from Area Analysis",
            description="Exclude this mesh from SphereWorld surface-area calculations",
            default=False,
        )

        # Fail at registration time with a useful message, rather than much later
        # when the user presses Create Planet and gets a missing Scene attribute.
        missing_properties = [
            f"{owner.__name__}.{prop_name}"
            for owner, prop_name in (
                (bpy.types.Scene, "swp_create_settings"),
                (bpy.types.Object, "swp_world_settings"),
                (bpy.types.Object, "swp_scatter_settings"),
                (bpy.types.Object, "swp_exclude_from_area"),
            )
            if not hasattr(owner, prop_name)
        ]
        if missing_properties:
            raise RuntimeError(
                "SphereWorld RNA properties were not registered: "
                + ", ".join(missing_properties)
            )

        # Blender may execute register() with _RestrictData, where bpy.data.objects
        # is intentionally unavailable. Restore only after registration returns.
        if not bpy.app.timers.is_registered(_restore_scatter_settings_from_idprops):
            bpy.app.timers.register(
                _restore_scatter_settings_from_idprops,
                first_interval=0.5,
                persistent=True,
            )

        if not bpy.app.timers.is_registered(_paint_commit_timer):
            bpy.app.timers.register(
                _paint_commit_timer, first_interval=0.25, persistent=True
            )

    except Exception as exc:
        # Roll back a partial registration so Blender is not left with a half-
        # installed addon and an absent Scene.swp_create_settings property.
        try:
            _remove_swp_rna_properties()
        except Exception as cleanup_exc:
            print(f"[SphereWorld] Registration cleanup warning: {cleanup_exc}")
        for cls in reversed(registered_classes):
            try:
                bpy.utils.unregister_class(cls)
            except Exception as cleanup_exc:
                print(
                    f"[SphereWorld] Class cleanup warning for {cls.__name__}: "
                    f"{cleanup_exc}"
                )
        raise RuntimeError(
            f"SphereWorld {bl_info['version']} registration failed: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    print(f"[SphereWorld] Registered version {bl_info['version']} successfully.")


def unregister():
    global _paint_session

    _backup_scatter_settings_to_idprops()

    if _paint_session is not None:
        try:
            painted_obj = bpy.data.objects.get(_paint_session.get("object_name", ""))
        except Exception:
            painted_obj = None
        if painted_obj is not None:
            try:
                _finish_mask_paint(painted_obj)
            except Exception as exc:
                print(f"[SphereWorld] Paint-session cleanup warning: {exc}")
    _paint_session = None

    for timer_callback in (_paint_commit_timer, _restore_scatter_settings_from_idprops):
        if bpy.app.timers.is_registered(timer_callback):
            bpy.app.timers.unregister(timer_callback)

    try:
        _remove_swp_rna_properties()
    except Exception as exc:
        print(f"[SphereWorld] RNA property cleanup warning: {exc}")

    class_names = [cls.__name__ for cls in reversed(CLASSES)]
    class_names.extend(LEGACY_CLASS_NAMES)
    _unregister_class_names(class_names, strict=False)




if __name__ == "__main__":
    register()
