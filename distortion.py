# pylint: disable=invalid-name
"""
Intelligent UV Mapping — DISTORTION ANALYZER

Output quality metrics: texel density spread and angular distortion.
"""

import math

from .utils import (
    bulk_loop_attribute,
    bulk_loop_ranges,
    bulk_vertex_coords,
    loop_uv,
    polygon_loop_range,
    read_all_uvs,
)


# =============================================================================
# 7c. DISTORTION ANALYZER — Output Quality Metrics
# =============================================================================

def _signed_area_2d(points):
    """Signed shoelace area of a polygon given as 2D points (positive = CCW)."""
    area2 = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        area2 += x1 * y2 - x2 * y1
    return area2 * 0.5


def detect_flipped_faces(mesh, uv_layer):
    """
    Indices of faces whose UV winding is inverted in UV space.

    A face is flipped when the signed shoelace area of its UV polygon is
    negative (`< -1e-10`) while the 3D face has positive area: the solver or
    a manual edit mirrored it. An island that was mirrored uniformly reports
    every one of its faces here — that is the accurate count, and the caller
    decides whether one repair pass fixes the whole island or only part of it.

    Accepts either a mesh (RNA: `mesh.polygons`/`mesh.loops` plus an RNA UV
    layer) or a bmesh (`mesh.faces` plus a bmesh UV layer). Returns face
    indices in iteration order; unreadable or non-finite faces are skipped.
    """
    flipped = []
    if mesh is None or uv_layer is None:
        return flipped

    is_bmesh = not hasattr(mesh, "polygons") and hasattr(mesh, "faces")

    if is_bmesh:
        for fidx, face in enumerate(mesh.faces):
            try:
                if face.calc_area() <= 1e-10:
                    continue
                pts = [tuple(loop[uv_layer].uv) for loop in face.loops]
            except Exception:
                continue
            if len(pts) < 3:
                continue
            if not all(math.isfinite(u) and math.isfinite(v) for u, v in pts):
                continue
            if _signed_area_2d(pts) < -1e-10:
                flipped.append(fidx)
        return flipped

    polygons = getattr(mesh, "polygons", [])
    loop_count = len(getattr(mesh, "loops", []))

    for fidx, poly in enumerate(polygons):
        if poly.area <= 1e-10:
            continue

        start, end = polygon_loop_range(poly)
        pts = []
        for i in range(start, min(end, loop_count)):
            uv = loop_uv(uv_layer, i)
            if uv is not None:
                pts.append(uv)

        if len(pts) < 3:
            continue
        if not all(math.isfinite(u) and math.isfinite(v) for u, v in pts):
            continue
        if _signed_area_2d(pts) < -1e-10:
            flipped.append(fidx)

    return flipped


class DistortionResult:
    """Quality metrics of a finished UV layout."""

    def __init__(self):
        self.ok = False
        self.warnings = []

        # Texel density: UV area per unit of 3D area, normalized to the mean.
        self.density_min = 0.0
        self.density_max = 0.0
        self.density_mean = 0.0
        self.density_deviation = 0.0

        # Angular distortion, in degrees, per face corner.
        self.angle_error_mean = 0.0
        self.angle_error_max = 0.0

        self.faces_measured = 0
        self.degenerate_faces = 0
        self.overlapping_pairs = 0

        # Faces whose UVs or vertex positions carry NaN/infinite values. They
        # are dropped from every metric: a NaN is not a measurement, and one
        # poison value used to turn the whole report into "spread 0.0%".
        self.nonfinite_faces = 0
        self.partial = False

        # Faces whose UV polygon has inverted winding in UV space (negative
        # signed shoelace area while the 3D face has positive area). An island
        # mirrored as a whole reports every one of its faces here on purpose:
        # the repair stage decides whether to re-unwrap or cut it.
        self.flipped_faces = 0
        self.flipped_face_indices = ()

    def summary(self):
        if not self.ok:
            if self.partial and self.nonfinite_faces:
                return (
                    f"Partial measurement ({self.nonfinite_faces} non-finite "
                    "face(s) excluded; quality check failed): "
                    f"Texel density spread {self.density_deviation * 100.0:.1f}% "
                    f"(min {self.density_min:.2f}x, max {self.density_max:.2f}x), "
                    f"angle error {self.angle_error_mean:.1f} deg mean / "
                    f"{self.angle_error_max:.1f} deg max."
                )
            # A failed measurement used to print its zero-initialised fields as
            # "spread 0.0%, min 0.00x", which reads as a perfect layout. Say
            # what went wrong instead of quoting numbers nobody measured.
            reasons = " ".join(self.warnings) or "the analysis did not run."
            return f"Distortion quality unavailable: {reasons}"

        return (
            f"Texel density spread {self.density_deviation * 100.0:.1f}% "
            f"(min {self.density_min:.2f}x, max {self.density_max:.2f}x), "
            f"angle error {self.angle_error_mean:.1f} deg mean / "
            f"{self.angle_error_max:.1f} deg max."
        )


