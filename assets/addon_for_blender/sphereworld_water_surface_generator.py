bl_info = {
    "name": "SphereWorld Water Surface Generator",
    "author": "SphereWorld",
    "version": (1, 0, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SW Water",
    "description": "Reconstruct water surfaces from painted SphereWorld regions",
    "category": "3D View",
}

"""SphereWorld Water Surface Generator 1.0.0

Painted faces define the footprint of the water surface. The source terrain is
kept as a local geometric constraint rather than projected onto one radial
shell. A constrained harmonic relaxation smooths the radial water level inside
each connected region while enforcing both a minimum centerward offset and a
maximum clearance from the original terrain. Different parts of one region can
settle at different local levels instead of forming one planet-centered sheet.

The shoreline is smoothed tangentially in 3D while preserving each boundary
vertex's original radial distance. The initial offset follows local terrain
vertex normals oriented toward the planet center; local level relaxation is
then radial and bounded. Branch junctions and chain endpoints stay fixed. The
output is one mesh object containing every generated region. Face winding
points toward the SphereWorld center. Output is an open water surface, not a
closed volume or a fluid simulation.
"""

import bpy
from collections import defaultdict
from bpy.props import IntProperty, FloatProperty


# -----------------------------------------------------------------------------
# SphereWorld data contract
# -----------------------------------------------------------------------------

WORLD_ROOT_FLAG = "swp_is_world_root"
PLANET_NAME_KEY = "swp_surface_mesh_name"
PLANET_ROLE_KEY = "swp_geometry_role"
PLANET_ROLE_VALUE = "planet_surface"

REGION_ATTRIBUTE = "SW_WaterRegionID"

GENERATED_FLAG = "sww_generated_water_surface"
GENERATED_ROOT_KEY = "sww_generated_for_root"
GENERATED_OBJECT_NAME = "SW_Generated_Water_Surface"
GENERATED_COLLECTION_NAME = "SW Generated Water"
GENERATED_MATERIAL_NAME = "SW_Water_Region_Surface"
REPORT_TEXT_NAME = "SW_Water_Surface_Generation_Report"

MAX_GENERATED_FACES = 750000


# -----------------------------------------------------------------------------
# Vector / topology helpers (pure Python, so the geometry core can be tested
# without launching Blender).
# -----------------------------------------------------------------------------


def _v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_mul(a, scalar):
    return (a[0] * scalar, a[1] * scalar, a[2] * scalar)


def _v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v_length(a):
    return _v_dot(a, a) ** 0.5


def _v_normalize(a):
    length = _v_length(a)
    if length <= 1.0e-12:
        return (0.0, 0.0, 0.0)
    return _v_mul(a, 1.0 / length)


def _edge_key(a, b):
    return (a, b) if a < b else (b, a)


def _triangle_edges(triangle):
    a, b, c = triangle
    return (_edge_key(a, b), _edge_key(b, c), _edge_key(c, a))


def _build_face_components(triangles):
    """Split triangles by shared edges, including edges with >2 incident faces."""
    edge_faces = defaultdict(list)
    for face_index, triangle in enumerate(triangles):
        for edge in _triangle_edges(triangle):
            edge_faces[edge].append(face_index)

    parent = list(range(len(triangles)))

    def find(value):
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    def union(a, b):
        ra = find(a)
        rb = find(b)
        if ra != rb:
            parent[rb] = ra

    for adjacent_faces in edge_faces.values():
        if len(adjacent_faces) > 1:
            first = adjacent_faces[0]
            for other in adjacent_faces[1:]:
                union(first, other)

    grouped = defaultdict(list)
    for face_index in range(len(triangles)):
        grouped[find(face_index)].append(face_index)
    return [grouped[key] for key in sorted(grouped, key=lambda key: min(grouped[key]))]


def _edge_incidence(faces):
    counts = defaultdict(int)
    for face in faces:
        for edge in _triangle_edges(face):
            counts[edge] += 1
    return counts


def _extract_component(source_positions, source_triangles, face_indices):
    source_vertex_ids = sorted({
        vertex_index
        for face_index in face_indices
        for vertex_index in source_triangles[face_index]
    })
    remap = {source_id: local_id for local_id, source_id in enumerate(source_vertex_ids)}
    vertices = [source_positions[source_id] for source_id in source_vertex_ids]
    faces = [tuple(remap[index] for index in source_triangles[face_index]) for face_index in face_indices]

    incidence = _edge_incidence(faces)
    boundary_edges = [edge for edge, count in incidence.items() if count == 1]
    nonmanifold_edges = [edge for edge, count in incidence.items() if count > 2]
    # A component without any edge separating it from unassigned terrain has no
    # shoreline constraints. Its water level is underdetermined, so do not
    # silently collapse it toward a point.
    if not boundary_edges and not nonmanifold_edges:
        raise ValueError("component has no shoreline boundary; no surface can be reconstructed from its footprint")

    pinned = set()
    for a, b in boundary_edges + nonmanifold_edges:
        pinned.add(a)
        pinned.add(b)

    boundary_degree = defaultdict(int)
    for a, b in boundary_edges:
        boundary_degree[a] += 1
        boundary_degree[b] += 1
    branched_vertices = sum(1 for degree in boundary_degree.values() if degree != 2)

    return vertices, faces, pinned, len(boundary_edges), len(nonmanifold_edges), branched_vertices


def _subdivide_triangles(vertices, faces, levels):
    """Uniform 1-to-4 triangle subdivision with shared midpoint vertices."""
    current_vertices = list(vertices)
    current_faces = list(faces)

    for _ in range(levels):
        midpoint_cache = {}

        def midpoint(a, b):
            edge = _edge_key(a, b)
            cached = midpoint_cache.get(edge)
            if cached is not None:
                return cached
            pa = current_vertices[a]
            pb = current_vertices[b]
            point = (
                0.5 * (pa[0] + pb[0]),
                0.5 * (pa[1] + pb[1]),
                0.5 * (pa[2] + pb[2]),
            )
            index = len(current_vertices)
            current_vertices.append(point)
            midpoint_cache[edge] = index
            return index

        refined = []
        for a, b, c in current_faces:
            ab = midpoint(a, b)
            bc = midpoint(b, c)
            ca = midpoint(c, a)
            refined.extend((
                (a, ab, ca),
                (ab, b, bc),
                (ca, bc, c),
                (ab, bc, ca),
            ))
        current_faces = refined

    return current_vertices, current_faces


def _boundary_graph(faces):
    """Return boundary adjacency and edge-incidence statistics."""
    incidence = _edge_incidence(faces)
    boundary_edges = [edge for edge, count in incidence.items() if count == 1]
    nonmanifold_edges = [edge for edge, count in incidence.items() if count > 2]
    graph = defaultdict(set)
    for a, b in boundary_edges:
        graph[a].add(b)
        graph[b].add(a)
    # Non-manifold edges are treated as boundary constraints too, but are not
    # allowed to create arbitrary smoothing connections through a junction.
    for a, b in nonmanifold_edges:
        graph[a].add(b)
        graph[b].add(a)
    return graph, len(boundary_edges), len(nonmanifold_edges)


def _smooth_boundary_positions(vertices, faces, iterations, strength=0.32):
    """Smooth the shoreline tangentially while preserving each point's radius."""
    original = list(vertices)
    current = list(vertices)
    if iterations <= 0:
        return current, 0.0, 0.0, 0

    graph, _, _ = _boundary_graph(faces)
    eligible = {
        index: tuple(sorted(neighbors))
        for index, neighbors in graph.items()
        if len(neighbors) == 2
    }
    if not eligible:
        return current, 0.0, 0.0, 0

    strength = max(0.01, min(0.8, float(strength)))
    mu = -strength / (1.0 - 0.1 * strength)
    original_radii = [_v_length(point) for point in original]

    def taubin_pass(source, factor):
        updated = list(source)
        for index, neighbors in eligible.items():
            average = _v_mul(_v_add(source[neighbors[0]], source[neighbors[1]]), 0.5)
            radial = _v_normalize(original[index])
            delta = _v_sub(average, source[index])
            tangent_delta = _v_sub(delta, _v_mul(radial, _v_dot(delta, radial)))
            candidate = _v_add(source[index], _v_mul(tangent_delta, factor))
            direction = _v_normalize(candidate)
            if _v_length(direction) > 1.0e-12:
                updated[index] = _v_mul(direction, original_radii[index])
        return updated

    for _ in range(iterations):
        current = taubin_pass(current, strength)
        current = taubin_pass(current, mu)

    displacements = [_v_length(_v_sub(current[i], original[i])) for i in eligible]
    return current, (
        sum(displacements) / len(displacements) if displacements else 0.0
    ), max(displacements, default=0.0), len(eligible)


def _compute_center_facing_vertex_normals(vertices, faces):
    """Area-weighted vertex normals oriented toward the SphereWorld center."""
    accumulated = [(0.0, 0.0, 0.0) for _ in vertices]
    for face in faces:
        if len(face) != 3:
            continue
        a, b, c = face
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        normal = _cross(_v_sub(pb, pa), _v_sub(pc, pa))
        centroid = _v_mul(_v_add(_v_add(pa, pb), pc), 1.0 / 3.0)
        if _v_dot(normal, _v_mul(centroid, -1.0)) < 0.0:
            normal = _v_mul(normal, -1.0)
        for index in face:
            accumulated[index] = _v_add(accumulated[index], normal)

    result = []
    for index, value in enumerate(accumulated):
        normal = _v_normalize(value)
        inward = _v_mul(vertices[index], -1.0)
        if _v_length(normal) <= 1.0e-12:
            normal = _v_normalize(inward)
        elif _v_dot(normal, inward) < 0.0:
            normal = _v_mul(normal, -1.0)
        result.append(normal)
    return result


def _build_weighted_vertex_adjacency(vertices, faces):
    """Create symmetric inverse-edge-length weights for scalar relaxation."""
    neighbors = [dict() for _ in vertices]
    for face in faces:
        for a, b in _triangle_edges(face):
            length = _v_length(_v_sub(vertices[a], vertices[b]))
            weight = 1.0 / max(length, 1.0e-6)
            if weight > neighbors[a].get(b, 0.0):
                neighbors[a][b] = weight
                neighbors[b][a] = weight
    return neighbors


def _relax_local_water_level(vertices, faces, surface_offset, maximum_clearance, iterations, strength):
    """Locally level radial height under the terrain as a bounded obstacle.

    The already-offset source surface supplies a per-vertex upper bound.
    Boundary values stay fixed. Interior values are relaxed toward a local
    harmonic average and clamped to the remaining inward-clearance budget, so
    each region can form local levels instead of one component-wide sphere.
    """
    graph, boundary_edges, nonmanifold_edges = _boundary_graph(faces)
    boundary = set(graph)
    if not boundary:
        raise ValueError("could not identify the painted shoreline boundary")

    source_radii = [_v_length(point) for point in vertices]
    upper = [radius - float(surface_offset) for radius in source_radii]
    lower = [value - max(0.0, float(maximum_clearance)) for value in upper]
    level = list(upper)
    adjacency = _build_weighted_vertex_adjacency(vertices, faces)
    strength = max(0.01, min(1.0, float(strength)))

    for _ in range(max(0, int(iterations))):
        updated = list(level)
        for index, weighted_neighbors in enumerate(adjacency):
            if index in boundary or not weighted_neighbors:
                continue
            total_weight = 0.0
            weighted_sum = 0.0
            for neighbor, weight in weighted_neighbors.items():
                total_weight += weight
                weighted_sum += level[neighbor] * weight
            if total_weight <= 1.0e-12:
                continue
            average = weighted_sum / total_weight
            candidate = level[index] + strength * (average - level[index])
            updated[index] = min(upper[index], max(lower[index], candidate))
        level = updated

    relaxation_depths = [max(0.0, upper[i] - level[i]) for i in range(len(level))]
    total_clearances = [source_radii[i] - level[i] for i in range(len(level))]
    return {
        "radii": level,
        "boundary_edges": boundary_edges,
        "nonmanifold_edges": nonmanifold_edges,
        "relaxed_vertices": sum(1 for value in relaxation_depths if value > 1.0e-5),
        "mean_relaxation": sum(relaxation_depths) / len(relaxation_depths) if relaxation_depths else 0.0,
        "max_relaxation": max(relaxation_depths, default=0.0),
        "mean_clearance": sum(total_clearances) / len(total_clearances) if total_clearances else 0.0,
        "max_clearance": max(total_clearances, default=0.0),
    }


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _triangle_area_twice(a, b, c):
    return _v_length(_cross(_v_sub(b, a), _v_sub(c, a)))


def _generate_local_water_component(
    source_vertices, source_faces, subdivision_levels, surface_offset,
    maximum_clearance, relaxation_iterations, relaxation_strength,
    boundary_smoothing_iterations, boundary_smoothing_strength,
):
    """Generate a locally leveled water surface constrained by source terrain."""
    source_graph, source_boundary_edges, source_nonmanifold_edges = _boundary_graph(source_faces)
    if source_boundary_edges == 0 and source_nonmanifold_edges == 0:
        raise ValueError("component has no shoreline boundary; local water level is undefined")

    refined_vertices, refined_faces = _subdivide_triangles(source_vertices, source_faces, subdivision_levels)
    if not refined_faces:
        raise ValueError("component has no triangles after subdivision")

    shoreline_vertices, boundary_mean, boundary_max, smoothed_boundary_count = _smooth_boundary_positions(
        refined_vertices, refined_faces, boundary_smoothing_iterations, boundary_smoothing_strength
    )
    center_normals = _compute_center_facing_vertex_normals(refined_vertices, refined_faces)
    offset_base_vertices = [
        _v_add(point, _v_mul(center_normals[index], float(surface_offset)))
        for index, point in enumerate(shoreline_vertices)
    ]
    # The normal offset is applied first. The constrained relaxation then has
    # only the remaining clearance budget, so total inward displacement stays
    # bounded by Maximum Surface Clearance.
    extra_clearance = max(0.0, float(maximum_clearance) - float(surface_offset))
    level_result = _relax_local_water_level(
        offset_base_vertices, refined_faces, 0.0, extra_clearance,
        relaxation_iterations, relaxation_strength,
    )

    output_vertices = []
    for index, point in enumerate(offset_base_vertices):
        direction = _v_normalize(point)
        if _v_length(direction) <= 1.0e-12:
            raise ValueError(f"vertex {index} has no valid radial direction")
        radial_delta = level_result["radii"][index] - _v_length(point)
        output_vertices.append(_v_add(point, _v_mul(direction, radial_delta)))

    output_faces = []
    seen_faces = set()
    dropped_faces = 0
    for source_face in refined_faces:
        face = tuple(source_face)
        if len(set(face)) != 3:
            dropped_faces += 1
            continue
        pa, pb, pc = (output_vertices[index] for index in face)
        if _triangle_area_twice(pa, pb, pc) <= 1.0e-10:
            dropped_faces += 1
            continue
        normal = _cross(_v_sub(pb, pa), _v_sub(pc, pa))
        centroid = _v_mul(_v_add(_v_add(pa, pb), pc), 1.0 / 3.0)
        if _v_dot(normal, _v_mul(centroid, -1.0)) < 0.0:
            face = (face[0], face[2], face[1])
        canonical = tuple(sorted(face))
        if canonical in seen_faces:
            dropped_faces += 1
            continue
        seen_faces.add(canonical)
        output_faces.append(face)

    if not output_faces:
        raise ValueError("local surface relaxation produced no valid faces")

    used_vertices = sorted({index for face in output_faces for index in face})
    if len(used_vertices) != len(output_vertices):
        compact = {old: new for new, old in enumerate(used_vertices)}
        output_vertices = [output_vertices[index] for index in used_vertices]
        output_faces = [tuple(compact[index] for index in face) for face in output_faces]

    clearances = [
        _v_length(_v_sub(refined_vertices[source_index], output_vertices[output_index]))
        for output_index, source_index in enumerate(used_vertices)
    ]
    return {
        "vertices": output_vertices,
        "faces": output_faces,
        "source_triangles": len(source_faces),
        "source_boundary_edges": source_boundary_edges,
        "source_nonmanifold_edges": source_nonmanifold_edges,
        "boundary_vertices": len(source_graph),
        "smoothed_boundary_vertices": smoothed_boundary_count,
        "boundary_smoothing_mean": boundary_mean,
        "boundary_smoothing_max": boundary_max,
        "relaxed_vertices": level_result["relaxed_vertices"],
        "mean_relaxation": level_result["mean_relaxation"],
        "max_relaxation": level_result["max_relaxation"],
        "mean_clearance": sum(clearances) / len(clearances) if clearances else 0.0,
        "max_clearance": max(clearances, default=0.0),
        "min_clearance": min(clearances, default=0.0),
        "refined_nonmanifold_edges": level_result["nonmanifold_edges"],
        "dropped_faces": dropped_faces,
    }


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

    selected_roots = [obj for obj in getattr(context, "selected_objects", ()) if _is_world_root(obj)]
    if len(selected_roots) == 1:
        return selected_roots[0]

    scene = getattr(context, "scene", None)
    roots = [obj for obj in scene.objects if _is_world_root(obj)] if scene else []
    if active is not None:
        exact = [obj for obj in roots if str(obj.get(PLANET_NAME_KEY, "")) == active.name]
        if len(exact) == 1:
            return exact[0]

        active_collections = {collection.name_full for collection in getattr(active, "users_collection", ())}
        collection_matches = []
        if active_collections:
            for candidate in roots:
                root_collection_names = {collection.name_full for collection in _iter_root_collections(candidate)}
                if active_collections.intersection(root_collection_names):
                    collection_matches.append(candidate)
        if len(collection_matches) == 1:
            return collection_matches[0]

    return roots[0] if len(roots) == 1 else None


def _find_planet_surface(root, context):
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
            "Several meshes are marked as planet_surface: " + ", ".join(sorted(candidates))
        )
    return None


