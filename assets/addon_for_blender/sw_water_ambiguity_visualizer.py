"""SphereWorld Water - radial ambiguity visualizer

Run in Blender with the SphereWorld scene open. If the Text datablocks from
sw_water_ambiguity_probe.py are present, they are reused. If they are missing,
the script performs the same radial probe automatically and stores its result.

Creates a dedicated collection hierarchy:
  SW Water Ambiguity Visualizer
    01 - Cluster ...
      SW_WA_01_Markers
      SW_WA_01_Radial_Gaps
    ...

The first VISIBLE_CLUSTER_COUNT clusters are shown by default. Remaining
cluster collections are created hidden and can be enabled in the Outliner.
Each cluster gets its own collection, so visibility can be controlled
independently.

All coordinates are interpreted in SphereWorld root-local space. Generated
objects are parented to the SphereWorld root. The source planet mesh, source
CSV, and probe report are not modified.
"""

import bpy
import csv
import io
import math
from collections import Counter
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree

ROOT_FLAG = "swp_is_world_root"
REPORT_NAME = "SW_Water_Ambiguity_Report"
CSV_NAME = "SW_Water_Ambiguity_Rays"
OUTPUT_COLLECTION = "SW Water Ambiguity Visualizer"
OUTPUT_REPORT = "SW_Water_Ambiguity_Visual_Report"

# Show the largest clusters initially. All clusters are still generated and
# can be enabled independently in the Outliner.
VISIBLE_CLUSTER_COUNT = 5

# Marker and line sizes are proportional to the planet's evaluated radius.
MARKER_RADIUS_FACTOR = 0.0030
RAY_RADIUS_FACTOR = 0.00035

# A normal whose dot(direction) is >= this value is classified as outward;
# <= -this value as inward. This is diagnostic only, not a floor/ceiling label.
NORMAL_DOT_THRESHOLD = 0.5

# Used only when the previous probe's Text datablocks are absent.
PROBE_SAMPLE_COUNT = 32768
PROBE_MAX_INTERSECTIONS_PER_RAY = 12
PROBE_ROOT_FLAG = "swp_is_world_root"
PROBE_SURFACE_NAME_KEY = "swp_surface_mesh_name"
PROBE_ROLE_KEY = "swp_geometry_role"