class DistortionAnalyzer:
    """
    Measures how faithful the UV layout is to the 3D surface.

    Two independent errors matter and a single number hides one of them:

    - Texel density variation: the ratio of UV area to 3D area per face. A
      layout can be perfectly angle-preserving yet still have one island at
      four times the resolution of another.
    - Angular distortion: the difference between each corner angle in 3D and
      its counterpart in UV space. This is what makes textures visibly shear.

    Densities are reported relative to the mean, so the numbers stay meaningful
    regardless of object scale.
    """

    @staticmethod
    def _corner_angles(points):
        """Interior angles, in degrees, of a polygon given as 2D or 3D points."""
        n = len(points)
        angles = []

        for i in range(n):
            prev_pt = points[(i - 1) % n]
            cur = points[i]
            next_pt = points[(i + 1) % n]

            v1 = [a - b for a, b in zip(prev_pt, cur)]
            v2 = [a - b for a, b in zip(next_pt, cur)]

            len1 = math.sqrt(sum(c * c for c in v1))
            len2 = math.sqrt(sum(c * c for c in v2))

            if len1 <= 1e-12 or len2 <= 1e-12:
                angles.append(None)
                continue

            dot = sum(a * b for a, b in zip(v1, v2)) / (len1 * len2)
            angles.append(math.degrees(math.acos(max(-1.0, min(1.0, dot)))))

        return angles

    @staticmethod
    def _polygon_area_2d(points):
        area2 = 0.0
        n = len(points)
        for i in range(n):
            x1, y1 = points[i]
            x2, y2 = points[(i + 1) % n]
            area2 += x1 * y2 - x2 * y1
        return abs(area2) * 0.5

    @classmethod
    def analyze(cls, mesh, uv_layer, mesh_analysis):
        result = DistortionResult()

        if not mesh or not uv_layer:
            result.warnings.append("Mesh or UV layer unavailable for distortion analysis.")
            return result

        polygons = getattr(mesh, "polygons", [])
        vertices = getattr(mesh, "vertices", [])
        loop_count = len(getattr(mesh, "loops", []))
        face_areas = getattr(mesh_analysis, "face_areas", []) or []

        # Bulk reads: one RNA call per attribute for the whole mesh, instead
        # of one per loop and per vertex.
        uv_flat = read_all_uvs(uv_layer, loop_count)
        ranges = bulk_loop_ranges(mesh, len(polygons))
        loop_vert = bulk_loop_attribute(mesh, "vertex_index", loop_count)
        coords = bulk_vertex_coords(mesh, len(vertices))
        use_bulk = (
            uv_flat is not None and ranges is not None
            and loop_vert is not None and coords is not None
        )

        densities = []
        weights = []
        angle_errors = []
        max_angle_error = 0.0
        nonfinite_faces = 0
        flipped_indices = []

        for fidx, poly in enumerate(polygons):
            mesh_area = face_areas[fidx] if fidx < len(face_areas) else 0.0

            # A NaN area is not a small area: `nan <= 1e-12` is False, so the
            # poison value sailed through this test and poisoned the mean, the
            # variance and finally the report.
            if not math.isfinite(mesh_area):
                nonfinite_faces += 1
                continue

            if mesh_area <= 1e-12:
                result.degenerate_faces += 1
                continue

            if use_bulk:
                start = ranges[0][fidx]
                end = min(start + ranges[1][fidx], loop_count)

                uvs = [
                    (float(uv_flat[i * 2]), float(uv_flat[i * 2 + 1]))
                    for i in range(start, end)
                ]
                verts_3d = []
                for i in range(start, end):
                    vi = int(loop_vert[i]) * 3
                    verts_3d.append((
                        float(coords[vi]),
                        float(coords[vi + 1]),
                        float(coords[vi + 2]),
                    ))
            else:
                start, end = polygon_loop_range(poly)

                uvs = []
                for i in range(start, min(end, loop_count)):
                    uv = loop_uv(uv_layer, i)
                    if uv is not None:
                        uvs.append(uv)

                # Angular error needs the 3D corners in the same order as the UVs.
                try:
                    verts_3d = [tuple(vertices[v].co) for v in poly.vertices]
                except Exception:
                    verts_3d = []

            if len(uvs) < 3:
                result.degenerate_faces += 1
                continue

            # The UV coordinates themselves can carry the poison value, in
            # which case the shoelace area is not finite for the same reason.
            if not all(math.isfinite(u) and math.isfinite(v) for u, v in uvs):
                nonfinite_faces += 1
                continue

            uv_area = cls._polygon_area_2d(uvs)
            if not math.isfinite(uv_area):
                nonfinite_faces += 1
                continue
            if uv_area <= 1e-14:
                result.degenerate_faces += 1
                continue

            # A negative signed area with a positive 3D area is an inverted
            # face: the UV polygon winds the other way around.
            if _signed_area_2d(uvs) < -1e-10:
                flipped_indices.append(fidx)

            density = uv_area / mesh_area
            if not math.isfinite(density):
                nonfinite_faces += 1
                continue

            densities.append(density)
            weights.append(mesh_area)

            if len(verts_3d) == len(uvs) and all(
                math.isfinite(c) for corner in verts_3d for c in corner
            ):
                angles_3d = cls._corner_angles(verts_3d)
                angles_uv = cls._corner_angles(uvs)

                for a3, a2 in zip(angles_3d, angles_uv):
                    if a3 is None or a2 is None:
                        continue
                    error = abs(a3 - a2)
                    angle_errors.append(error)
                    max_angle_error = max(max_angle_error, error)

            result.faces_measured += 1

        result.nonfinite_faces = nonfinite_faces
        if nonfinite_faces:
            result.warnings.append(
                f"{nonfinite_faces} face(s) carry non-finite UV or vertex data "
                "and were excluded from every number below: no metric describes "
                "them, and they will bake as garbage. Delete or rebuild them."
            )

        result.flipped_face_indices = tuple(flipped_indices)
        result.flipped_faces = len(flipped_indices)
        if flipped_indices:
            result.warnings.append(
                f"{len(flipped_indices)} face(s) have inverted UV winding "
                "(flipped): textures read mirrored there. Re-unwrap or flip "
                "the island."
            )

        if not densities:
            result.warnings.append("No measurable faces for distortion analysis.")
            return result

        total_weight = sum(weights)
        mean_density = (
            sum(d * w for d, w in zip(densities, weights)) / total_weight
            if total_weight > 0 else sum(densities) / len(densities)
        )

        if not math.isfinite(mean_density):
            result.warnings.append(
                "Texel density variation could not be measured: the layout "
                "produced non-finite values."
            )
            return result

        if mean_density <= 1e-14:
            result.warnings.append("Degenerate UV layout: mean density is zero.")
            return result

        # Report densities relative to the mean: 1.0 means perfectly uniform.
        relative = [d / mean_density for d in densities]

        result.density_min = min(relative)
        result.density_max = max(relative)
        result.density_mean = 1.0

        variance = sum(
            w * (r - 1.0) ** 2 for r, w in zip(relative, weights)
        ) / max(total_weight, 1e-12)

        if not math.isfinite(variance):
            # `max(0.0, nan)` is 0.0, and a 0.0% spread is the report of a
            # flawless layout: refuse to answer instead of answering wrong.
            # The variance of a finite measurement cannot overflow — every
            # relative term is bounded by the face count — so this is the
            # defensive branch of a value that no longer reaches here.
            result.density_deviation = float("nan")
            result.warnings.append(
                "Texel density variation is not finite, so no spread can be "
                "reported: the layout still holds values the metrics cannot use."
            )
            return result

        result.density_deviation = math.sqrt(max(0.0, variance))

        if angle_errors:
            result.angle_error_mean = sum(angle_errors) / len(angle_errors)
            result.angle_error_max = max_angle_error

        if result.density_deviation > 0.35:
            # A handful of degenerate faces can dominate the spread, so name
            # them: "enable normalization" is useless advice when it is already
            # on and the real problem is a few zero-area islands.
            near_zero = sum(1 for r in relative if r < 0.01)
            extreme = sum(1 for r in relative if r > 4.0)

            detail = ""
            if near_zero or extreme:
                detail = (
                    f" {near_zero} faces are near-zero area and {extreme} are "
                    "more than 4x the mean; those outliers drive most of this "
                    "number."
                )

            result.warnings.append(
                f"High texel density variation "
                f"({result.density_deviation * 100.0:.0f}%).{detail}"
            )

        if result.angle_error_mean > 12.0:
            result.warnings.append(
                f"High angular distortion ({result.angle_error_mean:.1f} degrees mean): "
                "consider lowering the curvature threshold for more seams."
            )
        elif result.angle_error_max > 60.0:
            # A low mean with a large maximum is a different problem: the layout
            # is fine overall and a few faces are folded or inverted.
            result.warnings.append(
                f"Angular distortion is low on average ({result.angle_error_mean:.1f} "
                f"degrees) but reaches {result.angle_error_max:.0f} degrees on some "
                "faces: a few faces are likely folded or inverted rather than the "
                "layout being bad."
            )

        if nonfinite_faces > 0:
            result.ok = False
            result.partial = result.faces_measured > 0
        else:
            result.ok = True
            result.partial = False
        return result


    @classmethod
    def measure_fill(cls, mesh, uv_layer, island_analysis):
        """
        How much of the UV square the islands actually cover.

        Every other metric here describes distortion — whether the texture is
        stretched. This describes waste: how much of the texture the asset
        never touches. They are independent, and a layout can be perfect on one
        and terrible on the other.

        Two numbers are returned because they answer different questions:

        - `coverage` is island area over the whole unit square, which is what
          decides how much texture resolution the asset actually gets. On a
          UDIM layout it is the SUM over the tiles, so it can exceed 1.0: two
          full tiles cover twice the unit square and that is not a mistake.
        - `efficiency` is island area over the area of the bounding box the
          layout occupies, which separates "packed loosely" from "packed well
          but scaled small". A layout can be 40% coverage and 95% efficient,
          in which case the fix is to scale up, not to repack.

        `tiles` and `coverage_per_tile` are what a report should quote: the
        per-tile figure is the one comparable with the unit square, and on a
        multi-tile layout the raw sum ("162.0% of the UV square") is not.

        Faces whose UVs are not finite are skipped and counted in
        `nonfinite_faces`: one poison corner used to turn the whole coverage
        into "nan% of the UV square covered".

        Returns a dict, or None when there is nothing to measure.
        """
        islands = getattr(island_analysis, "islands", None) or []
        if not islands or uv_layer is None:
            return None

        polygons = getattr(mesh, "polygons", [])
        loop_count = len(getattr(mesh, "loops", []))

        total_uv_area = 0.0
        min_u = min_v = float("inf")
        max_u = max_v = -float("inf")
        tile_areas = {}
        nonfinite_faces = 0

        for record in islands:
            for fidx in record.get("faces", ()):
                if not (0 <= fidx < len(polygons)):
                    continue

                start, end = polygon_loop_range(polygons[fidx])
                uvs = []
                for i in range(start, min(end, loop_count)):
                    uv = loop_uv(uv_layer, i)
                    if uv is not None:
                        uvs.append(uv)

                if not all(math.isfinite(u) and math.isfinite(v) for u, v in uvs):
                    nonfinite_faces += 1
                    continue

                for u, v in uvs:
                    min_u = min(min_u, u)
                    max_u = max(max_u, u)
                    min_v = min(min_v, v)
                    max_v = max(max_v, v)

                if len(uvs) >= 3:
                    area = cls._polygon_area_2d(uvs)
                    if not math.isfinite(area):
                        nonfinite_faces += 1
                        continue
                    total_uv_area += area

                    # A face straddling a tile border is booked in the tile of
                    # its lower-left corner: a face split across tiles is a
                    # packing artefact, not something to score twice.
                    tile = (
                        int(math.floor(min(u for u, _ in uvs))),
                        int(math.floor(min(v for _, v in uvs))),
                    )
                    tile_areas[tile] = tile_areas.get(tile, 0.0) + area

        if min_u == float("inf"):
            return None

        span_u = max(0.0, max_u - min_u)
        span_v = max(0.0, max_v - min_v)
        bbox_area = span_u * span_v
        tiles = len(tile_areas)
        coverage_per_tile = (total_uv_area / tiles) if tiles else 0.0

        return {
            "island_area": total_uv_area,
            "coverage": coverage_per_tile,
            "coverage_per_tile": coverage_per_tile,
            "coverage_sum": total_uv_area,
            "tiles": tiles,
            "tile_areas": dict(sorted(tile_areas.items())),
            "efficiency": (
                total_uv_area / bbox_area if bbox_area > 1e-12 else 0.0
            ),
            "bounds": (min_u, min_v, max_u, max_v),
            "island_count": len(islands),
            "nonfinite_faces": nonfinite_faces,
        }

    @classmethod
    def per_island_report(cls, mesh, uv_layer, mesh_analysis, island_analysis,
                          worst=8):
        """
        Per-island density and collapse statistics.

        An aggregate spread figure cannot distinguish "three huge islands are
        broken" from "every island is slightly off", and those need opposite
        fixes: the first is a seam placement problem, the second a packing or
        normalization one. This lists the islands that actually carry the
        collapsed faces.

        Returns a list of dicts sorted worst-first, capped at `worst` entries.
        """
        islands = getattr(island_analysis, "islands", None) or []
        if not islands or not uv_layer:
            return []

        polygons = getattr(mesh, "polygons", [])
        loop_count = len(getattr(mesh, "loops", []))
        face_areas = getattr(mesh_analysis, "face_areas", []) or []

        uv_flat = read_all_uvs(uv_layer, loop_count)
        ranges = bulk_loop_ranges(mesh, len(polygons))
        use_bulk = uv_flat is not None and ranges is not None

        rows = []
        global_uv = 0.0
        global_mesh = 0.0

        for record in islands:
            faces = record.get("faces", [])
            uv_total = 0.0
            mesh_total = 0.0
            collapsed = 0

            for fidx in faces:
                if not (0 <= fidx < len(polygons)):
                    continue

                mesh_area = face_areas[fidx] if fidx < len(face_areas) else 0.0
                if mesh_area <= 1e-12:
                    continue

                if use_bulk:
                    start = ranges[0][fidx]
                    end = min(start + ranges[1][fidx], loop_count)
                    uvs = [
                        (float(uv_flat[i * 2]), float(uv_flat[i * 2 + 1]))
                        for i in range(start, end)
                    ]
                else:
                    start, end = polygon_loop_range(polygons[fidx])
                    uvs = []
                    for i in range(start, min(end, loop_count)):
                        uv = loop_uv(uv_layer, i)
                        if uv is not None:
                            uvs.append(uv)

                uv_area = cls._polygon_area_2d(uvs) if len(uvs) >= 3 else 0.0
                if not math.isfinite(uv_area):
                    collapsed += 1
                    continue

                uv_total += uv_area
                mesh_total += mesh_area

                # Relative to this face's own share: a face whose UV area is a
                # vanishing fraction of its 3D area has been squashed flat.
                if uv_area <= 1e-12 or (uv_area / mesh_area) < 1e-6:
                    collapsed += 1

            global_uv += uv_total
            global_mesh += mesh_total

            rows.append({
                "id": record.get("id", -1),
                "faces": len(faces),
                "uv_area": uv_total,
                "mesh_area": mesh_total,
                "collapsed": collapsed,
                "density": (uv_total / mesh_total) if mesh_total > 1e-12 else 0.0,
            })

        mean_density = (global_uv / global_mesh) if global_mesh > 1e-12 else 0.0

        for row in rows:
            row["relative"] = (
                row["density"] / mean_density if mean_density > 1e-12 else 0.0
            )

        # Worst first: most collapsed faces, then furthest from uniform density.
        rows.sort(
            key=lambda r: (-r["collapsed"], -abs(r["relative"] - 1.0))
        )

        return rows[:worst]


    @staticmethod
    def _segments_intersect(p1, p2, p3, p4):
        """True when segment p1-p2 properly crosses segment p3-p4."""
        def orient(a, b, c):
            return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

        d1 = orient(p3, p4, p1)
        d2 = orient(p3, p4, p2)
        d3 = orient(p1, p2, p3)
        d4 = orient(p1, p2, p4)

        # Strict products: a zero orientation means the segments only touch
        # (shared endpoint, collinear continuation, border contact), and
        # touching is not an overlap — adjacent islands legitimately touch at
        # the margin. Comparing (d > 0) signs misclassifies a zero as a side
        # and reported point contacts as crossings.
        return (d1 * d2 < 0) and (d3 * d4 < 0)

    @classmethod
    def _island_outline_segments(cls, mesh, uv_layer, faces, loop_count):
        """Every face edge of an island, as UV segments (RNA fallback)."""
        segments = []
        polygons = mesh.polygons

        for fidx in faces:
            if not (0 <= fidx < len(polygons)):
                continue

            start, end = polygon_loop_range(polygons[fidx])
            pts = []
            for i in range(start, min(end, loop_count)):
                uv = loop_uv(uv_layer, i)
                if uv is not None:
                    pts.append(uv)

            n = len(pts)
            for i in range(n):
                segments.append((pts[i], pts[(i + 1) % n]))

        return segments

    @classmethod
    def _island_boundary_segments_bulk(cls, faces, ranges, loop_edge, uv_flat,
                                       loop_count):
        """
        Only the island's OUTLINE, as UV segments.

        An edge shared by two faces of the same island is interior: it can
        never cross another island without the outline crossing it too, so
        testing it buys nothing. On a 10k-face island this takes the segment
        count from ~30k down to the few hundred of the actual border — the
        difference between an overlap check that takes minutes and one that
        takes milliseconds.
        """
        starts, totals = ranges
        edge_uses = {}  # edge index -> [count, loop_i, loop_next, loop_i2, loop_next2]

        for fidx in faces:
            if not (0 <= fidx < len(starts)):
                continue

            start = starts[fidx]
            end = min(start + totals[fidx], loop_count)

            for i in range(start, end):
                eidx = int(loop_edge[i])
                if eidx < 0:
                    continue

                nxt = i + 1 if i + 1 < end else start
                entry = edge_uses.get(eidx)
                if entry is None:
                    edge_uses[eidx] = [1, i, nxt, None, None]
                else:
                    entry[0] += 1
                    if entry[3] is None:
                        entry[3], entry[4] = i, nxt

        def point(index):
            return (float(uv_flat[index * 2]), float(uv_flat[index * 2 + 1]))

        def same_point(first, second, epsilon=1e-9):
            return (abs(first[0] - second[0]) <= epsilon
                    and abs(first[1] - second[1]) <= epsilon)

        def same_edge(first, second):
            # Neighbouring faces walk a shared edge in opposite directions, so
            # an interior edge matches either straight or reversed.
            return ((same_point(first[0], second[0])
                     and same_point(first[1], second[1]))
                    or (same_point(first[0], second[1])
                        and same_point(first[1], second[0])))

        segments = []
        for entry in edge_uses.values():
            count, i, nxt = entry[0], entry[1], entry[2]

            if count == 1:
                segments.append((point(i), point(nxt)))
                continue

            # Two uses inside the same record. Identical UVs mean a genuine
            # interior edge: no border, nothing to test. Different UVs mean the
            # record is not a single UV patch — a relief cut or a seam leaves
            # the edge counted twice with two UV pairs, which is exactly what
            # `distortion_relief_cuts` produces inside one planner region — and
            # dropping both copies opens the outline. `_point_in_boundary`
            # casts a parity ray on that outline, so an open one answers at
            # random: measured 37% of probe points wrong on a relief-cuts
            # layout, which surfaced as four "genuine overlaps" that a
            # Sutherland-Hodgman intersection puts at 0.0 UV^2.
            if count == 2 and entry[3] is not None:
                first = (point(i), point(nxt))
                second = (point(entry[3]), point(entry[4]))
                if not same_edge(first, second):
                    segments.append(first)
                    segments.append(second)

        return segments

    # Hard cap on segment-pair tests per island pair. The grid below makes
    # this almost unreachable; it exists so a pathological layout degrades to
    # "unverified" instead of freezing Blender.
    _MAX_SEGMENT_TESTS_PER_PAIR = 2_000_000

    @classmethod
    def build_segment_index(cls, segments):
        """
        Hashes segments into a uniform grid over their own bounding box.

        Returned rather than built inside the comparison because an island in
        a packed layout takes part in many candidate pairs, and rebuilding its
        index for each one dominated everything else: profiling a 315-island
        layout showed 3.3 million dictionary inserts and five of the eight
        seconds spent here. Built once per island, those inserts happen once.

        Returns (grid, cell) or None when there is nothing to index.
        """
        if not segments:
            return None

        clean_segs = [
            (p, q) for p, q in segments
            if (math.isfinite(p[0]) and math.isfinite(p[1])
                and math.isfinite(q[0]) and math.isfinite(q[1]))
        ]
        if not clean_segs:
            return None

        min_x = min(min(p[0], q[0]) for p, q in clean_segs)
        max_x = max(max(p[0], q[0]) for p, q in clean_segs)
        min_y = min(min(p[1], q[1]) for p, q in clean_segs)
        max_y = max(max(p[1], q[1]) for p, q in clean_segs)

        extent = max(max_x - min_x, max_y - min_y)
        if not math.isfinite(extent):
            return None
        cell = max(extent / 32.0, 1e-9)

        grid = {}
        for p, q in clean_segs:
            x0, x1 = (p[0], q[0]) if p[0] <= q[0] else (q[0], p[0])
            y0, y1 = (p[1], q[1]) if p[1] <= q[1] else (q[1], p[1])
            for gx in range(int(x0 // cell), int(x1 // cell) + 1):
                for gy in range(int(y0 // cell), int(y1 // cell) + 1):
                    key = (gx, gy)
                    bucket = grid.get(key)
                    if bucket is None:
                        grid[key] = [(p, q)]
                    else:
                        bucket.append((p, q))

        return grid, cell

    @classmethod
    def _segment_sets_cross(cls, seg_a, seg_b, index_b=None):
        """
        True when any segment of A properly crosses any segment of B.

        `index_b` is B's prebuilt grid. It is optional so the function still
        works standalone, but the caller should pass one: see
        build_segment_index for why.
        """
        if not seg_a or not seg_b:
            return False

        if index_b is None:
            index_b = cls.build_segment_index(seg_b)
            if index_b is None:
                return False

        grid, cell = index_b
        if not grid:
            return False

        min_gx = min(k[0] for k in grid)
        max_gx = max(k[0] for k in grid)
        min_gy = min(k[1] for k in grid)
        max_gy = max(k[1] for k in grid)

        tested = 0
        cells_visited = 0
        max_cells = cls._MAX_SEGMENT_TESTS_PER_PAIR * 4

        for p, q in seg_a:
            if not (math.isfinite(p[0]) and math.isfinite(p[1])
                    and math.isfinite(q[0]) and math.isfinite(q[1])):
                continue
            x0, x1 = (p[0], q[0]) if p[0] <= q[0] else (q[0], p[0])
            y0, y1 = (p[1], q[1]) if p[1] <= q[1] else (q[1], p[1])

            gx0 = max(min_gx, int(x0 // cell))
            gx1 = min(max_gx, int(x1 // cell))
            gy0 = max(min_gy, int(y0 // cell))
            gy1 = min(max_gy, int(y1 // cell))
            if gx0 > gx1 or gy0 > gy1:
                continue

            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    cells_visited += 1
                    if cells_visited > max_cells:
                        return False
                    for r, s in grid.get((gx, gy), ()):
                        # Cheap bbox reject before the exact test.
                        if max(r[0], s[0]) < x0 or min(r[0], s[0]) > x1:
                            continue
                        if max(r[1], s[1]) < y0 or min(r[1], s[1]) > y1:
                            continue

                        tested += 1
                        if cls._segments_intersect(p, q, r, s):
                            return True

            if tested > cls._MAX_SEGMENT_TESTS_PER_PAIR:
                return False

        return False

    _BOUNDARY_EPSILON = 1e-6

    @staticmethod
    def _point_on_boundary(point, segments, tol=None):
        """
        True when `point` lies on one of the boundary segments.

        Shared-seam coordinates come from the same mesh edges, so touching
        islands meet at bitwise-identical coordinates; the tolerance only
        absorbs rounding from the UV pipeline.
        """
        if tol is None:
            tol = DistortionAnalyzer._BOUNDARY_EPSILON

        x, y = point

        for p, q in segments:
            if (min(p[0], q[0]) - tol > x or max(p[0], q[0]) + tol < x
                    or min(p[1], q[1]) - tol > y or max(p[1], q[1]) + tol < y):
                continue

            cross = (q[0] - p[0]) * (y - p[1]) - (q[1] - p[1]) * (x - p[0])
            seg_len = math.hypot(q[0] - p[0], q[1] - p[1])
            if seg_len <= tol:
                dist = math.hypot(x - p[0], y - p[1])
            else:
                dist = abs(cross) / seg_len
            if dist <= tol:
                return True

        return False

    @staticmethod
    def _point_in_boundary(point, segments):
        """
        Even-odd ray casting against a set of boundary segments.

        Edge crossing alone misses one containment case: an island lying
        entirely inside another's outline without the borders touching.

        A point sitting exactly on the boundary is reported as outside. Two
        islands flush along a shared seam put their probe vertices on the
        other's outline, and the ray cast from such a point is parity noise
        (from a left-border point the ray crosses the whole island and reads
        "inside"). Touching is packing, not overlap; only strictly interior
        points count as containment.
        """
        if DistortionAnalyzer._point_on_boundary(point, segments):
            return False

        x, y = point
        crossings = 0

        for p, q in segments:
            if (p[1] > y) == (q[1] > y):
                continue
            x_hit = p[0] + (y - p[1]) * (q[0] - p[0]) / (q[1] - p[1])
            if x_hit > x:
                crossings += 1

        return (crossings % 2) == 1

    # Probe distance along the corner bisector, as a fraction of the shorter
    # adjacent edge. Small enough to stay inside even a very thin arm.
    _INTERIOR_PROBE_STEP = 1e-3

    # Cap on vertices tried when looking for an interior point: two passes over
    # the outline per vertex, so this bounds the cost on a pathological outline.
    _MAX_INTERIOR_PROBES = 64

    @staticmethod
    def _boundary_degrees(segments):
        """Maps quantized boundary vertices to (in_degree, out_degree)."""
        in_deg = {}
        out_deg = {}
        for start, end in segments:
            ks = (round(start[0], 8), round(start[1], 8))
            ke = (round(end[0], 8), round(end[1], 8))
            out_deg[ks] = out_deg.get(ks, 0) + 1
            in_deg[ke] = in_deg.get(ke, 0) + 1
        return in_deg, out_deg

    @classmethod
    def _is_admissible_boundary(cls, segments, uv_area):
        """True when an island has positive area and a closed boundary (>= 3 segs)."""
        if uv_area is None or not math.isfinite(uv_area) or uv_area <= 1e-9:
            return False
        if not segments or len(segments) < 3:
            return False
        in_deg, out_deg = cls._boundary_degrees(segments)
        for key in set(in_deg.keys()) | set(out_deg.keys()):
            if in_deg.get(key, 0) != out_deg.get(key, 0):
                return False
        return True

    @classmethod
    def _interior_point(cls, segments):
        """
        A point STRICTLY inside the outline, or None when none could be built.

        Only admissible degree-2 corners (in_deg == 1, out_deg == 1) are probed
        so open or self-touching corners never produce parity noise.
        """
        n = len(segments)
        if n < 3:
            return None

        in_deg, out_deg = cls._boundary_degrees(segments)
        predecessor = {}
        for start, end in segments:
            predecessor[end] = start

        for idx in range(min(n, cls._MAX_INTERIOR_PROBES)):
            cur = segments[idx][0]
            cur_key = (round(cur[0], 8), round(cur[1], 8))
            if in_deg.get(cur_key, 0) != 1 or out_deg.get(cur_key, 0) != 1:
                continue

            prev_pt = predecessor.get(cur, segments[idx - 1][0])
            next_pt = segments[idx][1]

            v1x, v1y = prev_pt[0] - cur[0], prev_pt[1] - cur[1]
            v2x, v2y = next_pt[0] - cur[0], next_pt[1] - cur[1]
            len1 = math.hypot(v1x, v1y)
            len2 = math.hypot(v2x, v2y)
            if len1 <= 1e-12 or len2 <= 1e-12:
                continue

            bx = v1x / len1 + v2x / len2
            by = v1y / len1 + v2y / len2
            blen = math.hypot(bx, by)
            if blen <= 1e-9:
                continue
            bx /= blen
            by /= blen

            step = max(min(len1, len2) * cls._INTERIOR_PROBE_STEP, 1e-9)
            for sign in (1.0, -1.0):
                probe = (cur[0] + sign * bx * step, cur[1] + sign * by * step)
                if cls._point_on_boundary(probe, segments):
                    continue
                if cls._point_in_boundary(probe, segments):
                    return probe

        return None

    @staticmethod
    def _point_within_bbox(point, record, tol=None):
        """True when the point is inside an island's UV box (cheap reject)."""
        if tol is None:
            tol = DistortionAnalyzer._BOUNDARY_EPSILON

        x, y = point
        return (
            record["bbox_min_u"] - tol <= x <= record["bbox_max_u"] + tol
            and record["bbox_min_v"] - tol <= y <= record["bbox_max_v"] + tol
        )

    @classmethod
    def _triangles_share_area(cls, tri_a, tri_b, min_area=1e-11):
        """Sutherland-Hodgman 2D intersection area check between two triangles."""
        ax0, ay0 = tri_b[0]
        ax1, ay1 = tri_b[1]
        ax2, ay2 = tri_b[2]
        signed = (ax1 - ax0) * (ay2 - ay0) - (ay1 - ay0) * (ax2 - ax0)
        if abs(signed) <= 1e-12:
            return False
        clip_tri = tri_b if signed > 0 else (tri_b[0], tri_b[2], tri_b[1])

        poly = list(tri_a)
        for i in range(3):
            if not poly:
                return False
            c0 = clip_tri[i]
            c1 = clip_tri[(i + 1) % 3]
            dx = c1[0] - c0[0]
            dy = c1[1] - c0[1]

            def _inside(p):
                return dx * (p[1] - c0[1]) - dy * (p[0] - c0[0]) >= -1e-12

            def _intersect(p1, p2):
                x1, y1 = p1
                x2, y2 = p2
                den = (x1 - x2) * dy - (y1 - y2) * dx
                if abs(den) <= 1e-15:
                    return p2
                t = ((x1 - c0[0]) * dy - (y1 - c0[1]) * dx) / den
                return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

            out = []
            prev = poly[-1]
            prev_in = _inside(prev)
            for cur in poly:
                cur_in = _inside(cur)
                if cur_in:
                    if not prev_in:
                        out.append(_intersect(prev, cur))
                    out.append(cur)
                elif prev_in:
                    out.append(_intersect(prev, cur))
                prev = cur
                prev_in = cur_in
            poly = out

        if len(poly) < 3:
            return False
        return cls._polygon_area_2d(poly) > min_area

    @classmethod
    def _island_tris_in_box(cls, mesh, uv_layer, faces, box, uv_flat, ranges, loop_count):
        min_u, min_v, max_u, max_v = box
        tol = 1e-6
        polygons = getattr(mesh, "polygons", [])
        tris = []
        for fidx in faces:
            if not (0 <= fidx < len(polygons)):
                continue
            if uv_flat is not None and ranges is not None:
                start = ranges[0][fidx]
                end = min(start + ranges[1][fidx], loop_count)
                pts = [
                    (float(uv_flat[i * 2]), float(uv_flat[i * 2 + 1]))
                    for i in range(start, end)
                ]
            else:
                start, end = polygon_loop_range(polygons[fidx])
                pts = []
                for i in range(start, min(end, loop_count)):
                    uv = loop_uv(uv_layer, i)
                    if uv is not None:
                        pts.append(uv)
            if len(pts) < 3:
                continue
            if not all(math.isfinite(u) and math.isfinite(v) for u, v in pts):
                continue
            fu0 = min(u for u, _ in pts)
            fu1 = max(u for u, _ in pts)
            fv0 = min(v for _, v in pts)
            fv1 = max(v for _, v in pts)
            if fu1 < min_u - tol or fu0 > max_u + tol or fv1 < min_v - tol or fv0 > max_v + tol:
                continue
            p0 = pts[0]
            for k in range(1, len(pts) - 1):
                tri = (p0, pts[k], pts[k + 1])
                tu0 = min(tri[0][0], tri[1][0], tri[2][0])
                tu1 = max(tri[0][0], tri[1][0], tri[2][0])
                tv0 = min(tri[0][1], tri[1][1], tri[2][1])
                tv1 = max(tri[0][1], tri[1][1], tri[2][1])
                if tu1 < min_u - tol or tu0 > max_u + tol or tv1 < min_v - tol or tv0 > max_v + tol:
                    continue
                tris.append((tri, (tu0, tv0, tu1, tv1)))
        return tris

    @classmethod
    def _islands_share_uv_area(cls, mesh, uv_layer, faces_a, faces_b, overlap_box,
                               uv_flat=None, ranges=None, loop_count=0):
        tris_a = cls._island_tris_in_box(
            mesh, uv_layer, faces_a, overlap_box, uv_flat, ranges, loop_count
        )
        if not tris_a:
            return False
        tris_b = cls._island_tris_in_box(
            mesh, uv_layer, faces_b, overlap_box, uv_flat, ranges, loop_count
        )
        if not tris_b:
            return False
        for tri_a, (au0, av0, au1, av1) in tris_a:
            for tri_b, (bu0, bv0, bu1, bv1) in tris_b:
                if au1 <= bu0 or bu1 <= au0 or av1 <= bv0 or bv1 <= av0:
                    continue
                if cls._triangles_share_area(tri_a, tri_b):
                    return True
        return False

    @classmethod
    def find_real_overlaps_detailed(cls, mesh, uv_layer, island_analysis, max_pairs=40000):
        """
        Island pairs whose UV geometry actually overlaps, with probe admissibility
        filtering and exact 2D area verification.

        Returns {"overlaps": list, "checked": int, "discarded": int, "gave_up": bool}.
        """
        candidates = cls.find_overlaps(island_analysis)
        if not candidates:
            return {"overlaps": [], "checked": 0, "discarded": 0, "gave_up": False}

        # A pathological layout can produce a huge candidate set; degrade to the
        # box result rather than freezing Blender.
        if len(candidates) > max_pairs:
            return {"overlaps": candidates, "checked": 0, "discarded": 0, "gave_up": True}

        islands = {r["id"]: r for r in (island_analysis.islands or [])}
        loop_count = len(getattr(mesh, "loops", []))
        face_count = len(getattr(mesh, "polygons", []))

        uv_flat = read_all_uvs(uv_layer, loop_count)
        ranges = bulk_loop_ranges(mesh, face_count)
        loop_edge = bulk_loop_attribute(mesh, "edge_index", loop_count)
        use_bulk = (
            uv_flat is not None and ranges is not None and loop_edge is not None
        )

        cache = {}

        def segments_for(island_id):
            if island_id not in cache:
                record = islands.get(island_id)
                faces = record.get("faces", []) if record else []
                if not record:
                    cache[island_id] = []
                elif use_bulk:
                    cache[island_id] = cls._island_boundary_segments_bulk(
                        faces, ranges, loop_edge, uv_flat, loop_count
                    )
                else:
                    cache[island_id] = cls._island_outline_segments(
                        mesh, uv_layer, faces, loop_count
                    )
            return cache[island_id]

        admissible_cache = {}

        def admissible_for(island_id):
            if island_id not in admissible_cache:
                record = islands.get(island_id)
                area = record.get("uv_area", 0.0) if record else 0.0
                admissible_cache[island_id] = cls._is_admissible_boundary(
                    segments_for(island_id), area
                )
            return admissible_cache[island_id]

        index_cache = {}

        def index_for(island_id):
            if island_id not in index_cache:
                index_cache[island_id] = cls.build_segment_index(
                    segments_for(island_id)
                )
            return index_cache[island_id]

        interior_cache = {}

        def interior_for(island_id):
            if island_id not in interior_cache:
                interior_cache[island_id] = cls._interior_point(
                    segments_for(island_id)
                )
            return interior_cache[island_id]

        real = []
        discarded = 0
        for id_a, id_b in candidates:
            rec_a = islands.get(id_a)
            rec_b = islands.get(id_b)

            if not rec_a or not rec_b:
                discarded += 1
                continue

            seg_a = segments_for(id_a)
            seg_b = segments_for(id_b)

            if not (admissible_for(id_a) and admissible_for(id_b)):
                discarded += 1
                continue

            overlap_min_u = max(rec_a["bbox_min_u"], rec_b["bbox_min_u"])
            overlap_max_u = min(rec_a["bbox_max_u"], rec_b["bbox_max_u"])
            overlap_min_v = max(rec_a["bbox_min_v"], rec_b["bbox_min_v"])
            overlap_max_v = min(rec_a["bbox_max_v"], rec_b["bbox_max_v"])
            overlap_box = (overlap_min_u, overlap_min_v, overlap_max_u, overlap_max_v)

            trimmed_a = [
                (p, q) for p, q in seg_a
                if not (
                    (p[0] if p[0] < q[0] else q[0]) > overlap_max_u
                    or (q[0] if p[0] < q[0] else p[0]) < overlap_min_u
                    or (p[1] if p[1] < q[1] else q[1]) > overlap_max_v
                    or (q[1] if p[1] < q[1] else p[1]) < overlap_min_v
                )
            ]

            triggered = False
            if trimmed_a and cls._segment_sets_cross(
                trimmed_a, seg_b, index_for(id_b)
            ):
                triggered = True
            else:
                point_a = interior_for(id_a)
                point_b = interior_for(id_b)
                if point_a is None and point_b is None:
                    discarded += 1
                    continue

                if (point_a is not None
                        and cls._point_within_bbox(point_a, rec_b)
                        and cls._point_in_boundary(point_a, seg_b)):
                    triggered = True
                elif (point_b is not None
                        and cls._point_within_bbox(point_b, rec_a)
                        and cls._point_in_boundary(point_b, seg_a)):
                    triggered = True

            if triggered:
                if cls._islands_share_uv_area(
                    mesh, uv_layer,
                    rec_a.get("faces", ()), rec_b.get("faces", ()),
                    overlap_box, uv_flat=uv_flat, ranges=ranges, loop_count=loop_count,
                ):
                    real.append((id_a, id_b))
                else:
                    discarded += 1

        return {
            "overlaps": real,
            "checked": len(candidates),
            "discarded": discarded,
            "gave_up": False,
        }

    @classmethod
    def find_real_overlaps(cls, mesh, uv_layer, island_analysis, max_pairs=40000):
        """
        Island pairs whose UV geometry actually crosses or overlaps in area.

        Returns (overlapping_pairs, checked_pairs, gave_up).
        """
        detail = cls.find_real_overlaps_detailed(
            mesh, uv_layer, island_analysis, max_pairs=max_pairs
        )
        return detail["overlaps"], detail["checked"], detail["gave_up"]

    @staticmethod
    def find_overlaps(island_analysis, tolerance=1e-6):
        """
        Counts island bounding-box overlaps.

        A bounding-box test cannot prove two islands overlap (their boxes may
        intersect while the shells do not), so this is reported as a suspicion,
        not a verdict. It is fast and catches the failures that matter: a packer
        that silently gave up and stacked shells on top of each other.
        """
        islands = getattr(island_analysis, "islands", []) or []
        pairs = []

        boxes = [
            (
                r["id"],
                r["bbox_min_u"], r["bbox_max_u"],
                r["bbox_min_v"], r["bbox_max_v"],
            )
            for r in islands
            if r.get("uv_area", 0.0) > 1e-9
        ]

        for i in range(len(boxes)):
            id_a, min_ua, max_ua, min_va, max_va = boxes[i]
            for j in range(i + 1, len(boxes)):
                id_b, min_ub, max_ub, min_vb, max_vb = boxes[j]

                if (min_ua < max_ub - tolerance and min_ub < max_ua - tolerance
                        and min_va < max_vb - tolerance and min_vb < max_va - tolerance):
                    pairs.append((id_a, id_b))

        return pairs
