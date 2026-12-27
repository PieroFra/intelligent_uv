# pylint: disable=invalid-name
"""
Intelligent UV Mapping — ISLAND ORIENTATION

Turns each island to the angle at which it occupies the least rectangle, before
the packer sees it.

The packer arranges islands; it does not reshape them. A shell that comes out of
the unwrap at forty degrees to the axes carries a bounding rectangle far larger
than the shell itself, and whatever the packer does with it, that waste is
already baked in. Rotating the shell first is the one improvement that costs the
packer nothing and gives it strictly more room to work with.

The angle is found with rotating calipers over the convex hull, which is exact
rather than approximate: the minimum-area rectangle around a convex polygon
always has one side flush with a hull edge, so testing every hull edge finds the
true optimum. Principal component analysis is the usual shortcut here and is
wrong often enough to matter — it minimises variance, not enclosing area, and an
L-shaped or crescent island sends it off by tens of degrees.

Rotation happens around the island's own centroid, so nothing moves out of the
region it occupied; the packer decides placement afterwards as it always did.

A second mode serves layouts that need a semantic direction rather than the
smallest rectangle: World Z-Up rotates each island so World +Z (gravity up)
reads as UV +V, for wood grain, archviz, and props whose vertical must survive
texturing. It pairs with a pack rotation mode that cannot undo the alignment.
"""

import math

from mathutils import Vector

from .utils import loop_uv, polygon_loop_range, set_loop_uv


class OrientResult:
    """Bounding area before and after orienting, and how many islands moved."""
    def __init__(self):
        self.islands = 0
        self.rotated = 0
        self.area_before = 0.0
        self.area_after = 0.0

    @property
    def improvement(self):
        if self.area_before <= 1e-12:
            return 0.0
        return 1.0 - (self.area_after / self.area_before)


def convex_hull(points):
    """
    Andrew's monotone chain hull, counter-clockwise.

    The hull is what makes the calipers exact, and it also shrinks the work:
    an island with four thousand loops usually has a hull of a few dozen
    points, and only those are tested.
    """
    unique = sorted(set(points))
    if len(unique) < 3:
        return unique

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)

    upper = []
    for p in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)

    return lower[:-1] + upper[:-1]


def min_area_angle(points):
    """
    The rotation that makes the enclosing rectangle smallest.

    Returns (angle_radians, area_before, area_after). The angle is what to
    rotate the points BY, so applying it leaves the minimal rectangle
    axis-aligned.
    """
    hull = convex_hull(points)

    if len(hull) < 3:
        return 0.0, 0.0, 0.0

    def bbox_area(pts):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (max(xs) - min(xs)) * (max(ys) - min(ys))

    original = bbox_area(hull)

    best_angle = 0.0
    best_area = original

    for i in range(len(hull)):
        x1, y1 = hull[i]
        x2, y2 = hull[(i + 1) % len(hull)]

        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length <= 1e-12:
            continue

        # Rotate so this hull edge lies along the x axis, then measure.
        cos_a, sin_a = dx / length, -dy / length

        min_x = min_y = float("inf")
        max_x = max_y = -float("inf")

        for px, py in hull:
            rx = px * cos_a - py * sin_a
            ry = px * sin_a + py * cos_a
            min_x = min(min_x, rx)
            max_x = max(max_x, rx)
            min_y = min(min_y, ry)
            max_y = max(max_y, ry)

        area = (max_x - min_x) * (max_y - min_y)

        if area < best_area - 1e-12:
            best_area = area
            best_angle = math.atan2(-dy, dx)

    return best_angle, original, best_area


def _face_loop_uvs(mesh, uv_layer, face):
    """
    Yields (vertex_position, (u, v)) for each loop of `face`.

    Accepts both a bpy mesh polygon (vertex_index into mesh.vertices, UV in
    uv_layer.data) and a bmesh face (loop.vert, UV in uv_layer[loop]), so the
    same routine serves the pipeline and interactive bmesh tooling.
    """
    if hasattr(face, "loops") and not hasattr(face, "loop_indices"):
        for loop in face.loops:
            uv = uv_layer[loop].uv
            yield loop.vert.co.copy(), (float(uv[0]), float(uv[1]))
        return

    data = getattr(uv_layer, "data", None)
    vertices = getattr(mesh, "vertices", None)
    if data is None or vertices is None:
        return
    for li in face.loop_indices:
        uv = data[li].uv
        loop = mesh.loops[li]
        vertex = vertices[loop.vertex_index]
        yield vertex.co.copy(), (float(uv[0]), float(uv[1]))


