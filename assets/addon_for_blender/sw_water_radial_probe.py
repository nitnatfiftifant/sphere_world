"""SphereWorld Water - radial geometry probe (prototype stage 1)

Run inside Blender 4.5+ with a SphereWorld scene open.
Select the SphereWorld root or its planet mesh, then Run Script.

This is a diagnostic only. It does NOT generate or modify water geometry.
It samples radial rays from the SphereWorld origin and measures how many
intersections each ray has with the evaluated primary planet surface mesh.

The report is stored in a Blender Text datablock named
SW_Water_Radial_Probe_Report and printed to the system console.
"""

import bpy
import math
import statistics
from mathutils import Vector
from mathutils.bvhtree import BVHTree

SAMPLE_COUNT = 8192
MAX_INTERSECTIONS_PER_RAY = 8
REPORT_TEXT_NAME = "SW_Water_Radial_Probe_Report"
WORLD_ROOT_FLAG = "swp_is_world_root"
WORLD_SURFACE_NAME_KEY = "swp_surface_mesh_name"
GEOMETRY_ROLE_KEY = "swp_geometry_role"


def find_world_root(context):
    candidates = []
    active = context.view_layer.objects.active
    if active is not None:
        current = active
        while current is not None:
            if bool(current.get(WORLD_ROOT_FLAG, False)):
                return current
            current = current.parent
    for obj in context.scene.objects:
        if bool(obj.get(WORLD_ROOT_FLAG, False)):
            candidates.append(obj)
    if len(candidates) == 1:
        return candidates[0]
    selected_roots = [obj for obj in context.selected_objects if bool(obj.get(WORLD_ROOT_FLAG, False))]
    if len(selected_roots) == 1:
        return selected_roots[0]
    raise RuntimeError("Could not identify one SphereWorld root. Select the world root or its planet mesh.")


def find_planet_mesh(root):
    stored_name = str(root.get(WORLD_SURFACE_NAME_KEY, ""))
    if stored_name:
        obj = bpy.data.objects.get(stored_name)
        if obj is not None and obj.type == "MESH":
            return obj
    stack = list(root.children)
    while stack:
        obj = stack.pop()
        if obj.type == "MESH" and obj.get(GEOMETRY_ROLE_KEY) == "planet_surface":
            return obj
        stack.extend(list(obj.children))
    raise RuntimeError("Primary planet surface mesh was not found from SphereWorld root metadata.")


def fibonacci_directions(count):
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(count):
        y = 1.0 - 2.0 * ((i + 0.5) / count)
        r = math.sqrt(max(0.0, 1.0 - y * y))
        theta = golden_angle * i
        yield Vector((math.cos(theta) * r, y, math.sin(theta) * r))


def percentile(values, p):
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = (len(ordered) - 1) * p
    lo = int(math.floor(index))
    hi = int(math.ceil(index))
    if lo == hi:
        return ordered[lo]
    t = index - lo
    return ordered[lo] * (1.0 - t) + ordered[hi] * t