def _resolve_world_and_planet(context):
    root = _find_world_root(context)
    if root is None:
        raise RuntimeError("SphereWorld Root was not found. Return to the original SphereWorld scene.")

    planet = _find_planet_surface(root, context)
    if planet is None:
        raise RuntimeError(f"SphereWorld Root '{root.name}' has no resolvable planet mesh.")
    if planet.name not in context.view_layer.objects:
        raise RuntimeError(f"Planet mesh '{planet.name}' is not available in the active View Layer.")
    if planet.library is not None or planet.data.library is not None:
        raise RuntimeError(f"Planet mesh '{planet.name}' is linked and cannot be evaluated as an editable source.")
    return root, planet


# -----------------------------------------------------------------------------
# Evaluated region extraction
# -----------------------------------------------------------------------------


def _read_region_mesh(context, root, planet):
    depsgraph = context.evaluated_depsgraph_get()
    evaluated_obj = planet.evaluated_get(depsgraph)
    evaluated_mesh = evaluated_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
    if evaluated_mesh is None:
        raise RuntimeError("Could not obtain the evaluated Planet Surface mesh.")

    try:
        region_attr = evaluated_mesh.attributes.get(REGION_ATTRIBUTE)
        if region_attr is None:
            raise RuntimeError(
                f"Evaluated Planet Surface has no '{REGION_ATTRIBUTE}' attribute. "
                "Check that the region attribute survives the modifier stack."
            )
        if region_attr.domain != "FACE" or region_attr.data_type != "INT":
            raise RuntimeError(
                f"'{REGION_ATTRIBUTE}' must be INT/FACE, found {region_attr.data_type}/{region_attr.domain}."
            )
        if len(region_attr.data) != len(evaluated_mesh.polygons):
            raise RuntimeError(
                f"'{REGION_ATTRIBUTE}' has {len(region_attr.data)} values for "
                f"{len(evaluated_mesh.polygons)} evaluated polygons. Refusing to guess face correspondence."
            )

        evaluated_mesh.calc_loop_triangles()
        to_root = root.matrix_world.inverted_safe() @ evaluated_obj.matrix_world
        positions = []
        for vertex in evaluated_mesh.vertices:
            point = to_root @ vertex.co
            positions.append((float(point.x), float(point.y), float(point.z)))

        region_triangles = defaultdict(list)
        region_face_counts = defaultdict(int)
        seen_faces = set()
        region_values = [int(item.value) for item in region_attr.data]
        for loop_triangle in evaluated_mesh.loop_triangles:
            polygon_index = int(loop_triangle.polygon_index)
            region_id = region_values[polygon_index]
            if region_id <= 0:
                continue
            triangle = tuple(int(index) for index in loop_triangle.vertices)
            if len(set(triangle)) != 3:
                continue
            region_triangles[region_id].append(triangle)
            if polygon_index not in seen_faces:
                seen_faces.add(polygon_index)
                region_face_counts[region_id] += 1

        return positions, dict(region_triangles), dict(region_face_counts)
    finally:
        evaluated_obj.to_mesh_clear()