def _face_area(face):
    """Area of a bpy polygon or a bmesh face, 0.0 when unavailable."""
    try:
        if hasattr(face, "calc_area"):
            return float(face.calc_area())
        return float(face.area)
    except (AttributeError, TypeError, ValueError):
        return 0.0


def world_up_angle(mesh_or_bm, uv_layer, face_indices, world_matrix=None):
    """
    The rotation that brings World +Z upright to UV +V across an island.

    World +Z is projected onto each face's tangent plane and mapped into UV
    space through the face's own 3D-to-UV Jacobian (two non-collinear edges of
    the face define it). The per-face UV directions are averaged with 3D face
    area as the weight, so big faces speak louder than slivers.

    Returns the angle (radians) to rotate the island's UVs BY so that the
    projected World +Z ends up along UV +V. Horizontal faces (normal parallel
    to +Z) and degenerate triangles contribute nothing; an island with no
    usable contribution at all returns 0.0.
    """
    if uv_layer is None or face_indices is None:
        return 0.0

    up = Vector((0.0, 0.0, 1.0))
    m3 = None
    if world_matrix is not None:
        try:
            m3 = world_matrix.to_3x3()
        except (AttributeError, TypeError, ValueError):
            m3 = None

    faces = getattr(mesh_or_bm, "faces", None)
    if faces is None:
        faces = getattr(mesh_or_bm, "polygons", None)
    if faces is None:
        return 0.0

    def face_at(index):
        try:
            return faces[index]
        except (KeyError, IndexError, TypeError):
            return None

    sum_x = 0.0
    sum_y = 0.0
    weight = 0.0

    for fidx in face_indices:
        face = face_at(fidx)
        if face is None:
            continue

        area = _face_area(face)
        if not math.isfinite(area) or area <= 1e-12:
            continue

        samples = list(_face_loop_uvs(mesh_or_bm, uv_layer, face))
        if len(samples) < 3:
            continue

        origin, uv0 = samples[0]
        if not (math.isfinite(origin.x) and math.isfinite(origin.y) and math.isfinite(origin.z)
                and math.isfinite(uv0[0]) and math.isfinite(uv0[1])):
            continue

        # First pair of edges from the origin that is not collinear: the two
        # sides of the 3D->UV Jacobian in world space (so rotation and
        # non-uniform scale are accounted for accurately).
        basis = None
        for i in range(1, len(samples) - 1):
            p_i, uv_i = samples[i]
            if not (math.isfinite(p_i.x) and math.isfinite(p_i.y) and math.isfinite(p_i.z)
                    and math.isfinite(uv_i[0]) and math.isfinite(uv_i[1])):
                continue
            e1 = p_i - origin
            if m3 is not None:
                e1 = m3 @ e1
            if not (math.isfinite(e1.x) and math.isfinite(e1.y) and math.isfinite(e1.z)) or e1.length <= 1e-12:
                continue
            for j in range(i + 1, len(samples)):
                p_j, uv_j = samples[j]
                if not (math.isfinite(p_j.x) and math.isfinite(p_j.y) and math.isfinite(p_j.z)
                        and math.isfinite(uv_j[0]) and math.isfinite(uv_j[1])):
                    continue
                e2 = p_j - origin
                if m3 is not None:
                    e2 = m3 @ e2
                if not (math.isfinite(e2.x) and math.isfinite(e2.y) and math.isfinite(e2.z)) or e2.length <= 1e-12:
                    continue
                cross = e1.cross(e2)
                cross_len = cross.length
                if not math.isfinite(cross_len) or cross_len <= 1e-12:
                    continue
                duv1 = (uv_i[0] - uv0[0], uv_i[1] - uv0[1])
                duv2 = (uv_j[0] - uv0[0], uv_j[1] - uv0[1])
                det_uv = duv1[0] * duv2[1] - duv1[1] * duv2[0]
                if not math.isfinite(det_uv) or abs(det_uv) <= 1e-12:
                    continue
                basis = (e1, e2, cross / cross_len, 0.5 * cross_len, duv1, duv2)
                break
            if basis is not None:
                break

        if basis is None:
            continue

        e1, e2, normal, world_area, duv1, duv2 = basis

        # World +Z flattened onto the world-space face plane; a horizontal
        # face has no in-plane component and says nothing about which way is up.
        projected = up - normal * up.dot(normal)
        if not math.isfinite(projected.length) or projected.length <= 1e-9:
            continue

        # Solve projected = s*e1 + t*e2 in the face plane (scale-invariant det).
        g11 = e1.dot(e1)
        g12 = e1.dot(e2)
        g22 = e2.dot(e2)
        det = g11 * g22 - g12 * g12
        if not (math.isfinite(det) and g11 > 0.0 and g22 > 0.0) or abs(det) <= 1e-12 * g11 * g22:
            continue
        r1 = e1.dot(projected)
        r2 = e2.dot(projected)
        s = (g22 * r1 - g12 * r2) / det
        t = (g11 * r2 - g12 * r1) / det

        dir_x = s * duv1[0] + t * duv2[0]
        dir_y = s * duv1[1] + t * duv2[1]
        if not (math.isfinite(dir_x) and math.isfinite(dir_y)):
            continue

        w = world_area if (math.isfinite(world_area) and world_area > 1e-12) else area
        sum_x += dir_x * w
        sum_y += dir_y * w
        weight += w

    if not math.isfinite(weight) or weight <= 1e-12:
        return 0.0

    avg_x = sum_x / weight
    avg_y = sum_y / weight
    if not (math.isfinite(avg_x) and math.isfinite(avg_y)) or math.hypot(avg_x, avg_y) <= 1e-9:
        return 0.0

    angle = math.atan2(avg_x, avg_y)
    return angle if math.isfinite(angle) else 0.0


