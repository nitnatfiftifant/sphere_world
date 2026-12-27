bl_info = {
    "name": "SphereWorld Water Surface Generator",
    "author": "SphereWorld",
    "version": (0, 8, 0),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SW Water",
    "description": "Reconstruct water surfaces from painted SphereWorld regions",
    "category": "3D View",
}

"""SphereWorld Water Surface Generator 0.8.0

The region attribute is a footprint, not a finished water mesh.

This version deliberately avoids QuadriFlow. QuadriFlow rejected the user's
main region because its boundary graph was branched, failed on another region,
and returned inconsistent boundaries on tiny patches.

Generation:
- Read all evaluated faces carrying SW_WaterRegionID > 0.
- Split only by edge connectivity. Boundary vertices are NOT required to have
  degree two; branches, holes and multiple boundary loops are allowed.
- Subdivide the region triangles using shared edge midpoints.
- Pin every vertex on an open or non-manifold region edge.
- Relax only interior vertices toward the harmonic/minimal-surface solution.
  This is the actual reconstruction step: interior terrain relief is removed
  while the painted shoreline remains fixed.
- Combine every processed component into one output object.

This is an open water surface preview. It is not a closed volume, a physical
fluid simulation, or an exact underwater-containment representation.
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


def _find_boundary_vertices(faces):
    incidence = _edge_incidence(faces)
    boundary_edges = [edge for edge, count in incidence.items() if count == 1]
    nonmanifold_edges = [edge for edge, count in incidence.items() if count > 2]
    pinned = set()
    for a, b in boundary_edges + nonmanifold_edges:
        pinned.add(a)
        pinned.add(b)
    return pinned, len(boundary_edges), len(nonmanifold_edges)


def _build_neighbors(vertex_count, faces):
    neighbors = [set() for _ in range(vertex_count)]
    for a, b, c in faces:
        neighbors[a].update((b, c))
        neighbors[b].update((a, c))
        neighbors[c].update((a, b))
    return [tuple(sorted(items)) for items in neighbors]


def _harmonic_relax(vertices, faces, pinned, iterations, strength):
    """Move interior vertices toward the fixed-boundary harmonic surface."""
    if iterations <= 0:
        return list(vertices)

    neighbors = _build_neighbors(len(vertices), faces)
    current = list(vertices)

    for _ in range(iterations):
        updated = list(current)
        for index, adjacent in enumerate(neighbors):
            if index in pinned or not adjacent:
                continue
            sx = sy = sz = 0.0
            for neighbor_index in adjacent:
                point = current[neighbor_index]
                sx += point[0]
                sy += point[1]
                sz += point[2]
            inv_count = 1.0 / len(adjacent)
            average = (sx * inv_count, sy * inv_count, sz * inv_count)
            point = current[index]
            updated[index] = (
                point[0] + strength * (average[0] - point[0]),
                point[1] + strength * (average[1] - point[1]),
                point[2] + strength * (average[2] - point[2]),
            )
        current = updated

    return current


def _compute_vertex_normals(vertices, faces):
    normals = [[0.0, 0.0, 0.0] for _ in vertices]
    for a, b, c in faces:
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        ab = _v_sub(pb, pa)
        ac = _v_sub(pc, pa)
        # Area-weighted face normal.
        nx = ab[1] * ac[2] - ab[2] * ac[1]
        ny = ab[2] * ac[0] - ab[0] * ac[2]
        nz = ab[0] * ac[1] - ab[1] * ac[0]
        for index in (a, b, c):
            normals[index][0] += nx
            normals[index][1] += ny
            normals[index][2] += nz
    return [_v_normalize(tuple(normal)) for normal in normals]


def _reconstruct_component(
    source_vertices,
    source_faces,
    subdivision_levels,
    smoothing_iterations,
    smoothing_strength,
    normal_offset,
):
    """Create a denser membrane, relax it to the harmonic surface, keep shore fixed."""
    source_pinned, source_boundary_edges, source_nonmanifold_edges, branched_vertices = _boundary_summary(source_faces)
    if source_boundary_edges == 0 and source_nonmanifold_edges == 0:
        raise ValueError("component has no shoreline boundary")

    refined_vertices, refined_faces = _subdivide_triangles(
        source_vertices,
        source_faces,
        subdivision_levels,
    )
    pinned, refined_boundary_edges, refined_nonmanifold_edges = _find_boundary_vertices(refined_faces)
    if not pinned:
        raise RuntimeError("could not identify shoreline vertices after subdivision")

    before = list(refined_vertices)
    relaxed = _harmonic_relax(
        refined_vertices,
        refined_faces,
        pinned,
        smoothing_iterations,
        smoothing_strength,
    )

    if normal_offset != 0.0:
        normals = _compute_vertex_normals(relaxed, refined_faces)
        relaxed = [
            _v_add(point, _v_mul(normal, normal_offset))
            for point, normal in zip(relaxed, normals)
        ]

    displacement = [
        _v_length(_v_sub(after, original))
        for original, after in zip(before, relaxed)
    ]
    mean_displacement = sum(displacement) / len(displacement) if displacement else 0.0
    max_displacement = max(displacement, default=0.0)

    return (
        relaxed,
        refined_faces,
        len(source_faces),
        source_boundary_edges,
        source_nonmanifold_edges,
        branched_vertices,
        refined_boundary_edges,
        refined_nonmanifold_edges,
        mean_displacement,
        max_displacement,
    )


def _boundary_summary(faces):
    incidence = _edge_incidence(faces)
    boundary_edges = [edge for edge, count in incidence.items() if count == 1]
    nonmanifold_edges = [edge for edge, count in incidence.items() if count > 2]
    degree = defaultdict(int)
    for a, b in boundary_edges:
        degree[a] += 1
        degree[b] += 1
    branched = sum(1 for value in degree.values() if value != 2)
    pinned = set()
    for a, b in boundary_edges + nonmanifold_edges:
        pinned.add(a)
        pinned.add(b)
    return pinned, len(boundary_edges), len(nonmanifold_edges), branched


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
    obj["sww_water_surface_schema"] = 2
    obj["sww_water_surface_source"] = str(root.get(PLANET_NAME_KEY, ""))

    mesh.materials.append(_ensure_water_material())
    for polygon in mesh.polygons:
        polygon.material_index = 0
    obj.display_type = "TEXTURED"
    return obj


# -----------------------------------------------------------------------------
# Generator operator
# -----------------------------------------------------------------------------


class SWWG_OT_GenerateSurface(bpy.types.Operator):
    bl_idname = "swwg.generate_surface"
    bl_label = "Generate Water Surface"
    bl_description = "Reconstruct all painted water regions as one smoothed surface mesh"
    bl_options = {"REGISTER", "UNDO"}

    subdivision_levels: IntProperty(
        name="Subdivision Levels",
        description="Uniformly subdivide the footprint before reconstruction; each level creates four times as many triangles",
        default=1,
        min=0,
        max=2,
    )
    smoothing_iterations: IntProperty(
        name="Flattening Iterations",
        description="Iterations of fixed-boundary harmonic relaxation; more iterations flatten deeper interior relief",
        default=160,
        min=0,
        max=1000,
    )
    smoothing_strength: FloatProperty(
        name="Relaxation Strength",
        description="Per-iteration movement toward the neighbor average; values below 1 are stable for this explicit solver",
        default=0.65,
        min=0.05,
        max=0.95,
        precision=2,
    )
    normal_offset: FloatProperty(
        name="Surface Offset",
        description="Offset the reconstructed surface along its final vertex normals, in SphereWorld units",
        default=0.25,
        min=-100.0,
        max=100.0,
        precision=3,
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
                "Algorithm: shared-edge subdivision + fixed-shoreline harmonic surface reconstruction",
                f"Subdivision levels: {self.subdivision_levels}",
                f"Flattening iterations: {self.smoothing_iterations}",
                f"Relaxation strength: {self.smoothing_strength:.2f}",
                f"Normal offset: {self.normal_offset:.4f}",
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
                        result = _reconstruct_component(
                            comp_vertices,
                            comp_faces,
                            self.subdivision_levels,
                            self.smoothing_iterations,
                            self.smoothing_strength,
                            self.normal_offset,
                        )
                        (
                            rebuilt_vertices,
                            rebuilt_faces,
                            source_triangle_count,
                            source_boundary_edges,
                            source_nonmanifold_edges,
                            branched_vertices,
                            rebuilt_boundary_edges,
                            rebuilt_nonmanifold_edges,
                            mean_displacement,
                            max_displacement,
                        ) = result

                        anticipated_total = total_output_faces + len(rebuilt_faces)
                        if anticipated_total > self.max_generated_faces:
                            raise RuntimeError(
                                f"face limit exceeded ({anticipated_total} > {self.max_generated_faces}); "
                                "reduce Subdivision Levels"
                            )

                        output_vertices.extend(rebuilt_vertices)
                        output_faces.extend(tuple(vertex_offset + index for index in face) for face in rebuilt_faces)
                        count = len(rebuilt_faces)
                        face_region_ids.extend([region_id] * count)
                        face_component_ids.extend([component_serial] * count)

                        warning_parts = []
                        if source_nonmanifold_edges:
                            warning_parts.append(f"source non-manifold edges={source_nonmanifold_edges} (pinned)")
                        if branched_vertices:
                            warning_parts.append(f"branched boundary vertices={branched_vertices} (pinned, not skipped)")
                        if rebuilt_nonmanifold_edges:
                            warning_parts.append(f"refined non-manifold edges={rebuilt_nonmanifold_edges}")
                        warning = "; ".join(warning_parts) if warning_parts else "boundary graph valid"

                        report.append(
                            f"  Component {local_index}: OK, source triangles={source_triangle_count}, "
                            f"source boundary edges={source_boundary_edges}, branched vertices={branched_vertices}, "
                            f"source non-manifold edges={source_nonmanifold_edges}, output faces={count}, "
                            f"output boundary edges={rebuilt_boundary_edges}, "
                            f"mean reconstruction displacement={mean_displacement:.5f}, "
                            f"max={max_displacement:.5f}; {warning}"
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
                "- Disconnected islands are combined into one output object.",
                "- Branching boundary vertices are pinned instead of rejected.",
                "- Interior vertices converge toward a harmonic/minimal-surface solution bounded by the shoreline.",
                "- No QuadriFlow operator is used.",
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
        box.label(text="All faces with SW_WaterRegionID > 0 are processed.")
        box.label(text="The region boundary is fixed; its interior is reconstructed.")
        box.operator("swwg.generate_surface", text="Generate Water Surface", icon="MOD_BUILD")
        box.operator("swwg.delete_generated", text="Delete Generated Water", icon="TRASH")

        note = layout.box()
        note.label(text="Algorithm", icon="INFO")
        note.label(text="Subdivision + fixed-shoreline harmonic reconstruction")
        note.label(text="Branched boundaries are pinned, not rejected.")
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