# -----------------------------------------------------------------------------
# Output helpers
# -----------------------------------------------------------------------------


def _ensure_output_collection(context, root):
    collection = bpy.data.collections.get(GENERATED_COLLECTION_NAME)
    if collection is None:
        collection = bpy.data.collections.new(GENERATED_COLLECTION_NAME)

    parent_collection = next(iter(getattr(root, "users_collection", ())), None)
    if parent_collection is None:
        parent_collection = context.scene.collection
    if collection.name not in parent_collection.children:
        try:
            parent_collection.children.link(collection)
        except RuntimeError:
            pass
    return collection


def _remove_previous_output(root):
    for obj in list(bpy.data.objects):
        if not bool(obj.get(GENERATED_FLAG, False)):
            continue
        if str(obj.get(GENERATED_ROOT_KEY, "")) != root.name_full:
            continue
        mesh = obj.data if obj.type == "MESH" else None
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def _ensure_water_material():
    material = bpy.data.materials.get(GENERATED_MATERIAL_NAME)
    if material is None:
        material = bpy.data.materials.new(GENERATED_MATERIAL_NAME)
    material.diffuse_color = (0.025, 0.24, 0.34, 1.0)
    material.use_nodes = True
    principled = material.node_tree.nodes.get("Principled BSDF") if material.node_tree else None
    if principled is not None:
        if principled.inputs.get("Base Color") is not None:
            principled.inputs["Base Color"].default_value = (0.025, 0.24, 0.34, 1.0)
        if principled.inputs.get("Roughness") is not None:
            principled.inputs["Roughness"].default_value = 0.18
        if principled.inputs.get("Metallic") is not None:
            principled.inputs["Metallic"].default_value = 0.0
    return material


