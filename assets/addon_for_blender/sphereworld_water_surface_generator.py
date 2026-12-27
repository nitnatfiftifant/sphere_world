bl_info = {
    "name": "SphereWorld Water Surface Generator",
    "author": "SphereWorld",
    "version": (1, 1, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SW Water",
    "description": "Build closed water volumes with terrain-following bottoms and independently solved free surfaces",
    "category": "3D View",
}

"""SphereWorld Water Surface Generator 1.1.0

The painted region is treated as a water-body footprint, not as the final water
surface. The generated object is a closed volume:
- Bottom: the evaluated painted terrain, retained as the geometric bed.
- Top: an independent free surface solved in the planet's radial gravity
  potential. Its field combines boundary interpolation, mesh Priority-Flood
  depression filling, an interior depth target, and anisotropic smoothing.
- The top and bottom share their shoreline seam, so the resulting mesh is
  closed when the source patch is a manifold surface patch.

This is a deterministic geometric reconstruction, not a fluid simulation.
It estimates still-water pools and smoothly sloped channels from the painted
footprint and terrain shape. Arbitrary overhangs and intersecting terrain are
reported as limitations rather than silently treated as a height field.
"""

import bpy
import heapq
import math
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
MAX_GENERATED_FACES = 1000000


# -----------------------------------------------------------------------------
# Pure geometry helpers
# -----------------------------------------------------------------------------


def _v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_mul(a, scalar):
    return (a[0] * scalar, a[1] * scalar, a[2] * scalar)


def _v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _v_length(a):
    return math.sqrt(max(0.0, _v_dot(a, a)))


def _v_normalize(a):
    length = _v_length(a)
    if length <= 1.0e-12:
        return (0.0, 0.0, 0.0)
    return _v_mul(a, 1.0 / length)


def _edge_key(a, b):
    return (a, b) if a < b else (b, a)


def _triangle_edges(face):
    a, b, c = face
    return (_edge_key(a, b), _edge_key(b, c), _edge_key(c, a))


def _smoothstep01(value):
    t = max(0.0, min(1.0, float(value)))
    return t * t * (3.0 - 2.0 * t)


def _build_face_components(triangles):
    """Split selected triangles by shared edges, not merely shared vertices."""
    edge_faces = defaultdict(list)
    for face_index, face in enumerate(triangles):
        for edge in _triangle_edges(face):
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

    for linked in edge_faces.values():
        if len(linked) > 1:
            first = linked[0]
            for other in linked[1:]:
                union(first, other)

    groups = defaultdict(list)
    for face_index in range(len(triangles)):
        groups[find(face_index)].append(face_index)
    return [groups[key] for key in sorted(groups, key=lambda key: min(groups[key]))]


def _edge_incidence(faces):
    counts = defaultdict(int)
    for face in faces:
        for edge in _triangle_edges(face):
            counts[edge] += 1
    return counts


def _extract_component(source_positions, source_triangles, face_indices):
    vertex_ids = sorted({v for index in face_indices for v in source_triangles[index]})
    remap = {source_id: local_id for local_id, source_id in enumerate(vertex_ids)}
    vertices = [source_positions[index] for index in vertex_ids]
    faces = [tuple(remap[v] for v in source_triangles[index]) for index in face_indices]
    incidence = _edge_incidence(faces)
    boundary_edges = [edge for edge, count in incidence.items() if count == 1]
    nonmanifold_edges = [edge for edge, count in incidence.items() if count > 2]
    boundary_vertices = {v for edge in boundary_edges for v in edge}
    boundary_vertices.update(v for edge in nonmanifold_edges for v in edge)
    if not boundary_vertices:
        raise ValueError("component has no shoreline boundary")
    degree = defaultdict(int)
    for a, b in boundary_edges:
        degree[a] += 1
        degree[b] += 1
    branched = sum(1 for value in degree.values() if value != 2)
    return vertices, faces, boundary_vertices, len(boundary_edges), len(nonmanifold_edges), branched


def _subdivide_triangles(vertices, faces, levels):
    """Linear subdivision. The bottom remains on the original piecewise-linear bed."""
    current_vertices = list(vertices)
    current_faces = list(faces)
    for _ in range(int(levels)):
        midpoint_cache = {}

        def midpoint(a, b):
            key = _edge_key(a, b)
            if key not in midpoint_cache:
                pa = current_vertices[a]
                pb = current_vertices[b]
                midpoint_cache[key] = len(current_vertices)
                current_vertices.append((
                    0.5 * (pa[0] + pb[0]),
                    0.5 * (pa[1] + pb[1]),
                    0.5 * (pa[2] + pb[2]),
                ))
            return midpoint_cache[key]

        refined = []
        for a, b, c in current_faces:
            ab = midpoint(a, b)
            bc = midpoint(b, c)
            ca = midpoint(c, a)
            refined.extend(((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)))
        current_faces = refined
    return current_vertices, current_faces


def _boundary_edges_and_vertices(faces):
    incidence = _edge_incidence(faces)
    boundary_edges = [edge for edge, count in incidence.items() if count == 1]
    nonmanifold_edges = [edge for edge, count in incidence.items() if count > 2]
    boundary_vertices = {v for edge in boundary_edges for v in edge}
    boundary_vertices.update(v for edge in nonmanifold_edges for v in edge)
    return boundary_edges, nonmanifold_edges, boundary_vertices


def _compute_vertex_normals_and_flow(vertices, faces, normals_inward=True):
    """Return source normals, normal/up alignment and gravity projected to the bed."""
    normal_accum = [(0.0, 0.0, 0.0) for _ in vertices]
    flow_accum = [(0.0, 0.0, 0.0) for _ in vertices]
    align_accum = [0.0 for _ in vertices]
    area_accum = [0.0 for _ in vertices]

    for a, b, c in faces:
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        cross = _v_cross(_v_sub(pb, pa), _v_sub(pc, pa))
        area2 = _v_length(cross)
        if area2 <= 1.0e-12:
            continue
        normal = _v_mul(cross, 1.0 / area2)
        if not normals_inward:
            normal = _v_mul(normal, -1.0)
        area = 0.5 * area2
        centroid = _v_mul(_v_add(_v_add(pa, pb), pc), 1.0 / 3.0)
        radial = _v_normalize(centroid)
        inward_up = _v_mul(radial, -1.0)
        alignment = _v_dot(normal, inward_up)
        # Gravity points radially outward. Its tangential component determines
        # the local downhill / flow direction on this triangle.
        downhill = _v_sub(radial, _v_mul(normal, _v_dot(radial, normal)))
        downhill = _v_mul(downhill, area)
        weighted_normal = _v_mul(normal, area)
        for index in (a, b, c):
            normal_accum[index] = _v_add(normal_accum[index], weighted_normal)
            flow_accum[index] = _v_add(flow_accum[index], downhill)
            align_accum[index] += alignment * area
            area_accum[index] += area

    normals = []
    flows = []
    alignments = []
    for index, point in enumerate(vertices):
        radial = _v_normalize(point)
        normal = _v_normalize(normal_accum[index])
        if _v_length(normal) <= 1.0e-12:
            normal = _v_mul(radial, -1.0)
        flow = _v_normalize(flow_accum[index])
        area = area_accum[index]
        alignment = align_accum[index] / area if area > 1.0e-12 else 0.0
        normals.append(normal)
        flows.append(flow)
        alignments.append(max(-1.0, min(1.0, alignment)))
    return normals, flows, alignments


def _build_anisotropic_weights(vertices, faces, flow_directions, anisotropy):
    """Positive cotangent weights, reduced along the local downhill direction."""
    edge_weights = defaultdict(float)
    edge_lengths = {}
    for a, b, c in faces:
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        area2 = _v_length(_v_cross(_v_sub(pb, pa), _v_sub(pc, pa)))
        if area2 <= 1.0e-12:
            continue
        cot_a = _v_dot(_v_sub(pb, pa), _v_sub(pc, pa)) / area2
        cot_b = _v_dot(_v_sub(pa, pb), _v_sub(pc, pb)) / area2
        cot_c = _v_dot(_v_sub(pa, pc), _v_sub(pb, pc)) / area2
        # Clamping negative cotangents avoids unstable negative graph weights on
        # obtuse / irregular triangles. A small edge fallback keeps connectivity.
        edge_weights[_edge_key(b, c)] += max(0.0, cot_a) * 0.5
        edge_weights[_edge_key(c, a)] += max(0.0, cot_b) * 0.5
        edge_weights[_edge_key(a, b)] += max(0.0, cot_c) * 0.5

    anisotropy = max(0.0, min(0.9, float(anisotropy)))
    adjacency = [dict() for _ in vertices]
    for (a, b), raw_weight in edge_weights.items():
        delta = _v_sub(vertices[b], vertices[a])
        length = _v_length(delta)
        if length <= 1.0e-10:
            continue
        direction = _v_mul(delta, 1.0 / length)
        combined_flow = _v_normalize(_v_add(flow_directions[a], flow_directions[b]))
        alignment = abs(_v_dot(direction, combined_flow)) if _v_length(combined_flow) > 1.0e-10 else 0.0
        directional_factor = max(0.12, 1.0 - anisotropy * alignment * alignment)
        base_weight = max(raw_weight, 0.2 / length)
        weight = base_weight * directional_factor
        adjacency[a][b] = weight
        adjacency[b][a] = weight
        edge_lengths[(a, b)] = length

    # The edge set above contains every edge in the selected triangle patch.
    return adjacency, edge_lengths


def _boundary_distances(vertex_count, adjacency, vertices, boundary_vertices):
    """Geodesic graph distance to the shoreline using edge lengths."""
    distances = [float("inf")] * vertex_count
    heap = []
    for index in boundary_vertices:
        distances[index] = 0.0
        heapq.heappush(heap, (0.0, index))

    while heap:
        distance, vertex = heapq.heappop(heap)
        if distance != distances[vertex]:
            continue
        for neighbor, _weight in adjacency[vertex].items():
            edge_length = _v_length(_v_sub(vertices[neighbor], vertices[vertex]))
            candidate = distance + edge_length
            if candidate + 1.0e-10 < distances[neighbor]:
                distances[neighbor] = candidate
                heapq.heappush(heap, (candidate, neighbor))
    return distances


def _priority_flood(ground_height, adjacency, boundary_vertices):
    """Mesh version of Priority-Flood: lowest spill level from any shoreline vertex."""
    levels = [float("inf")] * len(ground_height)
    heap = []
    for index in boundary_vertices:
        levels[index] = ground_height[index]
        heapq.heappush(heap, (levels[index], index))

    while heap:
        level, vertex = heapq.heappop(heap)
        if level != levels[vertex]:
            continue
        for neighbor in adjacency[vertex]:
            candidate = max(level, ground_height[neighbor])
            if candidate + 1.0e-12 < levels[neighbor]:
                levels[neighbor] = candidate
                heapq.heappush(heap, (candidate, neighbor))

    if any(not math.isfinite(value) for value in levels):
        raise ValueError("Priority-Flood could not reach every vertex from the shoreline")
    return levels


def _solve_harmonic_field(initial, boundary_values, boundary_vertices, adjacency, iterations, relaxation=0.85):
    """Interpolate shoreline potential over an irregular triangle patch."""
    values = list(initial)
    fixed = set(boundary_vertices)
    for index in fixed:
        values[index] = boundary_values[index]
    relaxation = max(0.05, min(1.0, float(relaxation)))
    rows = [tuple(neighbors.items()) for neighbors in adjacency]
    totals = [sum(weight for _neighbor, weight in row) for row in rows]

    for _ in range(max(0, int(iterations))):
        updated = list(values)
        max_delta = 0.0
        for index, row in enumerate(rows):
            total = totals[index]
            if index in fixed or total <= 1.0e-12:
                continue
            weighted_sum = 0.0
            for neighbor, weight in row:
                weighted_sum += values[neighbor] * weight
            average = weighted_sum / total
            candidate = values[index] + relaxation * (average - values[index])
            max_delta = max(max_delta, abs(candidate - values[index]))
            updated[index] = candidate
        values = updated
        if max_delta < 1.0e-5:
            break
    return values


def _smooth_constrained_field(values, lower_height, upper_height, boundary_vertices, adjacency, iterations, strength=0.45):
    """Diffuse the free-surface field while preserving a minimum bed clearance."""
    current = list(values)
    fixed = set(boundary_vertices)
    strength = max(0.01, min(0.9, float(strength)))
    rows = [tuple(neighbors.items()) for neighbors in adjacency]
    totals = [sum(weight for _neighbor, weight in row) for row in rows]
    for _ in range(max(0, int(iterations))):
        updated = list(current)
        max_delta = 0.0
        for index, row in enumerate(rows):
            total = totals[index]
            if index in fixed or total <= 1.0e-12:
                continue
            weighted_sum = 0.0
            for neighbor, weight in row:
                weighted_sum += current[neighbor] * weight
            average = weighted_sum / total
            candidate = current[index] + strength * (average - current[index])
            # Priority-Flood supplies the initial fill level, but is deliberately
            # not a hard post-smoothing clamp: that would preserve stair-step
            # plateaus. The final field only has to stay above the bed and below
            # the maximum depth envelope.
            candidate = max(lower_height[index], min(upper_height[index], candidate))
            max_delta = max(max_delta, abs(candidate - current[index]))
            updated[index] = candidate
        current = updated
        if max_delta < 1.0e-5:
            break
    for index in fixed:
        current[index] = lower_height[index]
    return current


def _make_water_component(
    source_vertices,
    source_faces,
    subdivision_levels,
    reference_radius,
    nominal_depth,
    maximum_depth,
    shoreline_fade_width,
    harmonic_iterations,
    smoothing_iterations,
    smoothing_strength,
    flow_anisotropy,
    normals_inward=True,
):
    """Build a closed water-volume shell from a terrain bed and solved free surface."""
    bottom_vertices, faces = _subdivide_triangles(source_vertices, source_faces, subdivision_levels)
    if not faces:
        raise ValueError("component has no triangles after subdivision")

    boundary_edges, nonmanifold_edges, boundary = _boundary_edges_and_vertices(faces)
    if not boundary:
        raise ValueError("subdivided component has no shoreline boundary")

    radii = [_v_length(point) for point in bottom_vertices]
    if min(radii, default=0.0) <= 1.0e-6:
        raise ValueError("component contains a vertex at the SphereWorld origin")
    reference_radius = max(1.0e-3, float(reference_radius))

    # Effective elevation for g(r) = g_ref * R_ref / r. Its derivative
    # reproduces the game's radial gravity field; constant values are spherical
    # equipotential surfaces, while a varying field permits downstream slope.
    ground_height = [
        -reference_radius * math.log(radius / reference_radius)
        for radius in radii
    ]

    normals, flows, alignments = _compute_vertex_normals_and_flow(
        bottom_vertices, faces, normals_inward=normals_inward
    )
    adjacency, edge_lengths = _build_anisotropic_weights(
        bottom_vertices, faces, flows, flow_anisotropy
    )
    distances = _boundary_distances(len(bottom_vertices), adjacency, bottom_vertices, boundary)
    if shoreline_fade_width <= 0.0:
        positive_lengths = sorted(edge_lengths.values())
        average_edge = positive_lengths[len(positive_lengths) // 2] if positive_lengths else 1.0
        fade_width = max(average_edge * 3.0, nominal_depth * 2.0, 1.0e-3)
    else:
        fade_width = float(shoreline_fade_width)

    spill_height = _priority_flood(ground_height, adjacency, boundary)
    harmonic_height = _solve_harmonic_field(
        ground_height, ground_height, boundary, adjacency, harmonic_iterations
    )

    candidate_height = []
    lower_height = []
    upper_height = []
    for index, radius in enumerate(radii):
        fade = _smoothstep01(distances[index] / fade_width)
        # Normal alignment distinguishes a walkable bed from a wall/overhang.
        # It attenuates the target depth on steeply facing-away surfaces without
        # abruptly deleting their geometry.
        alignment_factor = _smoothstep01((alignments[index] + 0.15) / 0.9)
        depth_factor = 0.2 + 0.8 * alignment_factor
        requested_depth = max(0.0, nominal_depth) * fade * depth_factor
        requested_depth = min(requested_depth, max(0.0, maximum_depth) * depth_factor)
        target_height = ground_height[index] + reference_radius * math.log(
            radius / max(1.0e-6, radius - requested_depth)
        )
        candidate_height.append(max(spill_height[index], harmonic_height[index], target_height))
        minimum_interior_depth = min(0.05, max(0.005, maximum_depth * 0.01))
        minimum_height = ground_height[index] + reference_radius * math.log(
            radius / max(1.0e-6, radius - minimum_interior_depth * depth_factor)
        )
        lower_height.append(minimum_height)

        allowed_depth = max(0.0, maximum_depth) * depth_factor
        upper_height.append(
            ground_height[index] + reference_radius * math.log(
                radius / max(1.0e-6, radius - allowed_depth)
            )
        )

    # Keep a tiny non-zero seam thickness so the side-wall strip is a valid
    # geometric surface instead of a zero-area ring. It is far below normal
    # scene scale and can be changed centrally if the target units differ.
    shoreline_seam_thickness = min(0.02, max(0.001, maximum_depth * 0.01))
    for index in boundary:
        radius = radii[index]
        seam_height = ground_height[index] + reference_radius * math.log(
            radius / max(1.0e-6, radius - shoreline_seam_thickness)
        )
        candidate_height[index] = seam_height
        lower_height[index] = seam_height
        upper_height[index] = seam_height

    candidate_height = [
        max(lower_height[i], min(upper_height[i], candidate_height[i]))
        for i in range(len(bottom_vertices))
    ]
    top_height = _smooth_constrained_field(
        candidate_height,
        lower_height,
        upper_height,
        boundary,
        adjacency,
        smoothing_iterations,
        smoothing_strength,
    )

    top_vertices = []
    radial_depths = []
    for index, point in enumerate(bottom_vertices):
        radius = radii[index]
        top_radius = reference_radius * math.exp(-top_height[index] / reference_radius)
        top_radius = max(radius - max(0.0, maximum_depth), min(radius, top_radius))
        top_point = _v_mul(_v_normalize(point), top_radius)
        top_vertices.append(top_point)
        radial_depths.append(radius - top_radius)

    # Keep independent vertex layers and connect them with explicit shoreline
    # walls. A shared-vertex trick is not manifold when an internal chord joins
    # two boundary vertices, which occurs frequently in triangulated patches.
    vertex_count = len(bottom_vertices)
    output_vertices = list(bottom_vertices) + list(top_vertices)
    top_index = {index: vertex_count + index for index in range(vertex_count)}

    top_faces = []
    bottom_faces = []
    oriented_source_faces = []
    for face in faces:
        a, b, c = face
        ta, tb, tc = top_vertices[a], top_vertices[b], top_vertices[c]
        top_normal = _v_cross(_v_sub(tb, ta), _v_sub(tc, ta))
        top_centroid = _v_mul(_v_add(_v_add(ta, tb), tc), 1.0 / 3.0)
        if _v_dot(top_normal, _v_mul(top_centroid, -1.0)) < 0.0:
            oriented = (a, c, b)
        else:
            oriented = (a, b, c)
        oriented_source_faces.append(oriented)
        top_faces.append(tuple(top_index[i] for i in oriented))
        # The bottom is the opposite side of the same volume shell.
        bottom_faces.append((oriented[0], oriented[2], oriented[1]))

    # Build outward-facing shoreline walls. The directed boundary edge and the
    # oriented top normal determine the outside direction, including inner loops
    # around holes. No component-centroid heuristic is needed.
    incidence = _edge_incidence(faces)
    oriented_boundary_edges = []
    for oriented_face in oriented_source_faces:
        p0, p1, p2 = (top_vertices[i] for i in oriented_face)
        face_normal = _v_normalize(_v_cross(_v_sub(p1, p0), _v_sub(p2, p0)))
        for edge in ((oriented_face[0], oriented_face[1]),
                     (oriented_face[1], oriented_face[2]),
                     (oriented_face[2], oriented_face[0])):
            if incidence.get(_edge_key(*edge), 0) == 1:
                edge_vector = _v_sub(top_vertices[edge[1]], top_vertices[edge[0]])
                outward = _v_normalize(_v_cross(edge_vector, face_normal))
                oriented_boundary_edges.append((edge[0], edge[1], outward))

    wall_faces = []
    for a, b, outward in oriented_boundary_edges:
        ba = a
        bb = b
        ta = top_index[a]
        tb = top_index[b]
        wall_pair = [(ba, bb, tb), (ba, tb, ta)]
        for tri in wall_pair:
            pa, pb, pc = (output_vertices[index] for index in tri)
            wall_normal = _v_cross(_v_sub(pb, pa), _v_sub(pc, pa))
            if _v_dot(wall_normal, outward) < 0.0:
                wall_faces.append((tri[0], tri[2], tri[1]))
            else:
                wall_faces.append(tri)

    output_faces = top_faces + bottom_faces + wall_faces
    boundary_degree = defaultdict(int)
    for a, b in boundary_edges:
        boundary_degree[a] += 1
        boundary_degree[b] += 1
    branched_boundary_vertices = sum(1 for value in boundary_degree.values() if value != 2)

    nonzero_depth = [value for value in radial_depths if value > 1.0e-5]
    mean_depth = sum(radial_depths) / len(radial_depths) if radial_depths else 0.0
    max_depth = max(radial_depths, default=0.0)
    min_interior_depth = min(
        (radial_depths[i] for i in range(len(radial_depths)) if i not in boundary),
        default=0.0,
    )

    return {
        "vertices": output_vertices,
        "faces": output_faces,
        "top_face_count": len(top_faces),
        "bottom_face_count": len(bottom_faces),
        "side_face_count": len(wall_faces),
        "source_triangles": len(source_faces),
        "subdivided_triangles": len(faces),
        "boundary_edges": len(boundary_edges),
        "nonmanifold_edges": len(nonmanifold_edges),
        "branched_boundary_vertices": branched_boundary_vertices,
        "mean_depth": mean_depth,
        "max_depth": max_depth,
        "min_interior_depth": min_interior_depth,
        "wet_vertices": len(nonzero_depth),
        "mean_normal_alignment": sum(alignments) / len(alignments) if alignments else 0.0,
        "low_alignment_vertices": sum(1 for value in alignments if value < 0.2),
        "mean_spill_depth": sum(max(0.0, spill_height[i] - ground_height[i]) for i in range(len(radii))) / len(radii),
        "reference_radius": reference_radius,
    }


def _check_edge_manifold(faces):
    incidence = _edge_incidence(faces)
    bad = sum(1 for count in incidence.values() if count != 2)
    maximum = max(incidence.values(), default=0)
    return bad == 0, bad, maximum


# -----------------------------------------------------------------------------
# SphereWorld lookup / evaluated region extraction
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
    objects = {}
    for collection in _iter_root_collections(root):
        for obj in collection.objects:
            objects[obj.name_full] = obj
    return list(objects.values())


def _find_world_root(context):
    active = getattr(context, "active_object", None)
    root = _ancestor_world_root(active)
    if root is not None:
        return root

    selected_roots = [obj for obj in getattr(context, "selected_objects", ()) if _is_world_root(obj)]
    if len(selected_roots) == 1:
        return selected_roots[0]

    roots = [obj for obj in context.scene.objects if _is_world_root(obj)] if context.scene else []
    if active is not None:
        exact = [obj for obj in roots if str(obj.get(PLANET_NAME_KEY, "")) == active.name]
        if len(exact) == 1:
            return exact[0]
        active_collections = {c.name_full for c in getattr(active, "users_collection", ())}
        matches = []
        for candidate in roots:
            root_collections = {c.name_full for c in _iter_root_collections(candidate)}
            if active_collections.intersection(root_collections):
                matches.append(candidate)
        if len(matches) == 1:
            return matches[0]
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
        if active.get(PLANET_ROLE_KEY) == PLANET_ROLE_VALUE or _ancestor_world_root(active) == root:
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
        raise RuntimeError("Several meshes are marked as planet_surface. Select the intended Planet Surface.")
    return None


def _resolve_world_and_planet(context):
    root = _find_world_root(context)
    if root is None:
        raise RuntimeError("SphereWorld Root not resolved. Return to the original SphereWorld scene.")
    planet = _find_planet_surface(root, context)
    if planet is None:
        raise RuntimeError(f"SphereWorld Root '{root.name}' has no resolvable Planet Surface mesh.")
    if planet.name not in context.view_layer.objects:
        raise RuntimeError(f"Planet mesh '{planet.name}' is not available in the active View Layer.")
    if planet.library is not None or planet.data.library is not None:
        raise RuntimeError(f"Planet mesh '{planet.name}' is linked and cannot be evaluated as an editable source.")
    return root, planet


def _read_region_mesh(context, root, planet):
    depsgraph = context.evaluated_depsgraph_get()
    evaluated_obj = planet.evaluated_get(depsgraph)
    evaluated_mesh = evaluated_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
    if evaluated_mesh is None:
        raise RuntimeError("Could not obtain evaluated Planet Surface mesh.")
    try:
        region_attr = evaluated_mesh.attributes.get(REGION_ATTRIBUTE)
        if region_attr is None:
            raise RuntimeError(f"Evaluated Planet Surface has no '{REGION_ATTRIBUTE}' attribute.")
        if region_attr.domain != "FACE" or region_attr.data_type != "INT":
            raise RuntimeError(f"'{REGION_ATTRIBUTE}' must be INT/FACE, found {region_attr.data_type}/{region_attr.domain}.")
        if len(region_attr.data) != len(evaluated_mesh.polygons):
            raise RuntimeError("Evaluated region attribute count does not match evaluated polygons; refusing unsafe mapping.")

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

        normal_inward = bool(planet.get("swp_normals_inward", True))
        return positions, dict(region_triangles), dict(region_face_counts), normal_inward
    finally:
        evaluated_obj.to_mesh_clear()


# -----------------------------------------------------------------------------
# Blender output helpers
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


def _create_output(context, root, output_vertices, output_faces, face_region_ids, face_component_ids, face_types, volume_closed):
    collection = _ensure_output_collection(context, root)
    mesh = bpy.data.meshes.new(GENERATED_OBJECT_NAME + "Mesh")
    mesh.from_pydata(output_vertices, [], output_faces)
    mesh.update(calc_edges=True)
    if len(mesh.polygons) != len(face_region_ids) or len(mesh.polygons) != len(face_types):
        bpy.data.meshes.remove(mesh)
        raise RuntimeError("Internal output attribute count mismatch after mesh creation.")

    region_attr = mesh.attributes.new(name=REGION_ATTRIBUTE, type="INT", domain="FACE")
    component_attr = mesh.attributes.new(name="SW_WaterComponentID", type="INT", domain="FACE")
    surface_type_attr = mesh.attributes.new(name="SW_WaterSurfaceType", type="INT", domain="FACE")
    for index in range(len(mesh.polygons)):
        region_attr.data[index].value = int(face_region_ids[index])
        component_attr.data[index].value = int(face_component_ids[index])
        surface_type_attr.data[index].value = int(face_types[index])

    _remove_previous_output(root)
    obj = bpy.data.objects.new(GENERATED_OBJECT_NAME, mesh)
    collection.objects.link(obj)
    obj.parent = root
    obj.matrix_parent_inverse.identity()
    obj.matrix_basis.identity()
    obj[GENERATED_FLAG] = True
    obj[GENERATED_ROOT_KEY] = root.name_full
    obj["sww_water_surface_schema"] = 4
    obj["sww_water_surface_source"] = str(root.get(PLANET_NAME_KEY, ""))
    obj["sww_water_representation"] = "closed_bed_and_free_surface"
    obj["sww_water_volume_edge_manifold"] = bool(volume_closed)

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
    bl_label = "Generate Water Volume"
    bl_description = "Generate a terrain-following bed and an independently solved free surface"
    bl_options = {"REGISTER", "UNDO"}

    subdivision_levels: IntProperty(
        name="Mesh Subdivision",
        description="Adds resolution for the independently generated upper surface; each level creates four times as many triangles",
        default=2, min=0, max=3,
    )
    nominal_depth: FloatProperty(
        name="Nominal Interior Depth",
        description="Target water thickness away from the shoreline, in SphereWorld units",
        default=2.0, min=0.0, max=1000.0, precision=3,
    )
    maximum_depth: FloatProperty(
        name="Maximum Water Depth",
        description="Hard limit on the radial water thickness; prevents the free surface from detaching too far from the bed",
        default=10.0, min=0.01, max=1000.0, precision=3,
    )
    shoreline_fade_width: FloatProperty(
        name="Shoreline Transition Width",
        description="Distance over which water depth grows from zero at the painted boundary to its interior target; 0 uses an automatic width",
        default=0.0, min=0.0, max=1000.0, precision=2,
    )
    harmonic_iterations: IntProperty(
        name="Boundary Level Solve",
        description="Iterations for harmonic interpolation of boundary gravitational potential",
        default=120, min=10, max=1000,
    )
    smoothing_iterations: IntProperty(
        name="Free Surface Smoothing",
        description="Smoothing iterations applied only to the independently generated upper surface field",
        default=48, min=0, max=500,
    )
    smoothing_strength: FloatProperty(
        name="Smoothing Strength",
        description="Relaxation strength for the upper surface field",
        default=0.4, min=0.01, max=0.9, precision=2,
    )
    flow_anisotropy: FloatProperty(
        name="Flow Anisotropy",
        description="Preserves more height variation along downhill flow and smooths more strongly across the flow direction",
        default=0.65, min=0.0, max=0.9, precision=2,
    )
    max_generated_faces: IntProperty(
        name="Maximum Generated Faces",
        description="Safety limit for the combined top and bottom water-volume mesh",
        default=MAX_GENERATED_FACES, min=1000, max=5000000,
    )

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and _find_world_root(context) is not None

    def execute(self, context):
        try:
            if context.mode != "OBJECT":
                raise RuntimeError("Switch to Object Mode before generating water.")
            root, planet = _resolve_world_and_planet(context)
            if self.nominal_depth > self.maximum_depth:
                raise ValueError("Nominal Interior Depth must not exceed Maximum Water Depth.")

            positions, region_triangles, source_face_counts, normals_inward = _read_region_mesh(context, root, planet)
            if not region_triangles:
                raise RuntimeError(f"No faces with {REGION_ATTRIBUTE} > 0 were found on evaluated Planet Surface.")

            reference_radius = float(root.get("swp_initial_planet_radius", 0.0))
            if reference_radius <= 1.0e-6:
                reference_radius = float(planet.get("swp_planet_radius_initial", 0.0))
            if reference_radius <= 1.0e-6:
                sorted_radii = sorted(_v_length(p) for p in positions if _v_length(p) > 1.0e-6)
                reference_radius = sorted_radii[len(sorted_radii) // 2] if sorted_radii else 1000.0

            output_vertices = []
            output_faces = []
            face_region_ids = []
            face_component_ids = []
            face_types = []
            report = [
                "SPHEREWORLD WATER VOLUME GENERATION REPORT",
                f"World root: {root.name}",
                f"Planet mesh: {planet.name}",
                "Algorithm: terrain bed + radial-potential free surface + mesh Priority-Flood + anisotropic cotangent smoothing",
                f"Reference radius: {reference_radius:.4f}",
                f"Mesh subdivision levels: {self.subdivision_levels}",
                f"Nominal interior depth: {self.nominal_depth:.4f}",
                f"Maximum water depth: {self.maximum_depth:.4f}",
                f"Shoreline transition width: {self.shoreline_fade_width:.4f} (0 = automatic)",
                f"Boundary level solve iterations: {self.harmonic_iterations}",
                f"Free surface smoothing iterations: {self.smoothing_iterations}",
                f"Free surface smoothing strength: {self.smoothing_strength:.3f}",
                f"Flow anisotropy: {self.flow_anisotropy:.3f}",
                f"Source face normals inward: {normals_inward}",
                f"Evaluated source vertices: {len(positions)}",
                "",
                "REGION / COMPONENT RESULTS",
            ]

            component_serial = 0
            total_source_triangles = 0
            total_bed_triangles = 0
            total_output_faces = 0
            processed = 0
            skipped = 0
            all_edge_manifold = True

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
                    type_offset = len(face_types)
                    try:
                        comp_vertices, comp_faces, _boundary, _boundary_edge_count, _nonmanifold, _branched = _extract_component(
                            positions, triangles, face_indices
                        )
                        result = _make_water_component(
                            comp_vertices,
                            comp_faces,
                            self.subdivision_levels,
                            reference_radius,
                            self.nominal_depth,
                            self.maximum_depth,
                            self.shoreline_fade_width,
                            self.harmonic_iterations,
                            self.smoothing_iterations,
                            self.smoothing_strength,
                            self.flow_anisotropy,
                            normals_inward,
                        )
                        count_faces = len(result["faces"])
                        if total_output_faces + count_faces > self.max_generated_faces:
                            raise RuntimeError(
                                f"combined face limit exceeded ({total_output_faces + count_faces} > {self.max_generated_faces}); "
                                "reduce Mesh Subdivision"
                            )

                        output_vertices.extend(result["vertices"])
                        output_faces.extend(tuple(vertex_offset + v for v in face) for face in result["faces"])
                        top_count = result["top_face_count"]
                        bottom_count = result["bottom_face_count"]
                        face_region_ids.extend([region_id] * count_faces)
                        face_component_ids.extend([component_serial] * count_faces)
                        side_count = result["side_face_count"]
                        face_types.extend([1] * top_count + [2] * bottom_count + [3] * side_count)

                        edge_ok, bad_edges, max_incidence = _check_edge_manifold(result["faces"])
                        all_edge_manifold = all_edge_manifold and edge_ok
                        warning_parts = []
                        if result["nonmanifold_edges"]:
                            warning_parts.append(f"source non-manifold edges={result['nonmanifold_edges']}")
                        if result["branched_boundary_vertices"]:
                            warning_parts.append(f"branched boundary vertices={result['branched_boundary_vertices']}")
                        if result["low_alignment_vertices"]:
                            warning_parts.append(f"low inward-normal alignment vertices={result['low_alignment_vertices']}")
                        if not edge_ok:
                            warning_parts.append(f"output edge incidence errors={bad_edges}, max incidence={max_incidence}")
                        warning = "; ".join(warning_parts) if warning_parts else "closed edge-manifold shell"

                        report.append(
                            f"  Component {local_index}: OK, source triangles={result['source_triangles']}, "
                            f"subdivided bed triangles={result['subdivided_triangles']}, "
                            f"shoreline edges={result['boundary_edges']}, "
                            f"source non-manifold edges={result['nonmanifold_edges']}, "
                            f"branched boundary vertices={result['branched_boundary_vertices']}, "
                            f"mean/max water depth={result['mean_depth']:.4f}/{result['max_depth']:.4f}, "
                            f"minimum interior depth={result['min_interior_depth']:.4f}, "
                            f"mean normal/up alignment={result['mean_normal_alignment']:.3f}, "
                            f"low-alignment vertices={result['low_alignment_vertices']}, "
                            f"mean flood-fill depth={result['mean_spill_depth']:.4f}, "
                            f"top faces={top_count}, bottom faces={bottom_count}, side faces={side_count}; {warning}"
                        )

                        total_bed_triangles += result["subdivided_triangles"]
                        total_output_faces += count_faces
                        region_output_faces += count_faces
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
                        del face_types[type_offset:]

                report.append(
                    f"Region {region_id}: source faces={source_face_counts.get(region_id, 0)}, "
                    f"source triangles={len(triangles)}, components={len(components)}, "
                    f"generated faces={region_output_faces}, processed={region_processed}, skipped={region_skipped}"
                )

            report.extend((
                "",
                "TOTALS",
                f"Source region triangles: {total_source_triangles}",
                f"Subdivided bed triangles: {total_bed_triangles}",
                f"Processed components: {processed}",
                f"Skipped components: {skipped}",
                f"Generated vertices: {len(output_vertices)}",
                f"Generated polygons: {len(output_faces)}",
                f"Output edge-manifold: {all_edge_manifold}",
                "",
                "Notes:",
                "- The bottom layer follows the evaluated painted terrain geometry; it is not levelled or smoothed.",
                "- The top layer is independent: its height is solved in the SphereWorld radial gravity potential.",
                "- Mesh Priority-Flood provides the initial local depression-fill level; boundary interpolation preserves a varying channel level.",
                "- The cotangent-weighted field solver smooths the upper surface after filling; the flood plateau is not a hard clamp.",
                "- Smoothing is reduced along the inferred downhill direction and stronger across it.",
                "- Source normals are used to estimate floor alignment and tangential downhill flow.",
                "- Maximum Water Depth limits the top-to-bed radial separation.",
                "- Top and bottom use separate vertex layers connected by explicit shoreline side walls.",
                "- This is geometric water reconstruction, not a time-dependent fluid simulation.",
            ))
            _write_report("\n".join(report))

            if not output_faces:
                raise RuntimeError("No valid water components were generated. See " + REPORT_TEXT_NAME + ".")

            output = _create_output(
                context, root, output_vertices, output_faces,
                face_region_ids, face_component_ids, face_types, all_edge_manifold,
            )
            for selected in list(context.selected_objects):
                selected.select_set(False)
            output.select_set(True)
            context.view_layer.objects.active = output

        except Exception as exc:
            self.report({"ERROR"}, f"Water volume generation failed: {type(exc).__name__}: {exc}")
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            f"Generated {len(output.data.polygons)} volume faces in {processed} component(s); skipped {skipped}. See {REPORT_TEXT_NAME}.",
        )
        return {"FINISHED"}


class SWWG_OT_DeleteGenerated(bpy.types.Operator):
    bl_idname = "swwg.delete_generated"
    bl_label = "Delete Generated Water"
    bl_description = "Delete generated water volumes belonging to the resolved SphereWorld Root"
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


class SWWG_PT_WaterSurfaceGenerator(bpy.types.Panel):
    bl_label = "Water Volume Generator"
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
        box.label(text="Generation", icon="MOD_BUILD")
        box.label(text="Painted regions define the water footprint.")
        box.label(text="Bed follows terrain; top is solved independently.")
        box.operator("swwg.generate_surface", text="Generate Water Volume", icon="MOD_BUILD")
        box.operator("swwg.delete_generated", text="Delete Generated Water", icon="TRASH")

        note = layout.box()
        note.label(text="Surface model", icon="INFO")
        note.label(text="Radial gravity potential + local depression filling")
        note.label(text="Normals guide floor alignment and downhill flow")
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