OCTAHEDRON_VERTS = [
    (1.0, 0.0, 0.0),
    (-1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
    (0.0, -1.0, 0.0),
    (0.0, 0.0, 1.0),
    (0.0, 0.0, -1.0),
]
OCTAHEDRON_FACES = [
    (4, 0, 2), (4, 2, 1), (4, 1, 3), (4, 3, 0),
    (5, 2, 0), (5, 1, 2), (5, 3, 1), (5, 0, 3),
]


def find_root(context):
    active = context.view_layer.objects.active
    current = active
    while current is not None:
        if bool(current.get(ROOT_FLAG, False)):
            return current
        current = current.parent

    roots = [obj for obj in context.scene.objects if bool(obj.get(ROOT_FLAG, False))]
    if len(roots) == 1:
        return roots[0]

    selected = [obj for obj in context.selected_objects if bool(obj.get(ROOT_FLAG, False))]
    if len(selected) == 1:
        return selected[0]

    raise RuntimeError("Could not identify SphereWorld root. Select the root or planet mesh.")


def get_or_create_text(name, content):
    block = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    block.clear()
    block.write(content)
    return block


def find_planet(root):
    name = str(root.get(PROBE_SURFACE_NAME_KEY, ""))
    obj = bpy.data.objects.get(name) if name else None
    if obj is not None and obj.type == 'MESH':
        return obj
    stack = list(root.children)
    while stack:
        obj = stack.pop()
        if obj.type == 'MESH' and obj.get(PROBE_ROLE_KEY) == 'planet_surface':
            return obj
        stack.extend(obj.children)
    raise RuntimeError("Primary planet surface mesh not found under SphereWorld root.")


def probe_directions(count):
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(count):
        y = 1.0 - 2.0 * ((i + 0.5) / count)
        radial = math.sqrt(max(0.0, 1.0 - y * y))
        angle = golden * i
        yield Vector((math.cos(angle) * radial, y, math.sin(angle) * radial))


def probe_percentile(values, p):
    if not values:
        return float("nan")
    ordered = sorted(values)
    position = (len(ordered) - 1) * p
    lo = int(math.floor(position))
    hi = int(math.ceil(position))
    if lo == hi:
        return ordered[lo]
    return ordered[lo] * (hi - position) + ordered[hi] * (position - lo)


def run_probe_and_store(root):
    """Rebuild the diagnostic source data when its Text datablocks are absent."""
    planet = find_planet(root)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = planet.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh(preserve_all_data_layers=False, depsgraph=depsgraph)
    if mesh is None or not mesh.vertices or not mesh.polygons:
        raise RuntimeError("Evaluated planet mesh is empty; radial probe cannot run.")

    try:
        to_root = root.matrix_world.inverted_safe() @ evaluated.matrix_world
        vertices = [to_root @ vertex.co for vertex in mesh.vertices]
        faces = [list(poly.vertices) for poly in mesh.polygons if len(poly.vertices) >= 3]
        bvh = BVHTree.FromPolygons(vertices, faces, all_triangles=False, epsilon=0.0)
        if bvh is None:
            raise RuntimeError("Could not build BVH from the evaluated planet mesh.")

        max_radius = max(vertex.length for vertex in vertices)
        bounds = (
            max(vertex.x for vertex in vertices) - min(vertex.x for vertex in vertices),
            max(vertex.y for vertex in vertices) - min(vertex.y for vertex in vertices),
            max(vertex.z for vertex in vertices) - min(vertex.z for vertex in vertices),
        )
        ray_limit = max(math.sqrt(sum(value * value for value in bounds)) * 2.5,
                        max_radius * 2.5, 1.0)
        epsilon = max(max_radius * 1.0e-7, 1.0e-5)

        records = []
        histogram = {}
        all_gaps = []
        for sample_index, direction in enumerate(probe_directions(PROBE_SAMPLE_COUNT)):
            origin = Vector((0.0, 0.0, 0.0))
            travelled = 0.0
            hits = []
            for _ in range(PROBE_MAX_INTERSECTIONS_PER_RAY):
                location, normal, face_index, distance = bvh.ray_cast(origin, direction, ray_limit)
                if location is None:
                    break
                absolute_radius = travelled + float(distance)
                if absolute_radius > epsilon:
                    hits.append((absolute_radius, location.copy(), normal.copy(), int(face_index)))
                advance = float(distance) + epsilon * 10.0
                origin += direction * advance
                travelled += advance
                if travelled >= ray_limit:
                    break

            histogram[len(hits)] = histogram.get(len(hits), 0) + 1
            if len(hits) >= 2:
                radii = [hit[0] for hit in hits]
                gaps = [radii[index + 1] - radii[index] for index in range(len(radii) - 1)]
                dots = [direction.dot(hit[2].normalized()) for hit in hits]
                all_gaps.extend(gaps)
                records.append({"index": sample_index, "direction": direction.copy(),
                                "hits": hits, "gaps": gaps, "normal_dots": dots})

        angular_limit = min(0.03, 1.8 * math.sqrt(4.0 * math.pi / PROBE_SAMPLE_COUNT))
        parent = list(range(len(records)))

        def find(index):
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        cos_limit = math.cos(angular_limit)
        for i in range(len(records)):
            direction = records[i]["direction"]
            for j in range(i + 1, len(records)):
                if direction.dot(records[j]["direction"]) >= cos_limit:
                    a, b = find(i), find(j)
                    if a != b:
                        parent[b] = a

        groups = {}
        for index, record in enumerate(records):
            groups.setdefault(find(index), []).append(record)
        clusters = sorted(groups.values(), key=len, reverse=True)

        lines = ["SPHEREWORLD WATER - RADIAL AMBIGUITY LOCATOR", "=" * 58,
                 f"World root: {root.name}", f"Planet mesh: {planet.name}",
                 f"Samples: {PROBE_SAMPLE_COUNT}", f"Evaluated vertices: {len(vertices)}",
                 f"Evaluated polygons: {len(faces)}",
                 f"Hit histogram: {dict(sorted(histogram.items()))}",
                 f"Ambiguous directions (2+ hits): {len(records)} ({len(records) / PROBE_SAMPLE_COUNT * 100:.3f}%)",
                 f"Angular clustering threshold: {math.degrees(angular_limit):.4f} degrees",
                 f"Ambiguous-direction clusters: {len(clusters)}", "",
                 "CLUSTERS (root-local direction; not a world-space location)"]
        for cluster_index, group in enumerate(clusters[:40], 1):
            average = Vector((0.0, 0.0, 0.0))
            for record in group:
                average += record["direction"]
            average.normalize()
            hit_counts = {}
            for record in group:
                count = len(record["hits"])
                hit_counts[count] = hit_counts.get(count, 0) + 1
            gaps = [gap for record in group for gap in record["gaps"]]
            lines.append(
                f"{cluster_index:02d}. rays={len(group):4d} | hits={dict(sorted(hit_counts.items()))} | "
                f"dir=({average.x:+.5f}, {average.y:+.5f}, {average.z:+.5f}) | "
                f"radial_gap_min/med/max={min(gaps):.3f}/{probe_percentile(gaps, .5):.3f}/{max(gaps):.3f}"
            )
        if len(clusters) > 40:
            lines.append(f"... {len(clusters) - 40} smaller clusters omitted from summary; all rays are in CSV.")
        lines += ["", "INTERPRETATION",
                  "- A cluster marks a localized angular region with multiple surface crossings.",
                  "- A radial gap is the distance between consecutive crossings on one ray.",
                  "- Normal dot direction near +1/-1 helps identify outward/inward-facing crossings, but is not a semantic floor/ceiling label.",
                  "- Cluster boundaries depend on sampling density; this is a locator, not a final topology classifier.",
                  "- No scene objects or mesh data were modified."]
        report = "\n".join(lines)

        csv_lines = ["sample_index,dir_x,dir_y,dir_z,hit_index,radius,point_x,point_y,point_z,normal_x,normal_y,normal_z,normal_dot,face_index"]
        for record in records:
            direction = record["direction"]
            for hit_index, (radius, point, normal, face_index) in enumerate(record["hits"]):
                normal_dot = record["normal_dots"][hit_index]
                csv_lines.append(
                    f"{record['index']},{direction.x:.7f},{direction.y:.7f},{direction.z:.7f},{hit_index + 1},{radius:.6f},"
                    f"{point.x:.6f},{point.y:.6f},{point.z:.6f},"
                    f"{normal.x:.6f},{normal.y:.6f},{normal.z:.6f},{normal_dot:.6f},{face_index}"
                )
        csv_data = "\n".join(csv_lines)
        get_or_create_text(REPORT_NAME, report)
        get_or_create_text(CSV_NAME, csv_data)
        print(f"[SW Water Ambiguity Visualizer] Previous probe data missing; regenerated it from '{planet.name}'.")
        print(f"[SW Water Ambiguity Visualizer] Probe: {len(records)} ambiguous directions, {len(clusters)} clusters.")
        return report, csv_data
    finally:
        evaluated.to_mesh_clear()


def source_text_data(root):
    report_block = bpy.data.texts.get(REPORT_NAME)
    csv_block = bpy.data.texts.get(CSV_NAME)
    if report_block is not None and csv_block is not None:
        report_text = report_block.as_string()
        csv_text = csv_block.as_string()
        if report_text.strip() and csv_text.strip():
            try:
                load_rays(csv_text)
                return report_text, csv_text
            except Exception as exc:
                print(f"[SW Water Ambiguity Visualizer] Existing probe data is unusable ({exc}); rebuilding it.")

    return run_probe_and_store(root)


def parse_report_sample_count(report_text):
    for line in report_text.splitlines():
        if line.strip().startswith("Samples:"):
            try:
                return int(line.split(":", 1)[1].strip())
            except ValueError:
                break
    return 32768


def load_rays(csv_text):
    reader = csv.DictReader(io.StringIO(csv_text))
    required = {
        "sample_index", "dir_x", "dir_y", "dir_z", "hit_index", "radius",
        "point_x", "point_y", "point_z", "normal_x", "normal_y", "normal_z",
        "normal_dot", "face_index",
    }
    fields = set(reader.fieldnames or [])
    missing = required - fields
    if missing:
        raise RuntimeError("Ambiguity CSV has unexpected format; missing columns: " + ", ".join(sorted(missing)))

    rays_by_index = {}
    for row in reader:
        sample_index = int(row["sample_index"])
        direction = Vector((float(row["dir_x"]), float(row["dir_y"]), float(row["dir_z"])))
        if direction.length_squared == 0.0:
            continue
        direction.normalize()
        ray = rays_by_index.get(sample_index)
        if ray is None:
            ray = {"sample_index": sample_index, "direction": direction, "hits": []}
            rays_by_index[sample_index] = ray
        hit = {
            "hit_index": int(row["hit_index"]),
            "radius": float(row["radius"]),
            "point": Vector((float(row["point_x"]), float(row["point_y"]), float(row["point_z"]))),
            "normal": Vector((float(row["normal_x"]), float(row["normal_y"]), float(row["normal_z"]))),
            "normal_dot": float(row["normal_dot"]),
            "face_index": int(row["face_index"]),
        }
        ray["hits"].append(hit)

    rays = list(rays_by_index.values())
    rays.sort(key=lambda item: item["sample_index"])
    for ray in rays:
        ray["hits"].sort(key=lambda item: item["hit_index"])
        if len(ray["hits"]) < 2:
            raise RuntimeError(f"Sample {ray['sample_index']} has fewer than two intersections in the ambiguity CSV.")
    if not rays:
        raise RuntimeError("Ambiguity CSV contains no ray records.")
    return rays


def cluster_rays(rays, angular_limit):
    """Reproduce the probe's pairwise angular union-find clustering."""
    parent = list(range(len(rays)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(a, b):
        ra = find(a)
        rb = find(b)
        if ra != rb:
            parent[rb] = ra

    cos_limit = math.cos(angular_limit)
    for i in range(len(rays)):
        direction = rays[i]["direction"]
        for j in range(i + 1, len(rays)):
            if direction.dot(rays[j]["direction"]) >= cos_limit:
                union(i, j)

    groups = {}
    for index, ray in enumerate(rays):
        groups.setdefault(find(index), []).append(ray)
    return sorted(groups.values(), key=len, reverse=True)


def percentile(values, p):
    if not values:
        return float("nan")
    ordered = sorted(values)
    position = (len(ordered) - 1) * p
    lo = int(math.floor(position))
    hi = int(math.ceil(position))
    if lo == hi:
        return ordered[lo]
    return ordered[lo] * (hi - position) + ordered[hi] * (position - lo)


def cluster_color(index):
    # Golden-ratio hue progression provides distinct, repeatable colors.
    hue = (0.075 + (index - 1) * 0.618033988749895) % 1.0
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(hue, 0.78, 1.0)
    return (r, g, b, 1.0)


def get_material(index):
    name = f"SW_WA_Cluster_{index:02d}"
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    color = cluster_color(index)
    material.diffuse_color = color
    material.use_nodes = True
    if material.node_tree:
        principled = next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
        if principled is not None:
            principled.inputs["Base Color"].default_value = color
            principled.inputs["Roughness"].default_value = 0.55
    return material


def make_parented_object(name, data, collection, root, display_color=None):
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    obj.parent = root
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.location = (0.0, 0.0, 0.0)
    obj.rotation_euler = (0.0, 0.0, 0.0)
    obj.scale = (1.0, 1.0, 1.0)
    if display_color is not None:
        obj.color = display_color
    return obj


def remove_collection_tree(collection):
    # Remove generated objects and nested cluster collections explicitly so a
    # second run does not leave orphaned objects or datablocks behind.
    for child in list(collection.children):
        remove_collection_tree(child)
    for obj in list(collection.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.collections.remove(collection, do_unlink=True)


def remove_previous_output(scene):
    collection = bpy.data.collections.get(OUTPUT_COLLECTION)
    if collection is not None:
        remove_collection_tree(collection)

    # The visualizer owns only datablocks with its prefix. Remove unused data.
    for mesh in list(bpy.data.meshes):
        if mesh.name.startswith("SW_WA_") and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for curve in list(bpy.data.curves):
        if curve.name.startswith("SW_WA_") and curve.users == 0:
            bpy.data.curves.remove(curve)
    for material in list(bpy.data.materials):
        if material.name.startswith("SW_WA_Cluster_") and material.users == 0:
            bpy.data.materials.remove(material)


def build_marker_mesh(name, hits, marker_radius, material):
    vertices = []
    faces = []
    for hit in hits:
        center = hit["point"]
        base = len(vertices)
        for axis in OCTAHEDRON_VERTS:
            vertices.append(tuple(center + Vector(axis) * marker_radius))
        for face in OCTAHEDRON_FACES:
            faces.append(tuple(base + index for index in face))

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    mesh.update()
    return mesh


def build_gap_curve(name, rays, bevel_radius, material):
    curve = bpy.data.curves.new(name, type="CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = bevel_radius
    curve.bevel_resolution = 1
    curve.resolution_u = 1
    curve.fill_mode = "FULL"

    for ray in rays:
        hits = ray["hits"]
        for index in range(len(hits) - 1):
            spline = curve.splines.new("POLY")
            spline.points.add(1)
            a = hits[index]["point"]
            b = hits[index + 1]["point"]
            spline.points[0].co = (a.x, a.y, a.z, 1.0)
            spline.points[1].co = (b.x, b.y, b.z, 1.0)

    curve.materials.append(material)
    return curve


def analyze_cluster(rays):
    hit_histogram = Counter(len(ray["hits"]) for ray in rays)
    gaps = []
    normal_dots = []
    outward = inward = oblique = 0
    all_hits = []

    for ray in rays:
        hits = ray["hits"]
        all_hits.extend(hits)
        for index in range(len(hits) - 1):
            gaps.append(hits[index + 1]["radius"] - hits[index]["radius"])
        for hit in hits:
            value = hit["normal_dot"]
            normal_dots.append(value)
            if value >= NORMAL_DOT_THRESHOLD:
                outward += 1
            elif value <= -NORMAL_DOT_THRESHOLD:
                inward += 1
            else:
                oblique += 1

    return {
        "hit_histogram": hit_histogram,
        "gaps": gaps,
        "normal_dots": normal_dots,
        "outward": outward,
        "inward": inward,
        "oblique": oblique,
        "hits": all_hits,
    }


def build_visualizer(root, clusters):
    scene = bpy.context.scene
    output = bpy.data.collections.new(OUTPUT_COLLECTION)
    scene.collection.children.link(output)

    root_local_points = [hit["point"] for cluster in clusters for ray in cluster for hit in ray["hits"]]
    max_radius = max((point.length for point in root_local_points), default=1000.0)
    marker_radius = max(max_radius * MARKER_RADIUS_FACTOR, 0.1)
    ray_radius = max(max_radius * RAY_RADIUS_FACTOR, 0.02)

    report_lines = [
        "SPHEREWORLD WATER - AMBIGUITY VISUALIZER",
        "=" * 58,
        f"World root: {root.name}",
        f"Clusters reconstructed from CSV: {len(clusters)}",
        f"Root-local maximum hit radius: {max_radius:.3f}",
        f"Marker radius: {marker_radius:.3f}",
        f"Radial-gap line radius: {ray_radius:.3f}",
        f"Visible by default: largest {min(VISIBLE_CLUSTER_COUNT, len(clusters))} clusters",
        f"Normal classification threshold: +/-{NORMAL_DOT_THRESHOLD:.2f}",
        "",
        "CLUSTER STATISTICS",
    ]

    for cluster_index, rays in enumerate(clusters, 1):
        stats = analyze_cluster(rays)
        material = get_material(cluster_index)
        color = cluster_color(cluster_index)
        subcollection = bpy.data.collections.new(
            f"{cluster_index:02d} - {len(rays)} rays"
        )
        output.children.link(subcollection)
        if cluster_index > VISIBLE_CLUSTER_COUNT:
            subcollection.hide_viewport = True
            subcollection.hide_render = True

        marker_name = f"SW_WA_{cluster_index:02d}_Markers"
        marker_mesh = build_marker_mesh(marker_name, stats["hits"], marker_radius, material)
        make_parented_object(marker_name, marker_mesh, subcollection, root, color)

        ray_name = f"SW_WA_{cluster_index:02d}_Radial_Gaps"
        ray_curve = build_gap_curve(ray_name, rays, ray_radius, material)
        make_parented_object(ray_name, ray_curve, subcollection, root, color)

        gaps = stats["gaps"]
        dots = stats["normal_dots"]
        histogram_text = ", ".join(f"{key} hits: {value} rays" for key, value in sorted(stats["hit_histogram"].items()))
        gap_text = (
            f"{min(gaps):.3f}/{percentile(gaps, 0.5):.3f}/{max(gaps):.3f}"
            if gaps else "n/a"
        )
        normal_text = (
            f"{min(dots):+.3f}/{percentile(dots, 0.5):+.3f}/{max(dots):+.3f}"
            if dots else "n/a"
        )
        report_lines.append(
            f"{cluster_index:02d}. rays={len(rays)} | {histogram_text} | "
            f"radial_gap_min/med/max={gap_text} | "
            f"normal_dot_min/med/max={normal_text} | "
            f"normal_classes outward/inward/oblique="
            f"{stats['outward']}/{stats['inward']}/{stats['oblique']}"
        )

    report_lines += [
        "",
        "HOW TO READ THIS VIEW",
        "- Small colored markers are every recorded surface intersection.",
        "- Colored tube segments connect consecutive intersections on each radial ray.",
        "- Each cluster is an independent child collection and can be hidden/shown in the Outliner.",
        "- Only the largest clusters are visible initially; smaller clusters are created hidden.",
        "- Coordinates are root-local and generated objects follow the SphereWorld root transform.",
        "- Normal classes are based only on dot(normal, radial_direction); they are not semantic floor/ceiling labels.",
        "- Source planet mesh and source probe Text datablocks are not modified.",
    ]

    report_text = "\n".join(report_lines)
    get_or_create_text(OUTPUT_REPORT, report_text)
    return output, report_text


def run():
    context = bpy.context
    root = find_root(context)
    report_text, csv_text = source_text_data(root)
    sample_count = parse_report_sample_count(report_text)
    rays = load_rays(csv_text)

    # Use the exact same formula as the probe. Do not parse the rounded degree
    # value printed in the report: rounding could alter a boundary pair.
    angular_limit = min(0.03, 1.8 * math.sqrt(4.0 * math.pi / max(sample_count, 1)))

    clusters = cluster_rays(rays, angular_limit)
    remove_previous_output(context.scene)
    output, visual_report = build_visualizer(root, clusters)

    print("\n" + visual_report + "\n")
    print(f"[SW Water Ambiguity Visualizer] Created collection: '{output.name}'")
    print(f"[SW Water Ambiguity Visualizer] Rays: {len(rays)} | Clusters: {len(clusters)}")
    print("[SW Water Ambiguity Visualizer] Source planet and probe data were not modified.")
    return output


try:
    run()
except Exception as exc:
    print(f"[SW Water Ambiguity Visualizer] ERROR: {type(exc).__name__}: {exc}")
    raise