def _island_loops_and_points(mesh, uv_layer, faces):
    """Collects the loop indices and UV points of an island's faces."""
    polygons = mesh.polygons
    loop_count = len(mesh.loops)

    loops = []
    points = []

    for fidx in faces:
        if not (0 <= fidx < len(polygons)):
            continue
        start, end = polygon_loop_range(polygons[fidx])
        for i in range(start, min(end, loop_count)):
            uv = loop_uv(uv_layer, i)
            if uv is not None:
                loops.append(i)
                points.append(uv)

    return loops, points


def _rotate_island(uv_layer, loops, points, angle, cx, cy):
    """Rotates an island's UVs by `angle` around (cx, cy), in place."""
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    for loop_index, (px, py) in zip(loops, points):
        ox, oy = px - cx, py - cy
        set_loop_uv(
            uv_layer,
            loop_index,
            cx + ox * cos_a - oy * sin_a,
            cy + ox * sin_a + oy * cos_a,
        )


def _bbox_area(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


def _centroid(points):
    n = len(points)
    return (
        sum(p[0] for p in points) / n,
        sum(p[1] for p in points) / n,
    )


def _orient_islands_world_up(mesh, uv_layer, island_analysis, report,
                             world_matrix):
    """Rotates every island so World +Z reads as UV +V. Returns OrientResult."""
    result = OrientResult()
    islands = getattr(island_analysis, "islands", None) or []

    for record in islands:
        faces = record.get("faces", [])
        if not faces:
            continue

        loops, points = _island_loops_and_points(mesh, uv_layer, faces)
        if len(points) < 3:
            continue

        result.islands += 1

        before = _bbox_area(points)
        result.area_before += before

        angle = world_up_angle(mesh, uv_layer, faces, world_matrix)
        if angle == 0.0:
            result.area_after += before
            continue

        cx, cy = _centroid(points)
        rotated = [
            (
                cx + (px - cx) * math.cos(angle) - (py - cy) * math.sin(angle),
                cy + (px - cx) * math.sin(angle) + (py - cy) * math.cos(angle),
            )
            for px, py in points
        ]
        after = _bbox_area(rotated)

        _rotate_island(uv_layer, loops, points, angle, cx, cy)

        result.area_after += after
        result.rotated += 1

    if report and result.rotated:
        report(
            "INFO",
            f"Aligned {result.rotated} of {result.islands} islands to "
            "World +Z (gravity up in UV space)."
        )

    return result


def orient_islands(mesh, uv_layer, island_analysis, min_gain=0.02,
                   report=None, mode='MIN_AREA', world_matrix=None):
    """
    Rotates every island to its orientation mode's target angle.

    'MIN_AREA' (default) turns each island to the angle at which it occupies
    the least rectangle; 'WORLD_Z_UP' turns each island so World +Z reads as
    UV +V; 'NONE' leaves the unwrapped orientation untouched.

    `min_gain` is the fraction of bounding area that must be saved before an
    island is touched. Rotating for a one percent gain costs the same float
    error as rotating for a fifty percent one, and on an island already close
    to aligned it is pure noise. It applies to 'MIN_AREA' only: the World Z-Up
    alignment is a semantic request, not an area optimization, so it rotates
    whenever there is a measurable angle.

    Returns an OrientResult.
    """
    if str(mode or 'MIN_AREA').upper() == 'NONE':
        return OrientResult()

    if str(mode or 'MIN_AREA').upper() == 'WORLD_Z_UP':
        return _orient_islands_world_up(
            mesh, uv_layer, island_analysis, report, world_matrix
        )

    result = OrientResult()
    islands = getattr(island_analysis, "islands", None) or []

    if not islands or uv_layer is None:
        return result

    polygons = mesh.polygons
    loop_count = len(mesh.loops)

    for record in islands:
        faces = record.get("faces", [])
        if not faces:
            continue

        loops, points = _island_loops_and_points(mesh, uv_layer, faces)

        if len(points) < 3:
            continue

        result.islands += 1

        angle, before, after = min_area_angle(points)
        result.area_before += before

        if before <= 1e-12 or angle == 0.0 or (before - after) < min_gain * before:
            result.area_after += before
            continue

        cx = sum(p[0] for p in points) / len(points)
        cy = sum(p[1] for p in points) / len(points)

        cos_a, sin_a = math.cos(angle), math.sin(angle)

        for loop_index, (px, py) in zip(loops, points):
            ox, oy = px - cx, py - cy
            set_loop_uv(
                uv_layer,
                loop_index,
                cx + ox * cos_a - oy * sin_a,
                cy + ox * sin_a + oy * cos_a,
            )

        result.area_after += after
        result.rotated += 1

    if report and result.rotated:
        report(
            "INFO",
            f"Oriented {result.rotated} of {result.islands} islands, "
            f"shrinking their combined bounding area by "
            f"{result.improvement * 100.0:.1f}%."
        )

    return result


def candidate_pack_angles(points, rotation_mode='ANY', concavity=1.0):
    """
    Returns candidate rotation angles (radians) for concave bitmask packing.

    - 'NONE': [0.0]
    - 'AXIS_ALIGNED': [0.0, pi]
    - 'CARDINAL': [0.0, pi/2, pi, 3*pi/2]
    - 'ANY': 16 angles when concavity < 0.65 else 8 angles, guided by
      `min_area_angle(points)` so the minimal-bounding angle is tried first.
    """
    mode = str(rotation_mode or 'ANY').upper()
    if mode == 'NONE':
        return [0.0]
    if mode == 'AXIS_ALIGNED':
        return [0.0, math.pi]
    if mode == 'CARDINAL':
        return [0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi]

    base_angle = 0.0
    if points and len(points) >= 3:
        try:
            base_angle = float(min_area_angle(points)[0])
            if not math.isfinite(base_angle):
                base_angle = 0.0
        except Exception:
            base_angle = 0.0

    try:
        conc = float(concavity)
    except (TypeError, ValueError):
        conc = 1.0

    steps = 16 if conc < 0.65 else 8
    step_rad = (2.0 * math.pi) / float(steps)

    raw = [base_angle + i * step_rad for i in range(steps)]
    # Also include 0.0 if not already close so unrotated alignment is tested.
    raw.append(0.0)

    angles = []
    two_pi = 2.0 * math.pi
    for ang in raw:
        norm = ang % two_pi
        if not any(
            min(abs(norm - prev), two_pi - abs(norm - prev)) <= 1e-6
            for prev in angles
        ):
            angles.append(norm)

    return angles

