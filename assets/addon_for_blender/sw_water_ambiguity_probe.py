"""SphereWorld Water - radial ambiguity locator

Run in Blender with the SphereWorld scene open. Diagnostic only: no scene data
is modified. Creates two Text datablocks:
  SW_Water_Ambiguity_Report  - clustered summary
  SW_Water_Ambiguity_Rays    - CSV with every direction having 2+ hits

Coordinates and directions are expressed in SphereWorld root-local space.
"""

import bpy
import math
from mathutils import Vector
from mathutils.bvhtree import BVHTree

SAMPLE_COUNT = 32768
MAX_INTERSECTIONS_PER_RAY = 12
REPORT_NAME = "SW_Water_Ambiguity_Report"
CSV_NAME = "SW_Water_Ambiguity_Rays"
ROOT_FLAG = "swp_is_world_root"
SURFACE_NAME_KEY = "swp_surface_mesh_name"
ROLE_KEY = "swp_geometry_role"


def find_root(context):
    active = context.view_layer.objects.active
    current = active
    while current is not None:
        if bool(current.get(ROOT_FLAG, False)):
            return current
        current = current.parent
    roots = [o for o in context.scene.objects if bool(o.get(ROOT_FLAG, False))]
    if len(roots) == 1:
        return roots[0]
    selected = [o for o in context.selected_objects if bool(o.get(ROOT_FLAG, False))]
    if len(selected) == 1:
        return selected[0]
    raise RuntimeError("Select the SphereWorld root or its planet mesh.")


def find_planet(root):
    name = str(root.get(SURFACE_NAME_KEY, ""))
    obj = bpy.data.objects.get(name) if name else None
    if obj is not None and obj.type == 'MESH':
        return obj
    stack = list(root.children)
    while stack:
        obj = stack.pop()
        if obj.type == 'MESH' and obj.get(ROLE_KEY) == 'planet_surface':
            return obj
        stack.extend(obj.children)
    raise RuntimeError("Primary planet surface mesh not found.")


def directions(count):
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(count):
        y = 1.0 - 2.0 * ((i + 0.5) / count)
        r = math.sqrt(max(0.0, 1.0 - y*y))
        a = golden * i
        yield Vector((math.cos(a)*r, y, math.sin(a)*r))


def percentile(values, p):
    if not values:
        return float('nan')
    values = sorted(values)
    x = (len(values)-1)*p
    lo, hi = int(math.floor(x)), int(math.ceil(x))
    return values[lo] if lo == hi else values[lo]*(hi-x) + values[hi]*(x-lo)


def cluster_records(records, angular_limit):
    # Union-find over the relatively small set of ambiguous directions.
    parent = list(range(len(records)))
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    cos_limit = math.cos(angular_limit)
    for i in range(len(records)):
        di = records[i]['direction']
        for j in range(i+1, len(records)):
            if di.dot(records[j]['direction']) >= cos_limit:
                union(i, j)
    groups = {}
    for i, rec in enumerate(records):
        groups.setdefault(find(i), []).append(rec)
    return sorted(groups.values(), key=len, reverse=True)


