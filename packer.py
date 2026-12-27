# pylint: disable=invalid-name
"""
Intelligent UV Mapping — BITMASK CONCAVE UV PACKER

Pure-Python + NumPy uint64 bit-packed scanline raster packer with:
- conservative sub-cell triangle rasterization (native concave hole-filling),
- separable 1D numpy.maximum margin dilation,
- pinned-island canvas pre-marking,
- multi-angle candidate evaluation from orientation.candidate_pack_angles,
- preserve_scale=False binary-search uniform scaling / preserve_scale=True strict check,
- continuous post-placement overlap verification and micro-nudge.
"""

from dataclasses import dataclass, field
import math
import time

try:
    import numpy as np
except Exception:  # pragma: no cover - numpy ships with Blender
    np = None

from .distortion import DistortionAnalyzer
from .orientation import candidate_pack_angles
from .utils import (
    bulk_loop_ranges,
    loop_uv,
    polygon_loop_range,
    read_all_uvs,
    set_loop_uv,
    write_all_uvs,
)


@dataclass
class PackResult:
    """Result of bitmask UV island packing."""

    ok: bool = False
    packed_islands: int = 0
    coverage: float = 0.0
    efficiency: float = 0.0
    time_ms: float = 0.0
    engine: str = "BITMASK"
    warnings: list = field(default_factory=list)


def _polygon_signed_area_2d(pts):
    area2 = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area2 += x0 * y1 - x1 * y0
    return 0.5 * area2


def compute_island_concavity(uv_points_per_face):
    """
    Ratio `area_uv / aabb_area` in [0.0, 1.0].

    Values near 1.0 indicate a near-rectangular island; values < 0.65 indicate
    a concave or L/C-shaped island that benefits from multi-angle placement
    and hole-filling.
    """
    if not uv_points_per_face:
        return 1.0

    total_area = 0.0
    min_u = min_v = float("inf")
    max_u = max_v = -float("inf")
    valid_pts = False

    for poly_pts in uv_points_per_face:
        if not poly_pts or len(poly_pts) < 3:
            continue
        clean = []
        for u, v in poly_pts:
            fu, fv = float(u), float(v)
            if not (math.isfinite(fu) and math.isfinite(fv)):
                clean = []
                break
            clean.append((fu, fv))
            min_u = min(min_u, fu)
            max_u = max(max_u, fu)
            min_v = min(min_v, fv)
            max_v = max(max_v, fv)
            valid_pts = True
        if len(clean) >= 3:
            total_area += abs(_polygon_signed_area_2d(clean))

    if not valid_pts:
        return 1.0

    aabb_area = max(0.0, max_u - min_u) * max(0.0, max_v - min_v)
    if aabb_area <= 1e-12:
        return 1.0

    return max(0.0, min(1.0, total_area / aabb_area))


def _dilate_mask_separable(mask_bool, radius):
    """
    Separable 1D numpy.maximum dilation of `mask_bool` by `radius` cells.
    Returns a dilated bool array of shape `(H + 2*radius, W + 2*radius)`.
    """
    h, w = mask_bool.shape
    if radius <= 0:
        return mask_bool.copy()

    pad_h = h + 2 * radius
    pad_w = w + 2 * radius
    padded = np.zeros((pad_h, pad_w), dtype=np.uint8)
    padded[radius:radius + h, radius:radius + w] = mask_bool.astype(np.uint8)

    horiz = padded.copy()
    for d in range(1, radius + 1):
        np.maximum(horiz[:, d:], padded[:, :-d], out=horiz[:, d:])
        np.maximum(horiz[:, :-d], padded[:, d:], out=horiz[:, :-d])

    vert = horiz.copy()
    for d in range(1, radius + 1):
        np.maximum(vert[d:, :], horiz[:-d, :], out=vert[d:, :])
        np.maximum(vert[:-d, :], horiz[d:, :], out=vert[:-d, :])

    return vert.astype(bool)