def run_probe():
    context = bpy.context
    root = find_world_root(context)
    planet = find_planet_mesh(root)
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = planet.evaluated_get(depsgraph)
    evaluated_mesh = evaluated.to_mesh(preserve_all_data_layers=False, depsgraph=depsgraph)
    if evaluated_mesh is None or not evaluated_mesh.vertices or not evaluated_mesh.polygons:
        raise RuntimeError("Evaluated planet mesh is empty.")

    try:
        root_inverse = root.matrix_world.inverted_safe()
        object_to_root = root_inverse @ evaluated.matrix_world
        vertices = [object_to_root @ vertex.co for vertex in evaluated_mesh.vertices]
        polygons = [list(poly.vertices) for poly in evaluated_mesh.polygons if len(poly.vertices) >= 3]
        if not polygons:
            raise RuntimeError("Planet mesh has no valid polygons.")

        bvh = BVHTree.FromPolygons(vertices, polygons, all_triangles=False, epsilon=0.0)
        if bvh is None:
            raise RuntimeError("Could not build BVH from evaluated planet geometry.")

        max_radius = max(v.length for v in vertices)
        min_radius = min(v.length for v in vertices)
        bbox_diag = (max(v.x for v in vertices) - min(v.x for v in vertices)) ** 2
        bbox_diag += (max(v.y for v in vertices) - min(v.y for v in vertices)) ** 2
        bbox_diag += (max(v.z for v in vertices) - min(v.z for v in vertices)) ** 2
        ray_limit = max(math.sqrt(bbox_diag) * 2.5, max_radius * 2.5, 1.0)
        epsilon = max(max_radius * 1.0e-7, 1.0e-5)

        hit_counts = []
        first_hits = []
        second_hits = []
        all_hits = []
        missed = 0
        truncated = 0

        for direction in fibonacci_directions(SAMPLE_COUNT):
            origin = Vector((0.0, 0.0, 0.0))
            distances = []
            travelled = 0.0
            for _ in range(MAX_INTERSECTIONS_PER_RAY):
                location, normal, face_index, distance = bvh.ray_cast(origin, direction, ray_limit)
                if location is None:
                    break
                absolute_distance = travelled + float(distance)
                if absolute_distance <= epsilon:
                    advance = epsilon * 10.0
                    origin += direction * advance
                    travelled += advance
                    continue
                distances.append(absolute_distance)
                advance = float(distance) + epsilon * 10.0
                origin += direction * advance
                travelled += advance
                if travelled >= ray_limit:
                    break
            if not distances:
                missed += 1
            if len(distances) >= MAX_INTERSECTIONS_PER_RAY:
                truncated += 1
            hit_counts.append(len(distances))
            if distances:
                first_hits.append(distances[0])
                all_hits.extend(distances)
            if len(distances) > 1:
                second_hits.append(distances[1])

        histogram = {}
        for count in hit_counts:
            histogram[count] = histogram.get(count, 0) + 1

        lines = []
        lines.append("SPHEREWORLD WATER - RADIAL GEOMETRY PROBE")
        lines.append("=" * 54)
        lines.append(f"World root: {root.name}")
        lines.append(f"Planet mesh: {planet.name}")
        lines.append(f"Samples: {SAMPLE_COUNT}")
        lines.append(f"Evaluated vertices: {len(vertices)}")
        lines.append(f"Evaluated polygons: {len(polygons)}")
        lines.append(f"Vertex radial range: {min_radius:.6f} .. {max_radius:.6f}")
        lines.append(f"Ray misses: {missed} ({missed / SAMPLE_COUNT * 100.0:.2f}%)")
        lines.append(f"Ray intersection histogram: {dict(sorted(histogram.items()))}")
        lines.append(f"Rays with 2+ intersections: {sum(v for k, v in histogram.items() if k >= 2)} ({sum(v for k, v in histogram.items() if k >= 2) / SAMPLE_COUNT * 100.0:.2f}%)")
        lines.append(f"Rays truncated at {MAX_INTERSECTIONS_PER_RAY} hits: {truncated}")
        if first_hits:
            lines.append("")
            lines.append("FIRST INTERSECTION RADIAL DISTANCE")
            lines.append(f"min:    {min(first_hits):.6f}")
            lines.append(f"p05:    {percentile(first_hits, 0.05):.6f}")
            lines.append(f"p25:    {percentile(first_hits, 0.25):.6f}")
            lines.append(f"median: {statistics.median(first_hits):.6f}")
            lines.append(f"p75:    {percentile(first_hits, 0.75):.6f}")
            lines.append(f"p95:    {percentile(first_hits, 0.95):.6f}")
            lines.append(f"max:    {max(first_hits):.6f}")
        if second_hits:
            lines.append("")
            lines.append("SECOND INTERSECTION RADIAL DISTANCE")
            lines.append(f"min:    {min(second_hits):.6f}")
            lines.append(f"median: {statistics.median(second_hits):.6f}")
            lines.append(f"max:    {max(second_hits):.6f}")
        lines.append("")
        lines.append("Interpretation:")
        lines.append("- 1 hit per ray is consistent with a star-shaped shell for the sampled directions.")
        lines.append("- 2+ hits indicate overhangs, folds, cavities, or other radial ambiguity.")
        lines.append("- This probe does not decide whether a hit belongs to a lake floor; it measures geometry only.")
        lines.append("- No scene objects or mesh data were modified.")
        report = "\n".join(lines)

        text_block = bpy.data.texts.get(REPORT_TEXT_NAME) or bpy.data.texts.new(REPORT_TEXT_NAME)
        text_block.clear()
        text_block.write(report)
        print("\n" + report + "\n")
        return report
    finally:
        evaluated.to_mesh_clear()


try:
    run_probe()
except Exception as exc:
    message = f"[SW Water Radial Probe] ERROR: {type(exc).__name__}: {exc}"
    print(message)
    raise
