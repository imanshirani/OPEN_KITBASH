"""Cut a projected outline into a surface and join a patch along a shared border."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import dist, sqrt


@dataclass(frozen=True)
class Corner:
    key: tuple
    point: tuple
    maps: dict


@dataclass(frozen=True)
class Face:
    corners: tuple
    material: int
    smoothing: int
    source: bool = False


@dataclass(frozen=True)
class SelectedCut:
    faces: list
    perimeters: list
    connector: list
    lift: float | None = None
    normals_corrected: int = 0


def edges(items):
    return zip(items, (*items[1:], items[0]))


def cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def area(points):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in edges(points)) / 2


def interpolate(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def mix(a, b, t, epsilon):
    point = interpolate(a.point, b.point, t)
    if dist(point, a.point) <= epsilon:
        return a
    if dist(point, b.point) <= epsilon:
        return b
    maps = {
        channel: (None, interpolate(a.maps[channel][1], b.maps[channel][1], t))
        for channel in a.maps.keys() & b.maps.keys()
    }
    key = ("cut", *(round(c / epsilon) for c in point))
    return Corner(key, point, maps)


def line_parameter(a, b, point, epsilon, planar=False):
    if planar:
        a, b, point = a[:2], b[:2], point[:2]
    delta = tuple(y - x for x, y in zip(a, b))
    squared_length = sum(value * value for value in delta)
    if squared_length <= epsilon ** 2:
        return None
    t = sum((p - x) * d for p, x, d in zip(point, a, delta)) / squared_length
    factor = epsilon / squared_length ** 0.5
    if -factor <= t <= 1 + factor and dist(interpolate(a, b, t), point) <= epsilon:
        return t
    return None


def triangulate(points, epsilon, *, bridged=False):
    """Ear clipping in projected space, preserving input vertex indices."""
    remaining = list(range(len(points)))
    if area(points) < 0:
        remaining.reverse()
    triangles = []
    while len(remaining) > 3:
        for i, middle in enumerate(remaining):
            previous, following = remaining[i - 1], remaining[(i + 1) % len(remaining)]
            ids = (previous, middle, following)
            a, b, c = (points[j] for j in ids)
            if cross(a, b, c) <= epsilon ** 2:
                continue
            if any(min(cross(a, b, points[j]), cross(b, c, points[j]), cross(c, a, points[j]))
                   > -epsilon ** 2 for j in remaining
                   if j not in ids and (not bridged or points[j] not in (a, b, c))):
                continue
            triangles.append(ids)
            del remaining[i]
            break
        else:
            raise ValueError("The cut outline or a target face has invalid projected topology.")
    if len(remaining) == 3 and area([points[i] for i in remaining]) > epsilon ** 2:
        triangles.append(tuple(remaining))
    if not triangles:
        raise ValueError("The projected geometry has no usable area.")
    return triangles


def clean(corners, epsilon):
    cleaned = []
    for corner in corners:
        if not cleaned or dist(cleaned[-1].point, corner.point) > epsilon:
            cleaned.append(corner)
    if len(cleaned) > 1 and dist(cleaned[0].point, cleaned[-1].point) <= epsilon:
        cleaned.pop()
    if len(cleaned) < 3 or abs(area([corner.point for corner in cleaned])) <= epsilon ** 2:
        return ()
    return tuple(cleaned)


def split(polygon, a, b, epsilon):
    inside, outside = [], []
    threshold = dist(a[:2], b[:2]) * epsilon
    values = [cross(a, b, corner.point) for corner in polygon]
    values = [0 if abs(value) <= threshold else value for value in values]
    for (start, end), (before, after) in zip(edges(polygon), edges(values)):
        if before >= 0:
            inside.append(start)
        if before <= 0:
            outside.append(start)
        if before * after < 0:
            corner = mix(start, end, before / (before - after), epsilon)
            inside.append(corner)
            outside.append(corner)
    return clean(inside, epsilon), clean(outside, epsilon)


def subtract_convex(polygon, cutter, epsilon):
    remaining, fragments = polygon, []
    for a, b in edges(cutter):
        remaining, outside = split(remaining, a, b, epsilon)
        if not remaining:
            return (polygon,), 0
        if outside:
            fragments.append(outside)
    return tuple(fragments), abs(area([corner.point for corner in remaining]))


def _components(faces):
    linked = defaultdict(list)
    for index, face in enumerate(faces):
        for a, b in edges(face.corners):
            linked[frozenset((a.key, b.key))].append(index)
    neighbors = defaultdict(set)
    for indexes in linked.values():
        for index in indexes:
            neighbors[index].update(indexes)
    remaining = set(range(len(faces)))
    while remaining:
        group = [remaining.pop()]
        for current in group:
            additions = neighbors[current] & remaining
            remaining.difference_update(additions)
            group.extend(sorted(additions))
        yield [faces[index] for index in sorted(group)]


def _border_loops(faces):
    occurrences = defaultdict(list)
    for face in faces:
        for a, b in edges(face.corners):
            occurrences[frozenset((a.key, b.key))].append((a, b))
    if any(len(pair) > 2 for pair in occurrences.values()):
        raise ValueError("The asset has non-manifold edges. Repair its mesh before cutting.")
    border = [pair[0] for pair in occurrences.values() if len(pair) == 1]
    outgoing = {a.key: (a, b.key) for a, b in border}
    if len(outgoing) != len(border) or outgoing.keys() != {b.key for _, b in border}:
        raise ValueError("The asset has a branched or inconsistently wound boundary.")
    loops = []
    while outgoing:
        start = next(iter(outgoing))
        cursor = start
        loop = []
        while cursor in outgoing:
            corner, cursor = outgoing.pop(cursor)
            loop.append(corner)
        if cursor != start or len(loop) < 3:
            raise ValueError("The asset has a boundary that does not close.")
        loops.append(tuple(loop))
    return loops


def _point_inside(point, outline):
    x, y = point[:2]
    odd = False
    for a, b in edges(outline):
        if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            odd = not odd
    return odd


def _segments_intersect(a, b, c, d, epsilon):
    if any(line_parameter(x, y, p, epsilon, planar=True) is not None
           for x, y, p in ((a, b, c), (a, b, d), (c, d, a), (c, d, b))):
        return True
    return cross(a, b, c) * cross(a, b, d) < 0 and cross(c, d, a) * cross(c, d, b) < 0


def _bridge_multiple_borders(outer, borders, material, epsilon):
    """Fill a selected region with several mounting holes without splitting its perimeter."""
    outer_points = [corner.point for corner in outer]
    holes = [[corner.point for corner in border] for border in borders]
    boundaries = list(edges(outer))
    for border in borders:
        if any(_segments_intersect(a.point, b.point, c.point, d.point, epsilon)
               for a, b in edges(border) for c, d in boundaries):
            raise ValueError("The mounting borders cross each other or the selected perimeter.")
        boundaries.extend(edges(border))
    if any(_point_inside(hole[0], other) for i, hole in enumerate(holes)
           for j, other in enumerate(holes) if i != j):
        raise ValueError("Overlapping mounting borders cannot share the selected region.")

    polygon = outer
    for hole in sorted(borders, key=lambda loop: max(c.point[0] for c in loop), reverse=True):
        hole = tuple(reversed(hole))
        pairs = sorted(((i, j) for i in range(len(polygon)) for j in range(len(hole))),
                       key=lambda pair: dist(polygon[pair[0]].point[:2], hole[pair[1]].point[:2]))
        for i, j in pairs:
            a, b = polygon[i], hole[j]
            midpoint = interpolate(a.point, b.point, 0.5)
            if not _point_inside(midpoint, outer_points) or any(_point_inside(midpoint, points) for points in holes):
                continue
            if any(_segments_intersect(a.point, b.point, c.point, d.point, epsilon)
                   for c, d in boundaries if a.key not in (c.key, d.key) and b.key not in (c.key, d.key)):
                continue
            polygon = polygon[:i + 1] + hole[j:] + hole[:j + 1] + polygon[i:]
            boundaries.append((a, b))
            break
        else:
            raise ValueError("The mounting borders could not be connected inside the selected region.")

    points = [corner.point for corner in polygon]
    triangles = triangulate(points, epsilon, bridged=True)
    connector = [Face(tuple(polygon[i] for i in triangle), material, 0) for triangle in triangles]
    filled = sum(area([corner.point for corner in face.corners]) for face in connector)
    expected = area(outer_points) - sum(area(hole) for hole in holes)
    if abs(filled - expected) > max(epsilon ** 2, abs(expected) * 1e-6):
        raise ValueError("The selected region could not be filled around the mounting borders.")
    winding = Counter((a.key, b.key) for face in connector for a, b in edges(face.corners))
    border_edges = {(a.key, b.key) for a, b in edges(outer)}
    border_edges.update((b.key, a.key) for hole in borders for a, b in edges(hole))
    if any(winding[edge] != 1 for edge in border_edges) or any(
        count != 1 or winding[b, a] != int((a, b) not in border_edges)
        for (a, b), count in winding.items()
    ):
        raise ValueError("The connector could not weld every edge in the selected region.")
    return connector


def _bridge_face_cost(corners, epsilon):
    points = [corner.point for corner in corners]
    lengths = [dist(a, b) for a, b in edges(points)]
    if min(lengths) <= epsilon:
        return None
    turns = [cross(points[i - 1], point, points[(i + 1) % len(points)])
             for i, point in enumerate(points)]
    if min(turns) <= epsilon ** 2:
        return None
    # Prefer square angles and short diagonals. This also penalizes
    # successions of long, narrow triangles that converge on one corner.
    corner_quality = min(turn / (lengths[i - 1] * lengths[i]) for i, turn in enumerate(turns))
    compactness = sum(length * length for length in lengths) / (len(points) * area(points))
    return sqrt(compactness) + 0.35 / corner_quality + (1.5 if len(points) == 3 else 0)


def _bridge_borders(outer, inner, material, epsilon):
    """Connect the rings with quads where possible and retain both boundaries."""
    start, end = min(
        ((i, j) for i in range(len(outer)) for j in range(len(inner))),
        key=lambda pair: dist(outer[pair[0]].point[:2], inner[pair[1]].point[:2]),
    )
    outer = outer[start:] + outer[:start + 1]
    inner = inner[end:] + inner[:end + 1]
    finish = len(outer) - 1, len(inner) - 1
    cost = {(0, 0): 0.0}
    previous = {}
    for i, outside in enumerate(outer):
        for j, inside in enumerate(inner):
            if (i, j) not in cost:
                continue
            steps = []
            if i < finish[0]:
                steps.append(((i + 1, j), (outside, outer[i + 1], inside)))
            if j < finish[1]:
                steps.append(((i, j + 1), (outside, inner[j + 1], inside)))
            if i < finish[0] and j < finish[1]:
                steps.append(((i + 1, j + 1), (outside, outer[i + 1], inner[j + 1], inside)))
            for state, corners in steps:
                score = _bridge_face_cost(corners, epsilon)
                if score is None:
                    continue
                next_cost = cost[i, j] + score
                if next_cost < cost.get(state, float("inf")):
                    cost[state] = next_cost
                    previous[state] = ((i, j), Face(corners, material, 0))
    if finish not in previous:
        raise ValueError("The selected perimeter and mounting border could not be joined without folding. Adjust the polygon selection.")
    faces = []
    current = finish
    while current != (0, 0):
        current, face = previous[current]
        faces.append(face)
    return faces[::-1]


def _bridge_transition(outer, inner, material, epsilon):
    """Keep a quad band along the host grid when the insert ring is much denser."""
    if len(outer) < 8 or len(inner) * 2 < len(outer) * 3:
        return _bridge_borders(outer, inner, material, epsilon)
    outside = [corner.point for corner in outer]
    inside = [corner.point for corner in inner]
    boundaries = tuple(edges(outside)) + tuple(edges(inside))
    center = next((point for point in (
        tuple(sum(p[axis] for p in inside) / len(inside) for axis in (0, 1)),
        (0.0, 0.0),
    ) if all(cross(a, b, point) > epsilon ** 2 for a, b in boundaries)), None)
    if center is None:
        return _bridge_borders(outer, inner, material, epsilon)

    middle = []
    for corner in outer:
        point = corner.point
        for a, b in edges(inner):
            side_a, side_b = cross(center, point, a.point), cross(center, point, b.point)
            if side_a <= 0 < side_b:
                hit = mix(a, b, side_a / (side_a - side_b), epsilon)
                direction = sum((point[i] - center[i]) * (hit.point[i] - center[i]) for i in (0, 1))
                if direction > 0:
                    middle.append(replace(mix(corner, hit, 0.6, epsilon), key=("transition", corner.key)))
                    break
        else:
            return _bridge_borders(outer, inner, material, epsilon)

    band = [Face((a, b, d, c), material, 0)
            for (a, b), (c, d) in zip(edges(outer), edges(middle))]
    if all(_bridge_face_cost(face.corners, epsilon) is not None for face in band):
        try:
            return band + _bridge_borders(tuple(middle), inner, material, epsilon)
        except ValueError:
            # A concave section can make the intermediate loop invalid.
            pass
    return _bridge_borders(outer, inner, material, epsilon)


def _distance_to_edge(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_squared = dx * dx + dy * dy
    if not length_squared:
        return dist(point[:2], a[:2])
    t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length_squared
    t = min(1.0, max(0.0, t))
    return dist(point[:2], (a[0] + t * dx, a[1] + t * dy))


def _overhang_connector(host, outer, inner, material, epsilon):
    """Build a neck inside the selection and a flange underneath the wider insert."""
    outside = [corner.point for corner in outer]
    mounting = [corner.point for corner in inner]
    mount_triangles = triangulate(mounting, epsilon)
    outer_triangles = triangulate(outside, epsilon)
    candidates = [(0.0, 0.0)]
    for points, triangles in ((outside, outer_triangles), (mounting, mount_triangles)):
        candidates.extend(tuple(sum(points[index][axis] for index in triangle) / 3 for axis in (0, 1))
                          for triangle in triangles)
    boundaries = tuple(edges(outside)) + tuple(edges(mounting))
    centers = (
        (min(_distance_to_edge(point, a, b) for a, b in boundaries), point)
        for point in candidates if _point_inside(point, outside)
        and all(cross(a, b, point) > epsilon ** 2 for a, b in edges(mounting))
    )
    clearance, center = max(centers, default=(0.0, (0.0, 0.0)))
    if clearance <= epsilon * 8:
        raise ValueError("The selected polygons and the insert's mounting border need an overlapping area.")

    bounds = tuple((min(p[i] for p in mounting + outside), max(p[i] for p in mounting + outside))
                   for i in (0, 1))
    nearby = [face for face in host
              if all(max(c.point[i] for c in face.corners) >= low and
                     min(c.point[i] for c in face.corners) <= high
                     for i, (low, high) in enumerate(bounds))]
    surface_top = max(corner.point[2] for face in nearby for corner in face.corners)
    mount_height = min(p[2] for p in mounting)
    gap = max(epsilon * 16, max(high - low for low, high in bounds) * 0.005)
    lift = max(0.0, surface_top + gap - mount_height)
    scale = clearance * 0.8 / max(dist(p[:2], center) for p in mounting)
    raised = tuple(replace(c, point=(c.point[0], c.point[1], c.point[2] + lift)) for c in inner)
    neck = tuple(
        replace(c, key=("connector", c.key),
                point=(center[0] + scale * (c.point[0] - center[0]),
                       center[1] + scale * (c.point[1] - center[1]), c.point[2]))
        for c in raised
    )
    # A thin flange joins the neck to the original circular rim at its full
    # diameter. The bevel down to the host stays inside the selected opening.
    flange = [Face((a, b, d, c), material, 0)
              for (a, b), (c, d) in zip(edges(neck), edges(raised))]
    return _bridge_transition(outer, neck, material, epsilon) + flange, lift


def join_selected(host, insert, indices):
    """Remove exactly the chosen host faces and bridge their perimeter to the insert."""
    selected = set(indices)
    if not selected or min(selected) < 0 or max(selected) >= len(host):
        raise ValueError("Select valid target polygons before previewing the cut.")
    coords = [corner.point for face in insert for corner in face.corners]
    if not coords:
        raise ValueError("The insert has no faces.")
    extent = max(max(p[i] for p in coords) - min(p[i] for p in coords) for i in (0, 1))
    epsilon = max(1e-6, extent * 2e-6)
    patches, details = _insert_patches(insert, epsilon)
    remaining = [face for index, face in enumerate(host) if index not in selected]
    result = list(remaining)
    seams = []
    connector = []
    lift = None
    matched = set()
    groups = list(_components([host[index] for index in sorted(selected)]))
    for group in groups:
        try:
            loops = _border_loops(group)
        except ValueError as exc:
            raise ValueError(f"The selected target polygons have an invalid boundary. {exc}") from exc
        if len(loops) != 1:
            raise ValueError("Each selected region needs one closed perimeter with no unselected polygons inside it.")
        outer, = loops
        points = [corner.point for corner in outer]
        if area(points) <= epsilon ** 2:
            raise ValueError("The selected polygons must face the insert at the picked surface point.")
        candidates = []
        for index, (faces, inner) in enumerate(patches):
            if index in matched:
                continue
            if all(_point_inside(corner.point, points) and all(
                line_parameter(a, b, corner.point, epsilon, planar=True) is None
                for a, b in edges(points)
            ) for corner in inner):
                candidates.append((index, faces, inner))
        if not candidates and len(groups) == len(patches) == 1:
            (patch,) = patches
            faces, inner = patch
            bridge, lift = _overhang_connector(host, outer, inner, group[0].material, epsilon)

            def raise_faces(items):
                return [replace(face, corners=tuple(
                    replace(c, point=(c.point[0], c.point[1], c.point[2] + lift)) for c in face.corners
                )) for face in items]

            faces, details = raise_faces(faces), raise_faces(details)
            matched_indices = (0,)
        elif not candidates:
            raise ValueError("The mounting borders do not fit inside the selected faces. Reposition or scale the insert, or extend the selection.")
        elif len(candidates) > 1:
            matched_indices = tuple(index for index, _, _ in candidates)
            faces = [face for _, patch_faces, _ in candidates for face in patch_faces]
            borders = [inner for _, _, inner in candidates]
            bridge = _bridge_multiple_borders(outer, borders, group[0].material, epsilon)
        else:
            index, faces, inner = candidates[0]
            matched_indices = (index,)
            bridge = _bridge_transition(outer, inner, group[0].material, epsilon)
        connector.extend(bridge)
        result.extend(bridge)
        result.extend(faces)
        seams.append(outer)
        matched.update(matched_indices)
    if len(matched) != len(patches):
        raise ValueError("Some mounting borders extend beyond the selected faces. Reposition or scale the insert, or extend the selection.")

    retained_edges = Counter((a.key, b.key) for face in remaining for a, b in edges(face.corners))
    added_edges = Counter((a.key, b.key) for face in result[len(remaining):] for a, b in edges(face.corners))
    for perimeter in seams:
        for a, b in edges(perimeter):
            count = retained_edges[b.key, a.key]
            if (count > 1 or retained_edges[a.key, b.key] or
                    added_edges[a.key, b.key] != 1 or added_edges[b.key, a.key]):
                raise ValueError("The selected perimeter has overlapping or inconsistently wound edges.")
    for _, inner in patches:
        for a, b in edges(inner):
            if added_edges[a.key, b.key] != 1 or added_edges[b.key, a.key] != 1:
                raise ValueError("The selected cut could not weld every edge of the insert's mounting border.")
    details = _orient_insert_details(details, epsilon)
    original_orders = {tuple(corner.key for corner in face.corners) for face in insert}
    corrected = sum(tuple(corner.key for corner in face.corners) not in original_orders
                    for face in (*result, *details) if face.source)
    return SelectedCut(result + details, seams, connector, lift, corrected)


def _orient_insert_details(faces, epsilon):
    """Correct inverted shells that do not meet the mounting seam."""
    result = []
    for component in _components(faces):
        border = _border_loops(component)
        if border:
            points = [corner.point for face in component for corner in face.corners]
            has_depth = max(p[2] for p in points) - min(p[2] for p in points) > epsilon
            projected = [area([corner.point for corner in face.corners]) for face in component]
            # An open detail can have intentional underside faces. Only reverse
            # it when every outward-facing projection has the same wrong sign.
            threshold = max(epsilon ** 2, abs(min(projected)) * 1e-4)
            inverted = has_depth and max(projected) <= threshold and min(projected) < -threshold
        else:
            origin = component[0].corners[0].point
            volume = 0.0
            for face in component:
                vertices = [tuple(x - y for x, y in zip(corner.point, origin)) for corner in face.corners]
                a = vertices[0]
                for b, c in zip(vertices[1:], vertices[2:]):
                    volume += (a[0] * (b[1] * c[2] - b[2] * c[1])
                               + a[1] * (b[2] * c[0] - b[0] * c[2])
                               + a[2] * (b[0] * c[1] - b[1] * c[0]))
            inverted = volume < -epsilon ** 3
        result.extend(
            replace(face, corners=tuple(reversed(face.corners))) if inverted else face for face in component
        )
    return result


def _insert_patches(faces, epsilon):
    components = list(_components(faces))
    candidates = []
    for index, component in enumerate(components):
        bottom = min(c.point[2] for face in component for c in face.corners)
        loops = _border_loops(component)
        working = component
        if not loops:
            uncapped = [face for face in component if any(c.point[2] > bottom + epsilon for c in face.corners)]
            if uncapped and len(uncapped) < len(component):
                working = uncapped
                loops = _border_loops(working)
        for loop in loops:
            points = [c.point for c in loop]
            footprint = area(points)
            if abs(footprint) <= epsilon ** 2 or max(point[2] for point in points) - bottom > epsilon * 8:
                continue
            candidates.append((abs(footprint), bottom, index, footprint, working, loop))

    if not candidates:
        raise ValueError("No flat mounting border matches this asset's outward axis. Check Edit Asset Details.")
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    largest = candidates[0][0]
    comparable = max(epsilon ** 2, largest * 1e-4)
    level = min(bottom for size, bottom, *_ in candidates if size >= largest - comparable)
    patches, regions = {}, []
    for _, bottom, index, footprint, working, loop in candidates:
        if index in patches or abs(bottom - level) > epsilon * 8:
            continue
        points = [c.point for c in loop]
        if any(all(_point_inside(point, outer) or any(
                line_parameter(a, b, point, epsilon, planar=True) is not None for a, b in edges(outer)
        ) for point in points) for outer in regions):
            continue
        if footprint < 0:
            working = [replace(face, corners=tuple(reversed(face.corners))) for face in working]
            loop = tuple(reversed(loop))
        patches[index] = (working, loop)
        regions.append(points)
    return patches.values(), [face for index, group in enumerate(components) if index not in patches for face in group]
def affected_faces(host, outline, epsilon):
    points = [corner.point for corner in outline]
    cutters = [points]
    if any(cross(points[i - 1], p, points[(i + 1) % len(points)]) < -epsilon ** 2
           for i, p in enumerate(points)):
        cutters = [tuple(points[j] for j in tri) for tri in triangulate(points, epsilon)]
    low = [min(p[i] for p in points) for i in range(2)]
    high = [max(p[i] for p in points) for i in range(2)]
    results, face_edges = {}, defaultdict(list)
    for index, face in enumerate(host):
        if face.source:
            continue
        projected = [corner.point for corner in face.corners]
        if area(projected) <= epsilon ** 2:
            continue
        if any(max(p[i] for p in projected) <= low[i] or min(p[i] for p in projected) >= high[i]
               for i in range(2)):
            continue

        fragments, removed = [], 0
        for triangle in triangulate(projected, epsilon):
            parts = (tuple(face.corners[j] for j in triangle),)
            for cutter in cutters:
                new_parts = []
                for part in parts:
                    outside, overlap = subtract_convex(part, cutter, epsilon)
                    new_parts.extend(outside)
                    removed += overlap
                parts = new_parts
            fragments.extend(parts)
        if removed > epsilon ** 2:
            results[index] = (fragments, removed)
            for a, b in edges(face.corners):
                face_edges[frozenset((a.key, b.key))].append(index)

    if not results:
        raise ValueError("The footprint does not intersect the target surface.")
    adjacency = defaultdict(set)
    for incident in face_edges.values():
        for index in incident:
            adjacency[index].update(incident)
    pending = set(results)
    islands = []
    while pending:
        island = set()
        queue = [pending.pop()]
        while queue:
            index = queue.pop()
            island.add(index)
            neighbors = adjacency[index] & pending
            pending.difference_update(neighbors)
            queue.extend(neighbors)
        islands.append(island)

    footprint_area = abs(area(points))
    matches = [island for island in islands if abs(sum(results[i][1] for i in island) - footprint_area)
               <= max(epsilon ** 2, footprint_area * 2e-5)]
    if not matches:
        raise ValueError("The contact border crosses a hole, an outside edge or a folded surface.")
    if len(matches) > 1:
        raise ValueError("The footprint overlaps multiple layers of the target surface.")
    return {index: results[index][0] for index in matches[0]}


def edge_corners(a, b, points, epsilon, planar=False):
    sequence = []
    for point in points:
        t = line_parameter(a.point, b.point, point.point, epsilon, planar)
        if t is not None:
            sequence.append((t, point))
    return sorted(sequence, key=lambda item: item[0])


def join(host, insert):
    """Return the welded faces and each closed contact seam in the cut frame."""
    if not host or not insert:
        raise ValueError("Both the target and insert must have faces.")
    coords = [corner.point for face in insert for corner in face.corners]
    extent = max(max(p[i] for p in coords) - min(p[i] for p in coords) for i in (0, 1))
    epsilon = max(1e-6, extent * 2e-6)
    patches, details = _insert_patches(insert, epsilon)
    result, seams = host, []
    for faces, border in patches:
        result, seam = _join_patch(result, faces, border, epsilon)
        seams.append(seam)
    return result + details, seams


def _join_patch(host, insert, border, epsilon):
    affected = affected_faces(host, border, epsilon)
    cut_points = {}
    clipped_edges = []
    target = []
    for index, face in enumerate(host):
        for polygon in affected.get(index, (face.corners,)):
            target.append(replace(face, corners=polygon))
            if index in affected:
                clipped_edges.extend(edges(polygon))
                for corner in polygon:
                    cut_points[corner.key] = corner

    # A straight run of the asset boundary can have vertices the clipping
    # operation did not create. Split the target seam at those vertices too.
    for corner in border:
        if any(dist(corner.point[:2], point.point[:2]) <= epsilon for point in cut_points.values()):
            continue
        for a, b in clipped_edges:
            t = line_parameter(a.point, b.point, corner.point, epsilon, planar=True)
            if t is not None:
                point = mix(a, b, t, epsilon)
                cut_points[point.key] = point

    # Align both sides to the same vertex sequence, including subdivisions in
    # the middle of either original edge.
    seam, segments = [], {}
    for a, b in edges(border):
        length = dist(a.point[:2], b.point[:2])
        if length <= epsilon:
            raise ValueError("The projected contact border contains a collapsed edge.")
        points = edge_corners(a, b, cut_points.values(), epsilon, planar=True)
        if not points or abs(points[0][0]) > epsilon / length or abs(points[-1][0] - 1) > epsilon / length:
            raise ValueError("Could not find a complete seam on the target.")
        if any(dist(p.point[:2], q.point[:2]) <= epsilon and dist(p.point, q.point) > epsilon
               for (_, p), (_, q) in zip(points, points[1:])):
            raise ValueError("The seam crosses overlapping target faces.")
        points = [(t, p) for i, (t, p) in enumerate(points)
                  if i == 0 or dist(p.point, points[i - 1][1].point) > epsilon]
        segments[a.key, b.key] = points
        seam.extend(p for _, p in points[:-1])

    # Clipping can introduce a corner on an edge shared with an untouched face.
    # Insert it on both sides to avoid a T-junction.
    stitched = []
    for face in target:
        corners = []
        for a, b in edges(face.corners):
            corners.append(a)
            for t, point in edge_corners(a, b, cut_points.values(), epsilon):
                if dist(point.point, a.point) > epsilon and dist(point.point, b.point) > epsilon:
                    if dist(point.point, corners[-1].point) > epsilon:
                        corners.append(replace(mix(a, b, t, epsilon), key=point.key, point=point.point))
        stitched.append(replace(face, corners=tuple(corners)))

    snapped = {start: points[0][1] for (start, _), points in segments.items()}
    for face in insert:
        corners = []
        for a, b in edges(face.corners):
            match = snapped.get(a.key)
            corners.append(replace(a, key=match.key, point=match.point) if match else a)
            for t, point in segments.get((a.key, b.key), ())[1:-1]:
                corners.append(replace(mix(a, b, t, epsilon), key=point.key, point=point.point))
        stitched.append(replace(face, corners=tuple(corners)))

    # Every segment of the seam must have two faces of opposite winding.
    oriented = Counter((a.key, b.key) for face in stitched for a, b in edges(face.corners))
    for a, b in edges(seam):
        if a.key == b.key or oriented[a.key, b.key] != 1 or oriented[b.key, a.key] != 1:
            raise ValueError("The cut could not produce a closed welded seam.")
    original = Counter(frozenset((a.key, b.key)) for face in host for a, b in edges(face.corners))
    border_edges = {edge for edge, count in original.items() if count == 1}
    selected_border = {frozenset((a.key, b.key)) for a, b in edges(border)}
    original_insert_edges = Counter(frozenset((a.key, b.key)) for face in insert for a, b in edges(face.corners))
    border_keys = {start: points[0][1].key for (start, _), points in segments.items()}
    border_edges.update(
        frozenset(border_keys.get(key, key) for key in edge)
        for edge, count in original_insert_edges.items() if count == 1 and edge not in selected_border
    )
    original_open = [(a, b) for face in host for a, b in edges(face.corners)
                     if frozenset((a.key, b.key)) in border_edges]
    checked = set()
    for face in stitched:
        for a, b in edges(face.corners):
            edge = frozenset((a.key, b.key))
            if edge in checked:
                continue
            checked.add(edge)
            forward, backward = oriented[a.key, b.key], oriented[b.key, a.key]
            if forward == backward == 1 or edge in border_edges:
                continue
            if forward + backward == 1 and any(
                line_parameter(c.point, d.point, a.point, epsilon) is not None
                and line_parameter(c.point, d.point, b.point, epsilon) is not None
                for c, d in original_open
            ):
                continue
            if original[edge] == 0 or a.key in cut_points or b.key in cut_points:
                raise ValueError("The cut creates an open or non-manifold edge in the target.")
    return stitched, seam