def run():
    context = bpy.context
    root = find_root(context)
    planet = find_planet(root)
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = planet.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh(preserve_all_data_layers=False, depsgraph=depsgraph)
    if mesh is None or not mesh.vertices or not mesh.polygons:
        raise RuntimeError("Evaluated planet mesh is empty.")
    try:
        to_root = root.matrix_world.inverted_safe() @ evaluated.matrix_world
        vertices = [to_root @ v.co for v in mesh.vertices]
        faces = [list(p.vertices) for p in mesh.polygons if len(p.vertices) >= 3]
        bvh = BVHTree.FromPolygons(vertices, faces, all_triangles=False, epsilon=0.0)
        if bvh is None:
            raise RuntimeError("Could not build BVH.")
        max_radius = max(v.length for v in vertices)
        bounds = [max(v.x for v in vertices)-min(v.x for v in vertices),
                  max(v.y for v in vertices)-min(v.y for v in vertices),
                  max(v.z for v in vertices)-min(v.z for v in vertices)]
        ray_limit = max(math.sqrt(sum(v*v for v in bounds))*2.5, max_radius*2.5, 1.0)
        epsilon = max(max_radius*1.0e-7, 1.0e-5)
        records, histogram = [], {}
        all_gap_values, normal_dots = [], []
        for sample_index, direction in enumerate(directions(SAMPLE_COUNT)):
            origin = Vector((0,0,0))
            travelled = 0.0
            hits = []
            for _ in range(MAX_INTERSECTIONS_PER_RAY):
                loc, normal, face_index, distance = bvh.ray_cast(origin, direction, ray_limit)
                if loc is None:
                    break
                absolute = travelled + float(distance)
                if absolute > epsilon:
                    hits.append((absolute, loc.copy(), normal.copy(), int(face_index)))
                advance = float(distance) + epsilon*10.0
                origin += direction * advance
                travelled += advance
                if travelled >= ray_limit:
                    break
            histogram[len(hits)] = histogram.get(len(hits), 0) + 1
            if len(hits) >= 2:
                radii = [h[0] for h in hits]
                gaps = [radii[k+1]-radii[k] for k in range(len(radii)-1)]
                all_gap_values.extend(gaps)
                dots = [direction.dot(h[2].normalized()) for h in hits]
                normal_dots.extend(dots)
                records.append({'index': sample_index, 'direction': direction.copy(),
                                'hits': hits, 'gaps': gaps, 'normal_dots': dots})

        # Mean angular spacing for a near-uniform spherical point set.
        angular_limit = min(0.03, 1.8 * math.sqrt(4.0*math.pi/SAMPLE_COUNT))
        clusters = cluster_records(records, angular_limit)
        lines = ["SPHEREWORLD WATER - RADIAL AMBIGUITY LOCATOR", "="*58,
                 f"World root: {root.name}", f"Planet mesh: {planet.name}",
                 f"Samples: {SAMPLE_COUNT}", f"Evaluated vertices: {len(vertices)}",
                 f"Evaluated polygons: {len(faces)}",
                 f"Hit histogram: {dict(sorted(histogram.items()))}",
                 f"Ambiguous directions (2+ hits): {len(records)} ({len(records)/SAMPLE_COUNT*100:.3f}%)",
                 f"Angular clustering threshold: {math.degrees(angular_limit):.4f} degrees",
                 f"Ambiguous-direction clusters: {len(clusters)}", "",
                 "CLUSTERS (root-local direction; not a world-space location)"]
        for ci, group in enumerate(clusters[:40], 1):
            avg = Vector((0,0,0))
            for rec in group:
                avg += rec['direction']
            avg.normalize()
            hit_counts = {}
            for rec in group:
                n = len(rec['hits'])
                hit_counts[n] = hit_counts.get(n, 0) + 1
            gaps = [g for rec in group for g in rec['gaps']]
            lines.append(f"{ci:02d}. rays={len(group):4d} | hits={dict(sorted(hit_counts.items()))} | "
                         f"dir=({avg.x:+.5f}, {avg.y:+.5f}, {avg.z:+.5f}) | "
                         f"radial_gap_min/med/max={min(gaps):.3f}/{percentile(gaps,.5):.3f}/{max(gaps):.3f}")
        if len(clusters) > 40:
            lines.append(f"... {len(clusters)-40} smaller clusters omitted from summary; all rays are in CSV.")
        lines += ["", "INTERPRETATION", 
                  "- A cluster marks a localized angular region with multiple surface crossings.",
                  "- A radial gap is the distance between consecutive crossings on one ray.",
                  "- Normal dot direction near +1/-1 helps identify outward/inward-facing crossings, but is not a semantic floor/ceiling label.",
                  "- Cluster boundaries depend on sampling density; this is a locator, not a final topology classifier.",
                  "- No scene objects or mesh data were modified."]
        report = "\n".join(lines)

        csv_lines = ["sample_index,dir_x,dir_y,dir_z,hit_index,radius,point_x,point_y,point_z,normal_x,normal_y,normal_z,normal_dot,face_index"]
        for rec in records:
            d = rec['direction']
            for hi, (radius, point, normal, face_index) in enumerate(rec['hits']):
                nd = rec['normal_dots'][hi]
                csv_lines.append(f"{rec['index']},{d.x:.7f},{d.y:.7f},{d.z:.7f},{hi+1},{radius:.6f},"
                                 f"{point.x:.6f},{point.y:.6f},{point.z:.6f},"
                                 f"{normal.x:.6f},{normal.y:.6f},{normal.z:.6f},{nd:.6f},{face_index}")
        for name, content in ((REPORT_NAME, report), (CSV_NAME, "\n".join(csv_lines))):
            block = bpy.data.texts.get(name) or bpy.data.texts.new(name)
            block.clear()
            block.write(content)
        print("\n" + report + "\n")
        print(f"[SW Water Ambiguity Probe] Detailed CSV rows: {len(csv_lines)-1}; stored in Text datablock '{CSV_NAME}'.")
        return report
    finally:
        evaluated.to_mesh_clear()


try:
    run()
except Exception as exc:
    print(f"[SW Water Ambiguity Probe] ERROR: {type(exc).__name__}: {exc}")
    raise