def _pack_rows_u64(mask_bool):
    """Packs a `(H, W)` bool mask into `(H, words)` uint64 (LSB-first per row)."""
    h, w = mask_bool.shape
    words = max(1, (w + 63) // 64)
    padded_w = words * 64
    if padded_w != w:
        buf = np.zeros((h, padded_w), dtype=np.uint8)
        buf[:, :w] = mask_bool
    else:
        buf = mask_bool.astype(np.uint8, copy=False)
    packed_u8 = np.packbits(buf, axis=1, bitorder="little")
    return np.ascontiguousarray(packed_u8.view(np.uint64))


def _shift_mask_u64(m_u64, bit_shift):
    """Shifts `(H, words)` uint64 mask right by `bit_shift` in [0, 63]."""
    h, words = m_u64.shape
    if bit_shift == 0:
        return m_u64
    out = np.zeros((h, words + 1), dtype=np.uint64)
    s = np.uint64(bit_shift)
    inv = np.uint64(64 - bit_shift)
    out[:, :words] |= m_u64 << s
    out[:, 1:] |= m_u64 >> inv
    return out


def _rasterize_triangles_conservative(tris, cell_size):
    """
    Conservatively rasterizes 2D UV triangles (shifted to island min=(0,0))
    onto a local boolean grid with cell pitch `cell_size`.

    Every triangle marks at least its clipped sub-cell / edge-touched cells so
    tiny islands (< 1/G) occupy >= 1x1 bit while concave holes remain 0.
    Returns `(mask_bool, min_u, min_v)` where `(0, 0)` of the mask corresponds
    to `(min_u, min_v)` in UV space.
    """
    if not tris:
        return np.ones((1, 1), dtype=bool), 0.0, 0.0

    min_u = min(min(t[0][0], t[1][0], t[2][0]) for t in tris)
    max_u = max(max(t[0][0], t[1][0], t[2][0]) for t in tris)
    min_v = min(min(t[0][1], t[1][1], t[2][1]) for t in tris)
    max_v = max(max(t[0][1], t[1][1], t[2][1]) for t in tris)

    lw = max(1, int(math.ceil((max_u - min_u) / cell_size)))
    lh = max(1, int(math.ceil((max_v - min_v) / cell_size)))

    # Clamp extreme pathological islands to prevent OOM
    if lw > 2048 or lh > 2048:
        lw = min(lw, 2048)
        lh = min(lh, 2048)

    grid = np.zeros((lh, lw), dtype=bool)
    inv_cell = 1.0 / cell_size

    for (x0, y0), (x1, y1), (x2, y2) in tris:
        cx0 = (x0 - min_u) * inv_cell
        cy0 = (y0 - min_v) * inv_cell
        cx1 = (x1 - min_u) * inv_cell
        cy1 = (y1 - min_v) * inv_cell
        cx2 = (x2 - min_u) * inv_cell
        cy2 = (y2 - min_v) * inv_cell

        tx0 = max(0, min(lw - 1, int(math.floor(min(cx0, cx1, cx2)))))
        tx1 = max(0, min(lw - 1, int(math.floor(max(cx0, cx1, cx2)))))
        ty0 = max(0, min(lh - 1, int(math.floor(min(cy0, cy1, cy2)))))
        ty1 = max(0, min(lh - 1, int(math.floor(max(cy0, cy1, cy2)))))

        if tx1 - tx0 <= 1 or ty1 - ty0 <= 1:
            grid[ty0:ty1 + 1, tx0:tx1 + 1] = True
            continue

        # Ensure CCW orientation for half-plane tests
        signed = (cx1 - cx0) * (cy2 - cy0) - (cy1 - cy0) * (cx2 - cx0)
        if abs(signed) <= 1e-12:
            # Degenerate collinear sliver: rasterize diagonal bounding cells conservatively
            steps = max(abs(tx1 - tx0), abs(ty1 - ty0), 1)
            ts = np.linspace(0.0, 1.0, steps * 2 + 1)
            # Mark along all 3 edges
            for (ax, ay), (bx, by) in (
                ((cx0, cy0), (cx1, cy1)),
                ((cx1, cy1), (cx2, cy2)),
                ((cx2, cy2), (cx0, cy0)),
            ):
                px = np.clip(np.floor(ax + ts * (bx - ax)).astype(np.int64), 0, lw - 1)
                py = np.clip(np.floor(ay + ts * (by - ay)).astype(np.int64), 0, lh - 1)
                grid[py, px] = True
            continue

        if signed < 0.0:
            cx1, cy1, cx2, cy2 = cx2, cy2, cx1, cy1

        xs = np.arange(tx0, tx1 + 1, dtype=np.float64)[None, :] + 0.5
        ys = np.arange(ty0, ty1 + 1, dtype=np.float64)[:, None] + 0.5

        inside = np.ones((ty1 - ty0 + 1, tx1 - tx0 + 1), dtype=bool)
        for (ax, ay), (bx, by) in (
            ((cx0, cy0), (cx1, cy1)),
            ((cx1, cy1), (cx2, cy2)),
            ((cx2, cy2), (cx0, cy0)),
        ):
            dx = bx - ax
            dy = by - ay
            margin_half = 0.5 * (abs(dx) + abs(dy)) + 1e-9
            val = dx * (ys - ay) - dy * (xs - ax) + margin_half
            inside &= (val >= 0.0)

        grid[ty0:ty1 + 1, tx0:tx1 + 1] |= inside

    if not np.any(grid):
        grid[0, 0] = True

    return grid, min_u, min_v


def _select_solid_anchors(mask_bool, max_anchors=5):
    """Picks up to `max_anchors` spread-out True coordinates `(ay, ax)` in `mask_bool`."""
    ys, xs = np.nonzero(mask_bool)
    n = len(ys)
    if n == 0:
        return [(0, 0)]
    if n <= max_anchors:
        return [(int(ys[i]), int(xs[i])) for i in range(n)]

    idxs = [0, n // 4, n // 2, (3 * n) // 4, n - 1]
    seen = set()
    anchors = []
    for idx in idxs:
        pt = (int(ys[idx]), int(xs[idx]))
        if pt not in seen:
            seen.add(pt)
            anchors.append(pt)
    return anchors


def _rotate_points_centered(pts, angle, cx, cy):
    if abs(angle) <= 1e-12:
        return list(pts)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    return [
        (
            cx + (u - cx) * cos_a - (v - cy) * sin_a,
            cy + (u - cx) * sin_a + (v - cy) * cos_a,
        )
        for u, v in pts
    ]


def _extract_island_geometry(mesh, uv_layer, island_records, uv_flat, ranges):
    """
    Collects per-island loop indices, UV coordinates, face polygons, triangles,
    area, concavity, and pinned status.
    """
    polygons = getattr(mesh, "polygons", ())
    loop_count = len(getattr(mesh, "loops", ()))
    data = getattr(uv_layer, "data", None)

    extracted = []
    for rec in island_records:
        faces = rec.get("faces") or ()
        if not faces:
            continue

        island_loops = []
        island_pts = []
        poly_pts_list = []
        tris = []
        is_pinned = False

        for fidx in faces:
            if not (0 <= fidx < len(polygons)):
                continue
            if uv_flat is not None and ranges is not None:
                start = int(ranges[0][fidx])
                end = min(start + int(ranges[1][fidx]), loop_count)
                pts = [
                    (float(uv_flat[i * 2]), float(uv_flat[i * 2 + 1]))
                    for i in range(start, end)
                ]
                f_loops = list(range(start, end))
            else:
                start, end = polygon_loop_range(polygons[fidx])
                pts = []
                f_loops = []
                for i in range(start, min(end, loop_count)):
                    uv = loop_uv(uv_layer, i)
                    if uv is not None:
                        pts.append(uv)
                        f_loops.append(i)

            if len(pts) < 3 or not all(math.isfinite(u) and math.isfinite(v) for u, v in pts):
                continue

            if not is_pinned and data is not None:
                for li in f_loops:
                    if li < len(data) and bool(getattr(data[li], "pin_uv", False)):
                        is_pinned = True
                        break

            island_loops.extend(f_loops)
            island_pts.extend(pts)
            poly_pts_list.append(pts)

            p0 = pts[0]
            for k in range(1, len(pts) - 1):
                tris.append((p0, pts[k], pts[k + 1]))

        if not island_pts or not tris:
            continue

        min_u = min(p[0] for p in island_pts)
        max_u = max(p[0] for p in island_pts)
        min_v = min(p[1] for p in island_pts)
        max_v = max(p[1] for p in island_pts)
        cx = 0.5 * (min_u + max_u)
        cy = 0.5 * (min_v + max_v)
        uv_area = sum(abs(_polygon_signed_area_2d(p)) for p in poly_pts_list)
        concavity = compute_island_concavity(poly_pts_list)

        extracted.append({
            "id": rec.get("id", len(extracted)),
            "faces": list(faces),
            "loops": island_loops,
            "pts": island_pts,
            "poly_pts": poly_pts_list,
            "tris": tris,
            "centroid": (cx, cy),
            "bbox": (min_u, min_v, max_u, max_v),
            "max_dim": max(max_u - min_u, max_v - min_v),
            "uv_area": uv_area,
            "concavity": concavity,
            "pinned": is_pinned,
        })

    return extracted


def _stamp_canvas(canvas_bool, canvas_u64, mask_bool, ox, oy):
    """ORs `mask_bool` into both `canvas_bool` and `canvas_u64` at `(ox, oy)`."""
    mh, mw = mask_bool.shape
    canvas_bool[oy:oy + mh, ox:ox + mw] |= mask_bool
    m_u64 = _pack_rows_u64(mask_bool)
    wx = ox // 64
    bit_shift = ox % 64
    shifted = _shift_mask_u64(m_u64, bit_shift)
    span_words = shifted.shape[1]
    avail_words = canvas_u64.shape[1] - wx
    use_words = min(span_words, avail_words)
    canvas_u64[oy:oy + mh, wx:wx + use_words] |= shifted[:, :use_words]


def _find_best_placement(canvas_bool, canvas_u64, gw, gh, mask_bool,
                         used_w, used_h):
    """
    Finds the best collision-free `(ox, oy)` for `mask_bool` inside `(gw, gh)`.

    Uses anchor early-rejection (zero false negatives), exact frontier search
    bounds (`<= used_w, <= used_h`), an O(N) argmin fast-path before sorting,
    and uint64 scanline collision checks. Returns `(score, ox, oy)` or `None`.
    """
    mh, mw = mask_bool.shape
    if mh > gh or mw > gw:
        return None

    h_out = gh - mh + 1
    w_out = gw - mw + 1

    # Exact mathematical bound: since cells outside [0..used_w, 0..used_h] are
    # completely empty, any placement beyond (used_w, used_h) is strictly worse
    # than placing flush at used_w or used_h.
    h_search = min(h_out, used_h + 1)
    w_search = min(w_out, used_w + 1)

    anchors = _select_solid_anchors(mask_bool, max_anchors=5)
    ay0, ax0 = anchors[0]
    valid = ~canvas_bool[ay0:ay0 + h_search, ax0:ax0 + w_search]
    for ay, ax in anchors[1:]:
        valid &= ~canvas_bool[ay:ay + h_search, ax:ax + w_search]
        if not np.any(valid):
            return None

    ys, xs = np.nonzero(valid)
    if len(ys) == 0:
        return None

    new_w = np.maximum(used_w, xs + mw)
    new_h = np.maximum(used_h, ys + mh)
    scores = (
        np.maximum(new_w, new_h).astype(np.float64)
        + 0.25 * (new_w + new_h)
        + 0.05 * (ys.astype(np.float64) / float(gh) + xs.astype(np.float64) / float(gw))
    )

    m_u64 = _pack_rows_u64(mask_bool)
    shift_cache = {}
    canvas_words = canvas_u64.shape[1]

    def _collides(ox, oy):
        wx = ox // 64
        bit_shift = ox % 64
        shifted = shift_cache.get(bit_shift)
        if shifted is None:
            shifted = _shift_mask_u64(m_u64, bit_shift)
            shift_cache[bit_shift] = shifted
        use_words = min(shifted.shape[1], canvas_words - wx)
        return bool(np.any(canvas_u64[oy:oy + mh, wx:wx + use_words] & shifted[:, :use_words]))

    # Fast-path: test the lowest-score candidates via argmin before sorting all
    # surviving cells. When empty space is abundant this succeeds in 1 probe.
    work_scores = scores
    n_candidates = len(scores)
    fast_probes = min(8, n_candidates)
    for _ in range(fast_probes):
        idx = int(np.argmin(work_scores))
        sc = float(work_scores[idx])
        if not math.isfinite(sc):
            return None
        ox = int(xs[idx])
        oy = int(ys[idx])
        if not _collides(ox, oy):
            return sc, ox, oy
        if work_scores is scores:
            work_scores = scores.copy()
        work_scores[idx] = np.inf

    if n_candidates <= fast_probes:
        return None

    finite_mask = np.isfinite(work_scores)
    if not np.any(finite_mask):
        return None
    rem_indices = np.flatnonzero(finite_mask)
    order = rem_indices[np.argsort(work_scores[rem_indices], kind="mergesort")]

    for idx in order:
        ox = int(xs[idx])
        oy = int(ys[idx])
        if not _collides(ox, oy):
            return float(work_scores[idx]), ox, oy

    return None


def _pack_pass(
    items_ordered,
    pinned_items,
    gw,
    gh,
    cell_size,
    box_u0,
    box_v0,
    r_margin,
    rotation_mode,
    scale_factor,
    mask_cache,
    deadline=None,
):
    """
    Runs a single greedy bitmask placement pass at uniform `scale_factor`.
    Returns `(ok, placements, used_w, used_h)` where `placements` maps
    `item["id"] -> (angle, dx, dy, scale_factor)`.
    """
    words = max(1, (gw + 63) // 64)
    canvas_bool = np.zeros((gh, gw), dtype=bool)
    canvas_u64 = np.zeros((gh, words), dtype=np.uint64)

    used_w = 0
    used_h = 0

    # Pre-mark pinned islands at their exact existing UV coordinates.
    for pitem in pinned_items:
        pmask_raw, pmin_u, pmin_v = _rasterize_triangles_conservative(
            pitem["tris"], cell_size
        )
        pmask = _dilate_mask_separable(pmask_raw, r_margin) if r_margin > 0 else pmask_raw
        ox = int(math.floor((pmin_u - box_u0) / cell_size)) - r_margin
        oy = int(math.floor((pmin_v - box_v0) / cell_size)) - r_margin
        mh, mw = pmask.shape

        # Clip pinned mask to [0, gw) x [0, gh)
        sx0 = max(0, -ox)
        sy0 = max(0, -oy)
        dx0 = max(0, ox)
        dy0 = max(0, oy)
        sx1 = min(mw, gw - ox)
        sy1 = min(mh, gh - oy)
        if sx1 > sx0 and sy1 > sy0:
            sub = pmask[sy0:sy1, sx0:sx1]
            _stamp_canvas(canvas_bool, canvas_u64, sub, dx0, dy0)
            used_w = max(used_w, dx0 + sub.shape[1])
            used_h = max(used_h, dy0 + sub.shape[0])

    placements = {}
    n_items = len(items_ordered)
    for idx_item, item in enumerate(items_ordered):
        iid = item["id"]
        cx, cy = item["centroid"]
        angles = item["candidate_angles"]

        # Respect time budget inside greedy placement: always test the primary
        # angle, and drop extra rotations when budget is exhausted or batch is huge.
        if n_items > 500 and len(angles) > 4:
            angles = angles[:4]
        if deadline is not None and time.perf_counter() >= deadline and len(angles) > 1:
            angles = angles[:1]

        best_choice = None
        for ang_idx, ang in enumerate(angles):
            if ang_idx > 0 and deadline is not None and time.perf_counter() >= deadline:
                break
            cache_key = (iid, round(ang, 6), round(scale_factor, 8))
            cached = mask_cache.get(cache_key)
            if cached is None:
                cos_a = math.cos(ang)
                sin_a = math.sin(ang)
                scaled_tris = []
                for tri in item["tris"]:
                    rot_tri = []
                    for pu, pv in tri:
                        rx = (pu - cx) * cos_a - (pv - cy) * sin_a
                        ry = (pu - cx) * sin_a + (pv - cy) * cos_a
                        rot_tri.append((cx + rx * scale_factor, cy + ry * scale_factor))
                    scaled_tris.append(tuple(rot_tri))

                raw_mask, min_u, min_v = _rasterize_triangles_conservative(
                    scaled_tris, cell_size
                )
                dil_mask = (
                    _dilate_mask_separable(raw_mask, r_margin)
                    if r_margin > 0 else raw_mask
                )
                cached = (dil_mask, min_u, min_v)
                mask_cache[cache_key] = cached

            dil_mask, min_u, min_v = cached
            found = _find_best_placement(
                canvas_bool, canvas_u64, gw, gh, dil_mask, used_w, used_h
            )
            if found is None:
                continue
            score, ox, oy = found
            if best_choice is None or score < best_choice[0]:
                best_choice = (score, ang, ox, oy, dil_mask, min_u, min_v)

        if best_choice is None:
            return False, placements, used_w, used_h

        _score, ang, ox, oy, dil_mask, min_u, min_v = best_choice
        _stamp_canvas(canvas_bool, canvas_u64, dil_mask, ox, oy)
        used_w = max(used_w, ox + dil_mask.shape[1])
        used_h = max(used_h, oy + dil_mask.shape[0])

        # Target UV position of `min_u, min_v` (raw mask corner sits at ox+r_margin)
        target_min_u = box_u0 + (ox + r_margin) * cell_size
        target_min_v = box_v0 + (oy + r_margin) * cell_size
        placements[iid] = (ang, target_min_u - min_u, target_min_v - min_v, scale_factor)

    return True, placements, used_w, used_h


def _apply_placements(mesh, uv_layer, unpinned_items, placements, box):
    """Writes placed island UVs back to `uv_layer`, clamping to `box`."""
    box_u0, box_v0, box_u1, box_v1 = box
    loop_count = len(getattr(mesh, "loops", ()))
    uv_flat = read_all_uvs(uv_layer, loop_count)
    use_bulk = uv_flat is not None

    for item in unpinned_items:
        p = placements.get(item["id"])
        if p is None:
            continue
        ang, du, dv, sc = p
        cx, cy = item["centroid"]
        cos_a = math.cos(ang)
        sin_a = math.sin(ang)

        new_pts = []
        for pu, pv in item["pts"]:
            rx = (pu - cx) * cos_a - (pv - cy) * sin_a
            ry = (pu - cx) * sin_a + (pv - cy) * cos_a
            nu = cx + rx * sc + du
            nv = cy + ry * sc + dv
            new_pts.append((nu, nv))

        # Safety clamp shift if discretization overshot box by sub-cell amount
        min_u = min(pt[0] for pt in new_pts)
        max_u = max(pt[0] for pt in new_pts)
        min_v = min(pt[1] for pt in new_pts)
        max_v = max(pt[1] for pt in new_pts)

        shift_u = 0.0
        shift_v = 0.0
        if min_u < box_u0:
            shift_u += box_u0 - min_u
        elif max_u > box_u1:
            shift_u -= max_u - box_u1
        if min_v < box_v0:
            shift_v += box_v0 - min_v
        elif max_v > box_v1:
            shift_v -= max_v - box_v1

        for li, (nu, nv) in zip(item["loops"], new_pts):
            fu = nu + shift_u
            fv = nv + shift_v
            if use_bulk:
                uv_flat[li * 2] = fu
                uv_flat[li * 2 + 1] = fv
            else:
                set_loop_uv(uv_layer, li, fu, fv)

    if use_bulk:
        write_all_uvs(uv_layer, uv_flat)


def _nudge_overlaps(mesh, uv_layer, island_records, unpinned_ids, box, cell_size):
    """
    Continuous post-placement verification using DistortionAnalyzer; if any pair
    touches/overlaps (e.g. margin_uv == 0), micro-nudges the smaller island
    inside `box` until zero real overlaps remain.
    """
    box_u0, box_v0, box_u1, box_v1 = box

    class _DummyAnalysis:
        pass

    for _attempt in range(8):
        # Rebuild fresh bbox stats for island_records
        loop_count = len(getattr(mesh, "loops", ()))
        polygons = getattr(mesh, "polygons", ())
        uv_flat = read_all_uvs(uv_layer, loop_count)
        ranges = bulk_loop_ranges(mesh, len(polygons))

        rec_by_id = {}
        loops_by_id = {}
        pts_by_id = {}
        for rec in island_records:
            iid = rec["id"]
            pts = []
            loops_list = []
            for fidx in rec.get("faces", ()):
                if not (0 <= fidx < len(polygons)):
                    continue
                if uv_flat is not None and ranges is not None:
                    s = int(ranges[0][fidx])
                    e = min(s + int(ranges[1][fidx]), loop_count)
                    for li in range(s, e):
                        pts.append((float(uv_flat[li * 2]), float(uv_flat[li * 2 + 1])))
                        loops_list.append(li)
                else:
                    s, e = polygon_loop_range(polygons[fidx])
                    for li in range(s, min(e, loop_count)):
                        uv = loop_uv(uv_layer, li)
                        if uv is not None:
                            pts.append(uv)
                            loops_list.append(li)
            if pts:
                rec["bbox_min_u"] = min(p[0] for p in pts)
                rec["bbox_max_u"] = max(p[0] for p in pts)
                rec["bbox_min_v"] = min(p[1] for p in pts)
                rec["bbox_max_v"] = max(p[1] for p in pts)
                loops_by_id[iid] = loops_list
                pts_by_id[iid] = pts
            rec_by_id[iid] = rec

        dummy = _DummyAnalysis()
        dummy.islands = island_records
        detail = DistortionAnalyzer.find_real_overlaps_detailed(mesh, uv_layer, dummy)
        overlaps = detail.get("overlaps") or []
        if not overlaps:
            return 0

        moved = False
        for id_a, id_b in overlaps:
            ra = rec_by_id.get(id_a)
            rb = rec_by_id.get(id_b)
            if ra is None or rb is None:
                continue
            # Prefer nudging an unpinned smaller island
            if id_b in unpinned_ids:
                target, target_id, other = rb, id_b, ra
            elif id_a in unpinned_ids:
                target, target_id, other = ra, id_a, rb
            else:
                continue
            if target_id not in pts_by_id:
                continue

            tcx = 0.5 * (target["bbox_min_u"] + target["bbox_max_u"])
            tcy = 0.5 * (target["bbox_min_v"] + target["bbox_max_v"])
            ocx = 0.5 * (other["bbox_min_u"] + other["bbox_max_u"])
            ocy = 0.5 * (other["bbox_min_v"] + other["bbox_max_v"])
            vx = tcx - ocx
            vy = tcy - ocy
            vlen = math.hypot(vx, vy)
            if vlen <= 1e-9:
                vx, vy = 1.0, 0.0
            else:
                vx /= vlen
                vy /= vlen

            step = max(cell_size, 1e-4)
            du = vx * step
            dv = vy * step
            # Keep within box
            if target["bbox_min_u"] + du < box_u0:
                du = box_u0 - target["bbox_min_u"]
            elif target["bbox_max_u"] + du > box_u1:
                du = box_u1 - target["bbox_max_u"]
            if target["bbox_min_v"] + dv < box_v0:
                dv = box_v0 - target["bbox_min_v"]
            elif target["bbox_max_v"] + dv > box_v1:
                dv = box_v1 - target["bbox_max_v"]

            if abs(du) > 1e-9 or abs(dv) > 1e-9:
                for li, (pu, pv) in zip(loops_by_id[target_id], pts_by_id[target_id]):
                    set_loop_uv(uv_layer, li, pu + du, pv + dv)
                moved = True

        if not moved:
            return len(overlaps)

    return 0


def bitmask_pack_islands(
    mesh,
    uv_layer,
    island_records,
    margin_uv=0.01,
    rotation_mode="ANY",
    respect_pinned_uvs=True,
    grid_size=512,
    box=(0.0, 0.0, 1.0, 1.0),
    time_budget_s=1.0,
    preserve_scale=True,
    target_fill=0.78,
):
    """
    Packs UV islands into `box = (u0, v0, u1, v1)` using uint64 bit-packed
    NumPy scanlines, conservative sub-cell rasterization, and separable 1D
    margin dilation.
    """
    t_start = time.perf_counter()
    result = PackResult(engine="BITMASK")

    if np is None:
        result.warnings.append("NumPy is unavailable for bitmask packing.")
        return result

    if mesh is None or uv_layer is None or not island_records:
        result.ok = True
        result.time_ms = (time.perf_counter() - t_start) * 1000.0
        return result

    box_u0, box_v0, box_u1, box_v1 = (float(x) for x in box)
    bw = box_u1 - box_u0
    bh = box_v1 - box_v0
    if bw <= 1e-9 or bh <= 1e-9:
        result.warnings.append("Invalid target packing rectangle.")
        return result

    try:
        req_grid = int(grid_size)
    except (TypeError, ValueError):
        req_grid = 512
    if req_grid not in (256, 512, 1024):
        req_grid = 512
    if len(island_records) > 1000:
        req_grid = 256

    max_dim = max(bw, bh)
    cell_size = max_dim / float(req_grid)
    gw = max(1, min(req_grid, int(math.ceil(bw / cell_size))))
    gh = max(1, min(req_grid, int(math.ceil(bh / cell_size))))

    margin_uv = max(0.0, float(margin_uv or 0.0))
    r_margin = int(math.ceil(margin_uv * float(req_grid) / (2.0 * max_dim))) if margin_uv > 0.0 else 0

    loop_count = len(getattr(mesh, "loops", ()))
    polygons = getattr(mesh, "polygons", ())
    uv_flat = read_all_uvs(uv_layer, loop_count)
    ranges = bulk_loop_ranges(mesh, len(polygons))

    extracted = _extract_island_geometry(
        mesh, uv_layer, island_records, uv_flat, ranges
    )
    if not extracted:
        result.ok = True
        result.time_ms = (time.perf_counter() - t_start) * 1000.0
        return result

    rot_mode = str(rotation_mode or "ANY").upper()
    if rot_mode not in ("ANY", "CARDINAL", "AXIS_ALIGNED", "NONE"):
        rot_mode = "ANY"

    pinned_items = []
    unpinned_items = []
    for item in extracted:
        if respect_pinned_uvs and item["pinned"]:
            pinned_items.append(item)
        else:
            item["candidate_angles"] = candidate_pack_angles(
                item["pts"], rotation_mode=rot_mode, concavity=item["concavity"]
            )
            unpinned_items.append(item)

    if not unpinned_items:
        result.ok = True
        result.packed_islands = len(pinned_items)
        result.time_ms = (time.perf_counter() - t_start) * 1000.0
        return result

    primary_order = sorted(
        unpinned_items,
        key=lambda it: (-it["uv_area"], -it["max_dim"], it["concavity"]),
    )

    budget = max(0.0, float(time_budget_s or 0.0))
    deadline = (t_start + budget) if budget > 0.0 else None

    mask_cache = {}
    best_placements = None
    best_used_w = gw
    best_used_h = gh
    best_scale = 1.0

    if preserve_scale:
        ok, placements, used_w, used_h = _pack_pass(
            primary_order, pinned_items, gw, gh, cell_size,
            box_u0, box_v0, r_margin, rot_mode, 1.0, mask_cache,
            deadline=deadline,
        )
        if not ok:
            result.ok = False
            result.packed_islands = len(placements) + len(pinned_items)
            result.warnings.append(
                f"Islands exceed box capacity at preserved scale "
                f"({len(placements)}/{len(unpinned_items)} placed)."
            )
            result.time_ms = (time.perf_counter() - t_start) * 1000.0
            return result
        best_placements = placements
        best_used_w = used_w
        best_used_h = used_h
        best_scale = 1.0
    else:
        sum_uv_area = sum(it["uv_area"] for it in unpinned_items)
        pinned_area = sum(it["uv_area"] for it in pinned_items)
        box_area = bw * bh
        free_area = max(1e-9, box_area - pinned_area) if pinned_items else box_area
        target_fill_clamped = max(0.05, min(0.98, float(target_fill or 0.78)))

        s0 = math.sqrt((target_fill_clamped * free_area) / max(sum_uv_area, 1e-12))
        if not math.isfinite(s0) or s0 <= 1e-6:
            s0 = 1.0

        # Cap s0 so the largest single island doesn't exceed box dimensions
        usable_w = max(cell_size, bw - 2.0 * r_margin * cell_size)
        usable_h = max(cell_size, bh - 2.0 * r_margin * cell_size)
        max_island_dim = max((it["max_dim"] for it in unpinned_items), default=1.0)
        if max_island_dim > 1e-9:
            s0 = min(s0, min(usable_w, usable_h) / max_island_dim * 1.35)

        s_low = None
        s_high = None
        s_cur = s0

        for step in range(6):
            if step > 0 and best_placements is not None and deadline is not None and time.perf_counter() >= deadline:
                break
            ok, placements, used_w, used_h = _pack_pass(
                primary_order, pinned_items, gw, gh, cell_size,
                box_u0, box_v0, r_margin, rot_mode, s_cur, mask_cache,
                deadline=deadline,
            )
            if ok:
                s_low = s_cur
                best_placements = placements
                best_used_w = used_w
                best_used_h = used_h
                best_scale = s_cur
                if step == 0:
                    break
                if s_high is None:
                    break
                s_cur = 0.5 * (s_low + s_high)
            else:
                s_high = s_cur
                if s_low is not None:
                    s_cur = 0.5 * (s_low + s_high)
                else:
                    s_cur = s_cur * 0.72

        if best_placements is None:
            # Final conservative shrink attempt so preserve_scale=False finishes cleanly
            for fallback_mult in (0.5, 0.25, 0.1):
                s_try = s_cur * fallback_mult
                ok, placements, used_w, used_h = _pack_pass(
                    primary_order, pinned_items, gw, gh, cell_size,
                    box_u0, box_v0, r_margin, rot_mode, s_try, mask_cache,
                    deadline=deadline,
                )
                if ok:
                    best_placements = placements
                    best_used_w = used_w
                    best_used_h = used_h
                    best_scale = s_try
                    break

        if best_placements is None:
            result.ok = False
            result.warnings.append("Failed to fit islands inside target box.")
            result.time_ms = (time.perf_counter() - t_start) * 1000.0
            return result

    # Time-budgeted local order perturbations / swaps for tighter packing
    if len(unpinned_items) >= 2 and (time.perf_counter() - t_start) < budget * 0.7:
        alt_orders = [
            sorted(unpinned_items, key=lambda it: (-it["max_dim"], -it["uv_area"], it["concavity"])),
            sorted(unpinned_items, key=lambda it: (it["concavity"], -it["uv_area"], -it["max_dim"])),
        ]
        # Adjacent pair swaps on primary_order
        if len(unpinned_items) >= 2:
            swapped = list(primary_order)
            swapped[0], swapped[1] = swapped[1], swapped[0]
            alt_orders.append(swapped)

        best_bbox_area = best_used_w * best_used_h
        for cand_order in alt_orders:
            if (time.perf_counter() - t_start) >= budget * 0.85:
                break
            ok, placements, used_w, used_h = _pack_pass(
                cand_order, pinned_items, gw, gh, cell_size,
                box_u0, box_v0, r_margin, rot_mode, best_scale, mask_cache,
                deadline=deadline,
            )
            if ok and (used_w * used_h) < best_bbox_area:
                best_bbox_area = used_w * used_h
                best_placements = placements
                best_used_w = used_w
                best_used_h = used_h

    _apply_placements(mesh, uv_layer, unpinned_items, best_placements, box)
    unpinned_ids = {it["id"] for it in unpinned_items}
    remaining_overlaps = _nudge_overlaps(
        mesh, uv_layer, island_records, unpinned_ids, box, cell_size
    )
    if remaining_overlaps:
        result.warnings.append(
            f"{remaining_overlaps} overlap pair(s) remained after micro-nudge."
        )

    if hasattr(mesh, "update"):
        try:
            mesh.update()
        except Exception:
            pass

    packed_area = (
        sum(it["uv_area"] * (best_scale * best_scale) for it in unpinned_items)
        + sum(it["uv_area"] for it in pinned_items)
    )
    box_area = bw * bh
    used_area = max(1e-12, (best_used_w * cell_size) * (best_used_h * cell_size))

    result.ok = True
    result.packed_islands = len(unpinned_items) + len(pinned_items)
    result.coverage = min(1.0, packed_area / max(box_area, 1e-12))
    result.efficiency = min(1.0, packed_area / used_area)
    result.time_ms = (time.perf_counter() - t_start) * 1000.0
    return result