def _write_report(report):
    text_block = bpy.data.texts.get(REPORT_TEXT_NAME)
    if text_block is None:
        text_block = bpy.data.texts.new(REPORT_TEXT_NAME)
    else:
        text_block.clear()
    text_block.write(report)
    print("\n" + report + "\n")


def _create_output(context, root, output_vertices, output_faces, face_region_ids, face_component_ids):
    collection = _ensure_output_collection(context, root)
    mesh = bpy.data.meshes.new(GENERATED_OBJECT_NAME + "Mesh")
    mesh.from_pydata(output_vertices, [], output_faces)
    mesh.update(calc_edges=True)

    if len(mesh.polygons) != len(face_region_ids):
        bpy.data.meshes.remove(mesh)
        raise RuntimeError(
            f"Internal output mismatch: {len(mesh.polygons)} faces but {len(face_region_ids)} region IDs."
        )

    region_attr = mesh.attributes.new(name=REGION_ATTRIBUTE, type="INT", domain="FACE")
    component_attr = mesh.attributes.new(name="SW_WaterComponentID", type="INT", domain="FACE")
    for index, region_id in enumerate(face_region_ids):
        region_attr.data[index].value = int(region_id)
        component_attr.data[index].value = int(face_component_ids[index])

    _remove_previous_output(root)
    obj = bpy.data.objects.new(GENERATED_OBJECT_NAME, mesh)
    collection.objects.link(obj)
    obj.parent = root
    obj.matrix_parent_inverse.identity()
    obj.matrix_basis.identity()
    obj[GENERATED_FLAG] = True
    obj[GENERATED_ROOT_KEY] = root.name_full
    obj["sww_water_surface_schema"] = 3
    obj["sww_water_surface_source"] = str(root.get(PLANET_NAME_KEY, ""))

    mesh.materials.append(_ensure_water_material())
    for polygon in mesh.polygons:
        polygon.material_index = 0
        polygon.use_smooth = True
    obj.display_type = "TEXTURED"
    return obj


# -----------------------------------------------------------------------------
# Generator operator
# -----------------------------------------------------------------------------


class SWWG_OT_GenerateSurface(bpy.types.Operator):
    bl_idname = "swwg.generate_surface"
    bl_label = "Generate Water Surface"
    bl_description = "Generate locally leveled surfaces from all painted water regions"
    bl_options = {"REGISTER", "UNDO"}

    subdivision_levels: IntProperty(
        name="Subdivision Levels",
        description="Increase shoreline resolution before smoothing; each level creates four times as many triangles",
        default=1,
        min=0,
        max=2,
    )
    boundary_smoothing_iterations: IntProperty(
        name="Shoreline Smoothing",
        description="Softens the painted contour locally along the planet surface; endpoints and branch junctions stay fixed",
        default=8, min=0, max=40,
    )
    boundary_smoothing_strength: FloatProperty(
        name="Shoreline Smoothing Strength",
        description="Amount of local tangent-space contour smoothing per iteration",
        default=0.32, min=0.01, max=0.8, precision=2,
    )
    surface_offset: FloatProperty(
        name="Centerward Surface Offset",
        description="Minimum offset along the local terrain normal, oriented toward the planet center",
        default=0.25, min=0.0, max=100.0, precision=3,
    )
    maximum_surface_clearance: FloatProperty(
        name="Maximum Surface Clearance",
        description="Approximate maximum total inward clearance from the source terrain, including the normal offset",
        default=8.0, min=0.0, max=1000.0, precision=2,
    )
    surface_relaxation_iterations: IntProperty(
        name="Water Level Relaxation",
        description="Number of local constrained relaxation passes",
        default=64, min=0, max=512,
    )
    surface_relaxation_strength: FloatProperty(
        name="Relaxation Strength",
        description="Blend toward the local harmonic water level on each pass",
        default=0.65, min=0.01, max=1.0, precision=2,
    )
    max_generated_faces: IntProperty(
        name="Maximum Generated Faces",
        description="Safety limit for the combined output mesh",
        default=MAX_GENERATED_FACES,
        min=1000,
        max=5000000,
    )

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and _find_world_root(context) is not None

    def execute(self, context):
        try:
            if context.mode != "OBJECT":
                raise RuntimeError("Switch to Object Mode before generating water.")
            root, planet = _resolve_world_and_planet(context)
            if self.maximum_surface_clearance + 1.0e-6 < self.surface_offset:
                raise ValueError("Maximum Surface Clearance must be greater than or equal to Centerward Surface Offset.")
            positions, region_triangles, source_face_counts = _read_region_mesh(context, root, planet)
            if not region_triangles:
                raise RuntimeError(f"No faces with {REGION_ATTRIBUTE} > 0 were found on evaluated Planet Surface.")

            output_vertices = []
            output_faces = []
            face_region_ids = []
            face_component_ids = []
            report = [
                "SPHEREWORLD WATER SURFACE GENERATION REPORT",
                f"World root: {root.name}",
                f"Planet mesh: {planet.name}",
                "Algorithm: local constrained harmonic relaxation + tangent-space shoreline smoothing",
                f"Subdivision levels: {self.subdivision_levels}",
                f"Shoreline smoothing iterations: {self.boundary_smoothing_iterations}",
                f"Shoreline smoothing strength: {self.boundary_smoothing_strength:.2f}",
                f"Centerward surface offset: {self.surface_offset:.4f}",
                f"Maximum surface clearance: {self.maximum_surface_clearance:.3f}",
                f"Water level relaxation iterations: {self.surface_relaxation_iterations}",
                f"Relaxation strength: {self.surface_relaxation_strength:.2f}",
                f"Evaluated source vertices: {len(positions)}",
                "",
                "REGION / COMPONENT RESULTS",
            ]

            component_serial = 0
            total_source_triangles = 0
            total_output_faces = 0
            processed = 0
            skipped = 0

            for region_id in sorted(region_triangles):
                triangles = region_triangles[region_id]
                total_source_triangles += len(triangles)
                components = _build_face_components(triangles)
                region_processed = 0
                region_skipped = 0
                region_output_faces = 0

                for local_index, face_indices in enumerate(components, start=1):
                    component_serial += 1
                    vertex_offset = len(output_vertices)
                    face_offset = len(output_faces)
                    region_offset = len(face_region_ids)
                    component_offset = len(face_component_ids)
                    try:
                        comp_vertices, comp_faces, _source_pinned, _boundary_edges, _nonmanifold_edges, _branched = _extract_component(
                            positions, triangles, face_indices
                        )
                        result = _generate_local_water_component(
                            comp_vertices,
                            comp_faces,
                            self.subdivision_levels,
                            self.surface_offset,
                            self.maximum_surface_clearance,
                            self.surface_relaxation_iterations,
                            self.surface_relaxation_strength,
                            self.boundary_smoothing_iterations,
                            self.boundary_smoothing_strength,
                        )

                        anticipated_total = total_output_faces + len(result["faces"])
                        if anticipated_total > self.max_generated_faces:
                            raise RuntimeError(
                                f"face limit exceeded ({anticipated_total} > {self.max_generated_faces}); "
                                "reduce Subdivision Levels"
                            )

                        output_vertices.extend(result["vertices"])
                        output_faces.extend(
                            tuple(vertex_offset + index for index in face)
                            for face in result["faces"]
                        )
                        count = len(result["faces"])
                        face_region_ids.extend([region_id] * count)
                        face_component_ids.extend([component_serial] * count)

                        warning_parts = []
                        if result["source_nonmanifold_edges"]:
                            warning_parts.append(
                                f"source non-manifold edges={result['source_nonmanifold_edges']}"
                            )
                        if result["refined_nonmanifold_edges"]:
                            warning_parts.append(
                                f"refined non-manifold edges={result['refined_nonmanifold_edges']}"
                            )
                        if result["smoothed_boundary_vertices"] == 0:
                            warning_parts.append("shoreline boundary had no degree-two vertices available for smoothing")
                        warning = "; ".join(warning_parts) if warning_parts else "local constrained surface valid"

                        report.append(
                            f"  Component {local_index}: OK, source triangles={result['source_triangles']}, "
                            f"source boundary edges={result['source_boundary_edges']}, "
                            f"source non-manifold edges={result['source_nonmanifold_edges']}, "
                            f"boundary vertices={result['boundary_vertices']}, "
                            f"smoothed shoreline vertices={result['smoothed_boundary_vertices']}, "
                            f"shoreline shift mean/max={result['boundary_smoothing_mean']:.5f}/"
                            f"{result['boundary_smoothing_max']:.5f}, "
                            f"relaxed vertices={result['relaxed_vertices']}, "
                            f"mean/max relaxation below offset={result['mean_relaxation']:.5f}/"
                            f"{result['max_relaxation']:.5f}, "
                            f"mean/min/max terrain clearance={result['mean_clearance']:.5f}/"
                            f"{result['min_clearance']:.5f}/{result['max_clearance']:.5f}, "
                            f"refined non-manifold edges={result['refined_nonmanifold_edges']}, "
                            f"dropped faces={result['dropped_faces']}, output faces={count}; {warning}"
                        )
                        total_output_faces += count
                        region_output_faces += count
                        processed += 1
                        region_processed += 1
                    except Exception as component_error:
                        skipped += 1
                        region_skipped += 1
                        report.append(
                            f"  Component {local_index}: SKIPPED, {type(component_error).__name__}: {component_error}"
                        )
                        del output_faces[face_offset:]
                        del output_vertices[vertex_offset:]
                        del face_region_ids[region_offset:]
                        del face_component_ids[component_offset:]

                report.append(
                    f"Region {region_id}: source faces={source_face_counts.get(region_id, 0)}, "
                    f"source triangles={len(triangles)}, components={len(components)}, "
                    f"generated faces={region_output_faces}, processed={region_processed}, skipped={region_skipped}"
                )

            report.extend((
                "",
                "TOTALS",
                f"Source region triangles: {total_source_triangles}",
                f"Processed components: {processed}",
                f"Skipped components: {skipped}",
                f"Generated vertices: {len(output_vertices)}",
                f"Generated polygons: {len(output_faces)}",
                "",
                "Notes:",
                "- All region IDs greater than zero are processed.",
                "- Disconnected components share one output object and relax independently.",
                "- Each vertex is constrained by its local source-terrain radius; no component-wide spherical projection is used.",
                "- The free surface is locally levelled by constrained harmonic relaxation and cannot exceed Maximum Surface Clearance.",
                "- Shoreline smoothing is tangential and preserves each boundary vertex's radius.",
                "- Positive Centerward Surface Offset is applied along local terrain normals oriented toward the SphereWorld root.",
                "- Face winding points toward the planet center and polygons use smooth shading.",
                "- The output is an open surface, not a closed water volume or collision mesh.",
            ))
            _write_report("\n".join(report))

            if not output_faces:
                raise RuntimeError("No valid water components were generated. See " + REPORT_TEXT_NAME + ".")

            output = _create_output(context, root, output_vertices, output_faces, face_region_ids, face_component_ids)
            for selected in list(context.selected_objects):
                selected.select_set(False)
            output.select_set(True)
            context.view_layer.objects.active = output

        except Exception as exc:
            self.report({"ERROR"}, f"Water surface generation failed: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            f"Generated {len(output.data.polygons)} polygons in {processed} component(s); "
            f"skipped {skipped}. See {REPORT_TEXT_NAME}.",
        )
        return {"FINISHED"}


class SWWG_OT_DeleteGenerated(bpy.types.Operator):
    bl_idname = "swwg.delete_generated"
    bl_label = "Delete Generated Water"
    bl_description = "Delete generated water surfaces belonging to the resolved SphereWorld Root"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _find_world_root(context) is not None

    def execute(self, context):
        try:
            root = _find_world_root(context)
            if root is None:
                raise RuntimeError("SphereWorld Root not found.")
            before = len([
                obj for obj in bpy.data.objects
                if bool(obj.get(GENERATED_FLAG, False)) and str(obj.get(GENERATED_ROOT_KEY, "")) == root.name_full
            ])
            _remove_previous_output(root)
        except Exception as exc:
            self.report({"ERROR"}, f"Delete failed: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Deleted {before} generated water object(s).")
        return {"FINISHED"}


# -----------------------------------------------------------------------------
# UI
# -----------------------------------------------------------------------------


class SWWG_PT_WaterSurfaceGenerator(bpy.types.Panel):
    bl_label = "Water Surface Generator"
    bl_idname = "SWWG_PT_water_surface_generator"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "SW Water"

    def draw(self, context):
        layout = self.layout
        root = _find_world_root(context)
        if root is None:
            layout.label(text="SphereWorld Root not resolved", icon="ERROR")
            layout.label(text="Use the original SphereWorld scene.")
            return
        layout.label(text=f"World: {root.name}", icon="WORLD")
        try:
            planet = _find_planet_surface(root, context)
        except Exception as exc:
            planet = None
            layout.label(text=str(exc), icon="ERROR")
        if planet is None:
            layout.label(text="Planet Surface not found", icon="ERROR")
            return
        layout.label(text=f"Planet: {planet.name}", icon="OUTLINER_OB_MESH")

        box = layout.box()
        box.label(text="Generation", icon="MOD_SMOOTH")
        box.label(text="Painted regions define the water footprint.")
        box.label(text="Surface levels locally without a global sphere projection.")
        box.label(text="Terrain clearance is bounded; shoreline is rounded locally.")
        box.operator("swwg.generate_surface", text="Generate Water Surface", icon="MOD_BUILD")
        box.operator("swwg.delete_generated", text="Delete Generated Water", icon="TRASH")

        note = layout.box()
        note.label(text="Algorithm", icon="INFO")
        note.label(text="Constrained local water-level relaxation")
        note.label(text="Offset follows the local terrain normal toward the center.")
        note.label(text="Maximum clearance limits detachment from terrain.")
        note.label(text="Shoreline smoothing preserves radial height.")
        note.label(text=f"Report: {REPORT_TEXT_NAME}")


CLASSES = (
    SWWG_OT_GenerateSurface,
    SWWG_OT_DeleteGenerated,
    SWWG_PT_WaterSurfaceGenerator,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
