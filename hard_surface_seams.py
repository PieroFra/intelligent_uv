# pylint: disable=invalid-name
"""
Intelligent UV Mapping — HARD-SURFACE AUTO-SEAM ENGINE

Detects tubular quad-ring segments, closed genus-1 torus loops, multi-branch
junctions, and narrow chamfer/bevel bands, then routes longitudinal seams via
multi-source Dijkstra biased toward concave, inner-bend, twist-free paths.
"""

from dataclasses import dataclass, field
import heapq
import math

from .utils import angle_between_degrees, normalize_vector


@dataclass
class HardSurfaceSeamResult:
    """Result of hard-surface tubular & chamfer seam planning."""

    ok: bool = False
    is_seam: list = field(default_factory=list)
    tubular_segments: list = field(default_factory=list)
    junction_faces: set = field(default_factory=set)
    chamfer_bands: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    info: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    @property
    def seam_edges(self):
        return {eidx for eidx, flag in enumerate(self.is_seam) if flag}

    @seam_edges.setter
    def seam_edges(self, edges):
        wanted = {int(eidx) for eidx in (edges or ())}
        self.is_seam = [eidx in wanted for eidx in range(len(self.is_seam))]


def _edge_is_concave(center_a, normal_a, center_b):
    """True when the shared edge between two faces is a concave valley."""
    try:
        dx = float(center_b[0]) - float(center_a[0])
        dy = float(center_b[1]) - float(center_a[1])
        dz = float(center_b[2]) - float(center_a[2])
        dot = dx * float(normal_a[0]) + dy * float(normal_a[1]) + dz * float(normal_a[2])
        return dot > 0.0
    except (TypeError, IndexError, ValueError):
        return False


def _ensure_quad_opposite_edges(mesh_analysis):
    """Returns cached quad opposite-edge lookup, building it if absent."""
    cached = getattr(mesh_analysis, "quad_opposite_edges", None)
    if cached is not None:
        return cached

    face_count = int(getattr(mesh_analysis, "face_count", 0) or 0)
    edges_per_face = getattr(mesh_analysis, "edges_per_face", None) or []
    face_vertices = getattr(mesh_analysis, "face_vertices", None) or []
    edge_vertices = getattr(mesh_analysis, "edge_vertices", None) or []
    edge_count = len(edge_vertices)

    quad_opp = {}
    for fidx in range(min(face_count, len(edges_per_face), len(face_vertices))):
        fverts = face_vertices[fidx]
        fedges = edges_per_face[fidx]
        if len(fverts) != 4 or len(fedges) != 4:
            continue

        opp_map = {}
        valid = True
        for eidx in fedges:
            if not (0 <= eidx < edge_count):
                valid = False
                break
            ev = edge_vertices[eidx]
            if len(ev) != 2 or ev[0] == ev[1]:
                valid = False
                break
            v0, v1 = ev[0], ev[1]
            opposites = [
                other for other in fedges
                if other != eidx and 0 <= other < edge_count
                and len(edge_vertices[other]) == 2
                and v0 not in edge_vertices[other]
                and v1 not in edge_vertices[other]
            ]
            if len(opposites) != 1:
                valid = False
                break
            opp_map[eidx] = opposites[0]

        if valid and len(opp_map) == 4:
            quad_opp[fidx] = opp_map

    return quad_opp


def _trace_closed_quad_ring(seed_face, seed_edge, quad_opp, faces_per_edge):
    """
    Walks across opposite edges from (seed_face, seed_edge).
    Returns (faces_ordered, spoke_edges_ordered) if it forms a simple closed
    quad ring of length >= 4, else None.
    """
    faces_ordered = []
    spokes_ordered = []
    visited_faces = set()

    cur_face = seed_face
    cur_edge = seed_edge
    max_steps = len(quad_opp) + 2

    for _ in range(max_steps):
        if cur_face in visited_faces:
            return None
        opp_map = quad_opp.get(cur_face)
        if opp_map is None or cur_edge not in opp_map:
            return None

        visited_faces.add(cur_face)
        faces_ordered.append(cur_face)
        spokes_ordered.append(cur_edge)

        next_edge = opp_map[cur_edge]
        if next_edge < 0 or next_edge >= len(faces_per_edge):
            return None

        linked = faces_per_edge[next_edge]
        if len(linked) != 2:
            return None

        next_face = linked[1] if linked[0] == cur_face else linked[0]
        if next_face == seed_face and next_edge == seed_edge:
            if len(faces_ordered) >= 4:
                return faces_ordered, spokes_ordered
            return None

        cur_face = next_face
        cur_edge = next_edge

    return None


def _split_ring_rim_sides(faces_ordered, spokes_ordered, quad_opp, edge_vertices):
    """
    Splits the two non-spoke edges of each quad in the ring into two ordered
    circumferential rim loops: (side_0_edges, side_1_edges).
    """
    k = len(faces_ordered)
    side_0 = []
    side_1 = []

    prev_s0_verts = None
    for idx in range(k):
        fidx = faces_ordered[idx]
        in_spoke = spokes_ordered[idx]
        opp_map = quad_opp[fidx]
        out_spoke = opp_map[in_spoke]
        rim_pair = [e for e in opp_map if e != in_spoke and e != out_spoke]
        if len(rim_pair) != 2:
            return None, None

        ea, eb = rim_pair[0], rim_pair[1]
        if prev_s0_verts is None:
            side_0.append(ea)
            side_1.append(eb)
            prev_s0_verts = set(edge_vertices[ea])
        else:
            va = set(edge_vertices[ea])
            vb = set(edge_vertices[eb])
            if va & prev_s0_verts and not (vb & prev_s0_verts):
                side_0.append(ea)
                side_1.append(eb)
                prev_s0_verts = va
            elif vb & prev_s0_verts and not (va & prev_s0_verts):
                side_0.append(eb)
                side_1.append(ea)
                prev_s0_verts = vb
            else:
                # Fallback: pick edge sharing a vertex with previous side_0
                if va & prev_s0_verts:
                    side_0.append(ea)
                    side_1.append(eb)
                    prev_s0_verts = va
                else:
                    side_0.append(eb)
                    side_1.append(ea)
                    prev_s0_verts = vb

    return side_0, side_1


def detect_tubular_rings(mesh_analysis):
    """
    Detects closed quad cross-section rings, aggregates them into open/capped
    or closed genus-1 tubular segments, and identifies spine centroids and
    junction faces.
    """
    empty = {
        "rings": [],
        "segments": [],
        "junction_faces": set(),
        "ring_of_face": {},
    }
    if not mesh_analysis or not getattr(mesh_analysis, "ok", False):
        return empty

    quad_opp = _ensure_quad_opposite_edges(mesh_analysis)
    if not quad_opp:
        return empty

    faces_per_edge = getattr(mesh_analysis, "faces_per_edge", None) or []
    face_normals = getattr(mesh_analysis, "face_normals", None) or []
    face_centers = getattr(mesh_analysis, "face_centers", None) or []
    edge_lengths = getattr(mesh_analysis, "edge_lengths", None) or []
    edge_vertices = getattr(mesh_analysis, "edge_vertices", None) or []

    # Enumerate candidate closed rings from both opposite-edge axes per quad.
    seen_cycles = set()
    candidates = []

    for fidx, opp_map in quad_opp.items():
        # Pick one representative edge for each of the 2 opposite pairs.
        axis_edges = []
        seen_pair = set()
        for ea, eb in opp_map.items():
            pair_key = (ea, eb) if ea < eb else (eb, ea)
            if pair_key not in seen_pair:
                seen_pair.add(pair_key)
                axis_edges.append(ea)

        for seed_edge in axis_edges:
            # Canonicalize cycle start using smallest (face, edge) pair? Better:
            # trace first, then key by frozenset(faces) + frozenset(spokes).
            traced = _trace_closed_quad_ring(fidx, seed_edge, quad_opp, faces_per_edge)
            if traced is None:
                continue
            faces_ord, spokes_ord = traced
            cycle_key = (frozenset(faces_ord), frozenset(spokes_ord))
            if cycle_key in seen_cycles:
                continue
            seen_cycles.add(cycle_key)

            # Sum dihedral angles around the ring spokes: a tube cross-section
            # turns ~360 deg around its circumference.
            dihedral_sum = 0.0
            valid_angles = True
            k = len(faces_ord)
            for idx in range(k):
                fa = faces_ord[idx]
                fb = faces_ord[(idx + 1) % k]
                if not (0 <= fa < len(face_normals) and 0 <= fb < len(face_normals)):
                    valid_angles = False
                    break
                dihedral_sum += angle_between_degrees(face_normals[fa], face_normals[fb])

            if not valid_angles or not (300.0 <= dihedral_sum <= 420.0):
                continue

            side_0, side_1 = _split_ring_rim_sides(
                faces_ord, spokes_ord, quad_opp, edge_vertices
            )
            if side_0 is None:
                continue

            p0 = sum(
                float(edge_lengths[e]) for e in side_0 if 0 <= e < len(edge_lengths)
            )
            p1 = sum(
                float(edge_lengths[e]) for e in side_1 if 0 <= e < len(edge_lengths)
            )
            perimeter = 0.5 * (p0 + p1)

            cx = cy = cz = 0.0
            for fi in faces_ord:
                if 0 <= fi < len(face_centers):
                    cx += float(face_centers[fi][0])
                    cy += float(face_centers[fi][1])
                    cz += float(face_centers[fi][2])
            centroid = (cx / k, cy / k, cz / k)

            candidates.append({
                "faces": faces_ord,
                "face_set": set(faces_ord),
                "spokes": spokes_ord,
                "side_0": side_0,
                "side_1": side_1,
                "perimeter": perimeter,
                "centroid": centroid,
                "k": k,
            })

    if not candidates:
        return empty

    # Disambiguate faces belonging to two crossing candidate rings (e.g. torus):
    # prefer smaller-perimeter cross-section rings.
    candidates.sort(key=lambda r: (r["perimeter"], r["k"], min(r["faces"])))
    used_faces = set()
    rings = []
    ring_of_face = {}

    for cand in candidates:
        if cand["face_set"] & used_faces:
            continue
        rid = len(rings)
        cand["id"] = rid
        rings.append(cand)
        for fi in cand["faces"]:
            used_faces.add(fi)
            ring_of_face[fi] = rid

    if not rings:
        return empty

    # Map each rim edge to (ring_id, side_idx)
    rim_lookup = {}
    for ring in rings:
        rid = ring["id"]
        for e in ring["side_0"]:
            rim_lookup.setdefault(e, []).append((rid, 0))
        for e in ring["side_1"]:
            rim_lookup.setdefault(e, []).append((rid, 1))

    # Build ring-to-ring side adjacency.
    # ring_neighbors[rid][side_idx] = (other_rid, other_side_idx) or None
    ring_neighbors = {r["id"]: [None, None] for r in rings}

    for ring in rings:
        rid = ring["id"]
        k = ring["k"]
        for side_idx, side_edges in ((0, ring["side_0"]), (1, ring["side_1"])):
            if ring_neighbors[rid][side_idx] is not None:
                continue

            partner_counts = {}
            dihedrals = []
            for eidx in side_edges:
                entries = rim_lookup.get(eidx, [])
                for other_rid, other_side in entries:
                    if other_rid != rid:
                        key = (other_rid, other_side)
                        partner_counts[key] = partner_counts.get(key, 0) + 1
                flist = faces_per_edge[eidx] if 0 <= eidx < len(faces_per_edge) else ()
                if len(flist) == 2:
                    fa, fb = flist[0], flist[1]
                    if 0 <= fa < len(face_normals) and 0 <= fb < len(face_normals):
                        dihedrals.append(
                            angle_between_degrees(face_normals[fa], face_normals[fb])
                        )

            if not partner_counts:
                continue

            best_partner, match_count = max(
                partner_counts.items(), key=lambda kv: kv[1]
            )
            other_rid, other_side = best_partner
            other_k = rings[other_rid]["k"]
            mean_dihedral = (sum(dihedrals) / len(dihedrals)) if dihedrals else 0.0

            if (match_count == k and other_k == k
                    and ring_neighbors[other_rid][other_side] is None
                    and mean_dihedral < 65.0):
                ring_neighbors[rid][side_idx] = (other_rid, other_side)
                ring_neighbors[other_rid][other_side] = (rid, side_idx)

    # Aggregate connected chains/cycles of rings into tubular segments.
    visited_rings = set()
    segments = []
    junction_faces = set()

    for ring in rings:
        rid = ring["id"]
        if rid in visited_rings:
            continue

        # Walk to find whether this component is a chain (endpoints) or cycle.
        comp_rings = []
        queue = [rid]
        comp_seen = {rid}
        while queue:
            cur = queue.pop()
            comp_rings.append(cur)
            for nb in ring_neighbors[cur]:
                if nb is not None and nb[0] not in comp_seen:
                    comp_seen.add(nb[0])
                    queue.append(nb[0])

        endpoints = [
            r for r in comp_rings
            if ring_neighbors[r][0] is None or ring_neighbors[r][1] is None
        ]

        is_closed_torus = len(endpoints) == 0
        start_rid = min(endpoints) if endpoints else min(comp_rings)

        # Order rings linearly from start_rid along the segment.
        ordered_rids = [start_rid]
        ordered_entry_sides = []
        if is_closed_torus:
            cur_rid = start_rid
            enter_side = 0
            exit_side = 1
            ordered_entry_sides.append((enter_side, exit_side))
            while True:
                nxt = ring_neighbors[cur_rid][exit_side]
                if nxt is None or nxt[0] == start_rid:
                    break
                nxt_rid, nxt_enter = nxt
                if nxt_rid in ordered_rids:
                    break
                nxt_exit = 1 - nxt_enter
                ordered_rids.append(nxt_rid)
                ordered_entry_sides.append((nxt_enter, nxt_exit))
                cur_rid = nxt_rid
                exit_side = nxt_exit
        else:
            # Start from the open side of start_rid.
            enter_side = 0 if ring_neighbors[start_rid][0] is None else 1
            exit_side = 1 - enter_side
            ordered_entry_sides.append((enter_side, exit_side))
            cur_rid = start_rid
            while True:
                nxt = ring_neighbors[cur_rid][exit_side]
                if nxt is None:
                    break
                nxt_rid, nxt_enter = nxt
                if nxt_rid in ordered_rids:
                    break
                nxt_exit = 1 - nxt_enter
                ordered_rids.append(nxt_rid)
                ordered_entry_sides.append((nxt_enter, nxt_exit))
                cur_rid = nxt_rid
                exit_side = nxt_exit

        visited_rings.update(ordered_rids)

        if len(ordered_rids) < 2:
            continue

        seg_faces = []
        seg_longitudinal = set()
        seg_transverse = set()
        spine = []
        for idx_r, seg_rid in enumerate(ordered_rids):
            r_obj = rings[seg_rid]
            seg_faces.extend(r_obj["faces"])
            seg_longitudinal.update(r_obj["spokes"])
            seg_transverse.update(r_obj["side_0"])
            seg_transverse.update(r_obj["side_1"])
            spine.append(r_obj["centroid"])

        first_rid = ordered_rids[0]
        first_enter, _ = ordered_entry_sides[0]
        last_rid = ordered_rids[-1]
        _, last_exit = ordered_entry_sides[-1]

        start_rim = rings[first_rid]["side_0" if first_enter == 0 else "side_1"]
        end_rim = rings[last_rid]["side_0" if last_exit == 0 else "side_1"]

        segments.append({
            "id": len(segments),
            "rings": ordered_rids,
            "ring_sides": ordered_entry_sides,
            "faces": seg_faces,
            "spine": spine,
            "is_closed_torus": is_closed_torus,
            "longitudinal_edges": seg_longitudinal,
            "transverse_edges": seg_transverse,
            "start_rim": list(start_rim),
            "end_rim": list(end_rim),
        })

    # Identify junction faces: non-ring faces touching >= 2 distinct segments
    # (or adjacent to end rims of tubular segments that branch).
    non_ring_touch_segs = {}
    for seg in segments:
        if seg["is_closed_torus"]:
            continue
        seg_id = seg["id"]
        for rim_edges in (seg["start_rim"], seg["end_rim"]):
            adjacent_non_ring = set()
            for eidx in rim_edges:
                if 0 <= eidx < len(faces_per_edge):
                    for fi in faces_per_edge[eidx]:
                        if fi not in ring_of_face:
                            adjacent_non_ring.add(fi)
            if not adjacent_non_ring:
                continue
            # Flood non-ring component touching this rim (bounded BFS).
            comp = set(adjacent_non_ring)
            q = list(adjacent_non_ring)
            edges_per_face = getattr(mesh_analysis, "edges_per_face", None) or []
            while q and len(comp) < 512:
                cf = q.pop()
                for ce in (edges_per_face[cf] if cf < len(edges_per_face) else ()):
                    for nf in (faces_per_edge[ce] if ce < len(faces_per_edge) else ()):
                        if nf not in ring_of_face and nf not in comp:
                            comp.add(nf)
                            q.append(nf)
            for cf in comp:
                non_ring_touch_segs.setdefault(cf, set()).add(seg_id)

    for cf, seg_ids in non_ring_touch_segs.items():
        if len(seg_ids) >= 2:
            junction_faces.add(cf)

    return {
        "rings": rings,
        "segments": segments,
        "junction_faces": junction_faces,
        "ring_of_face": ring_of_face,
    }


def _detect_chamfer_band_infos(mesh_analysis, angle_deg=35.0):
    """
    Internal helper returning `(bands, cand_info)` where `cand_info` maps
    chamfer face index -> `(long_a, long_b, short_a, short_b)`.
    """
    if not mesh_analysis or not getattr(mesh_analysis, "ok", False):
        return [], {}

    quad_opp = _ensure_quad_opposite_edges(mesh_analysis)
    if not quad_opp:
        return [], {}

    faces_per_edge = getattr(mesh_analysis, "faces_per_edge", None) or []
    face_normals = getattr(mesh_analysis, "face_normals", None) or []
    face_areas = getattr(mesh_analysis, "face_areas", None) or []
    edge_lengths = getattr(mesh_analysis, "edge_lengths", None) or []
    edge_vertices = getattr(mesh_analysis, "edge_vertices", None) or []
    vertex_positions = getattr(mesh_analysis, "vertex_positions", None) or []

    def _other_face(fidx, edge_idx):
        flist = faces_per_edge[edge_idx] if 0 <= edge_idx < len(faces_per_edge) else ()
        if len(flist) != 2:
            return None
        return flist[1] if flist[0] == fidx else flist[0]

    def _edge_dir(edge_idx):
        if 0 <= edge_idx < len(edge_vertices):
            v0, v1 = edge_vertices[edge_idx]
            if 0 <= v0 < len(vertex_positions) and 0 <= v1 < len(vertex_positions):
                p0 = vertex_positions[v0]
                p1 = vertex_positions[v1]
                return normalize_vector((p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]))
        return None

    # Step 1: Identify candidate chamfer quads and their longitudinal axis.
    cand_info = {}  # fidx -> (long_edge_a, long_edge_b, short_edge_a, short_edge_b)

    for fidx, opp_map in quad_opp.items():
        pairs = []
        seen = set()
        for ea, eb in opp_map.items():
            key = (ea, eb) if ea < eb else (eb, ea)
            if key not in seen:
                seen.add(key)
                pairs.append((ea, eb))
        if len(pairs) != 2:
            continue

        (a0, a1), (b0, b1) = pairs

        def _mean_len(e0, e1):
            l0 = float(edge_lengths[e0]) if 0 <= e0 < len(edge_lengths) else 0.0
            l1 = float(edge_lengths[e1]) if 0 <= e1 < len(edge_lengths) else 0.0
            return 0.5 * (l0 + l1)

        len_a = _mean_len(a0, a1)
        len_b = _mean_len(b0, b1)

        if len_a <= 1e-12 or len_b <= 1e-12:
            continue

        # Identify strip orientation: long_pair borders outer faces; short_pair
        # connects consecutive quads along the chamfer strip.
        if len_a >= len_b:
            long_pair, short_pair = (a0, a1), (b0, b1)
            aspect = len_a / len_b
        else:
            long_pair, short_pair = (b0, b1), (a0, a1)
            aspect = len_b / len_a

        fa = _other_face(fidx, long_pair[0])
        fb = _other_face(fidx, long_pair[1])
        if fa is None or fb is None:
            continue

        area_f = float(face_areas[fidx]) if fidx < len(face_areas) else 0.0
        area_a = float(face_areas[fa]) if fa < len(face_areas) else 0.0
        area_b = float(face_areas[fb]) if fb < len(face_areas) else 0.0
        outer_max_area = max(area_a, area_b)

        # Reject corner-patch quads (near 1:1 aspect) whose short-axis neighbors
        # turn sharply just like their long-axis neighbors.
        if aspect < 1.4:
            if outer_max_area <= 1e-12 or area_f > 0.45 * outer_max_area:
                continue
            sa_f = _other_face(fidx, short_pair[0])
            sb_f = _other_face(fidx, short_pair[1])
            if (sa_f is not None and sb_f is not None
                    and 0 <= sa_f < len(face_normals) and 0 <= sb_f < len(face_normals)):
                short_turn = angle_between_degrees(face_normals[sa_f], face_normals[sb_f])
                if short_turn >= 20.0:
                    continue

        if aspect < 1.8 and (outer_max_area <= 1e-12 or area_f > 0.45 * outer_max_area):
            continue

        if not (0 <= fa < len(face_normals) and 0 <= fb < len(face_normals)):
            continue

        outer_angle = angle_between_degrees(face_normals[fa], face_normals[fb])
        if outer_angle < min(15.0, float(angle_deg)):
            continue

        cand_info[fidx] = (long_pair[0], long_pair[1], short_pair[0], short_pair[1])

    if not cand_info:
        return [], {}

    # Step 2: Group connected chamfer quads along matching strip direction.
    visited = set()
    bands = []

    for seed in sorted(cand_info):
        if seed in visited:
            continue
        band = []
        queue = [seed]
        visited.add(seed)
        while queue:
            cur = queue.pop()
            band.append(cur)
            la, lb, sa, sb = cand_info[cur]
            d_cur = _edge_dir(la)
            for is_short, eidx in ((True, sa), (True, sb), (False, la), (False, lb)):
                nf = _other_face(cur, eidx)
                if nf is None or nf not in cand_info or nf in visited:
                    continue
                n_la, n_lb, n_sa, n_sb = cand_info[nf]
                if is_short and eidx not in (n_sa, n_sb):
                    continue
                if (not is_short) and eidx not in (n_la, n_lb):
                    continue
                # Ensure aligned strip direction so perpendicular bevels at corners
                # do not merge into one mesh-wide net.
                if is_short:
                    if (0 <= cur < len(face_normals) and 0 <= nf < len(face_normals)
                            and angle_between_degrees(face_normals[cur], face_normals[nf]) > 45.0):
                        continue
                    d_nf = _edge_dir(n_la)
                    if d_cur is not None and d_nf is not None:
                        dot = abs(d_cur[0] * d_nf[0] + d_cur[1] * d_nf[1] + d_cur[2] * d_nf[2])
                        if dot < 0.7:
                            continue
                visited.add(nf)
                queue.append(nf)

        # Verify total normal turn across the band's outer border faces >= angle_deg.
        band_set = set(band)
        outer_normals = []
        for fi in band:
            la, lb, _sa, _sb = cand_info[fi]
            for eidx in (la, lb):
                nf = _other_face(fi, eidx)
                if nf is not None and nf not in band_set and 0 <= nf < len(face_normals):
                    outer_normals.append(face_normals[nf])

        if len(outer_normals) >= 2:
            max_outer = 0.0
            sample = outer_normals[:16]
            for i in range(len(sample)):
                for j in range(i + 1, len(sample)):
                    ang = angle_between_degrees(sample[i], sample[j])
                    if ang > max_outer:
                        max_outer = ang
            if max_outer >= float(angle_deg):
                bands.append(sorted(band))

    return bands, cand_info


def detect_chamfer_bands(mesh_analysis, angle_deg=35.0):
    """
    Detects narrow quad chamfer/bevel strips lying between outer faces whose
    normals meet at >= `angle_deg` degrees. Returns a list of face-index lists.
    """
    bands, _cand_info = _detect_chamfer_band_infos(mesh_analysis, angle_deg=angle_deg)
    return bands


def _compute_spine_frames(spine, is_closed):
    """
    Computes discrete axial tangents `t_i`, curvature normals `kappa_i`,
    and parallel-transported radial frame `(u_i, v_i)` along the spine.
    """
    m = len(spine)
    tangents = []
    for i in range(m):
        if is_closed:
            p_prev = spine[(i - 1) % m]
            p_next = spine[(i + 1) % m]
        else:
            p_prev = spine[max(0, i - 1)]
            p_next = spine[min(m - 1, i + 1)]
        t = normalize_vector((
            p_next[0] - p_prev[0],
            p_next[1] - p_prev[1],
            p_next[2] - p_prev[2],
        )) or (0.0, 0.0, 1.0)
        tangents.append(t)

    kappas = []
    for i in range(m):
        if is_closed:
            t_prev = tangents[(i - 1) % m]
            t_next = tangents[(i + 1) % m]
        else:
            t_prev = tangents[max(0, i - 1)]
            t_next = tangents[min(m - 1, i + 1)]
        k = normalize_vector((
            t_next[0] - t_prev[0],
            t_next[1] - t_prev[1],
            t_next[2] - t_prev[2],
        )) or (0.0, 0.0, 0.0)
        kappas.append(k)

    # Parallel transport orthonormal frame (u_i, v_i) perpendicular to t_i.
    def _cross(a, b):
        return (
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        )

    t0 = tangents[0]
    ref = (1.0, 0.0, 0.0) if abs(t0[0]) < 0.9 else (0.0, 1.0, 0.0)
    u0 = normalize_vector(_cross(t0, ref)) or (0.0, 1.0, 0.0)
    v0 = normalize_vector(_cross(t0, u0)) or (0.0, 0.0, 1.0)
    frames = [(u0, v0)]

    for i in range(1, m):
        t_prev = tangents[i - 1]
        t_cur = tangents[i]
        u_prev, _v_prev = frames[-1]
        # Project u_prev orthogonal to t_cur for small discrete step.
        dot_ut = u_prev[0] * t_cur[0] + u_prev[1] * t_cur[1] + u_prev[2] * t_cur[2]
        u_cur = normalize_vector((
            u_prev[0] - dot_ut * t_cur[0],
            u_prev[1] - dot_ut * t_cur[1],
            u_prev[2] - dot_ut * t_cur[2],
        ))
        if u_cur is None:
            ref = (1.0, 0.0, 0.0) if abs(t_cur[0]) < 0.9 else (0.0, 1.0, 0.0)
            u_cur = normalize_vector(_cross(t_cur, ref)) or (0.0, 1.0, 0.0)
        v_cur = normalize_vector(_cross(t_cur, u_cur)) or (0.0, 0.0, 1.0)
        frames.append((u_cur, v_cur))

    return tangents, kappas, frames


def _edge_azimuth(edge_verts, vertex_positions, center, frame):
    """Azimuth angle phi in (-pi, pi] of an edge midpoint around ring frame."""
    v0, v1 = edge_verts
    if not (0 <= v0 < len(vertex_positions) and 0 <= v1 < len(vertex_positions)):
        return 0.0
    p0 = vertex_positions[v0]
    p1 = vertex_positions[v1]
    mx = 0.5 * (p0[0] + p1[0]) - center[0]
    my = 0.5 * (p0[1] + p1[1]) - center[1]
    mz = 0.5 * (p0[2] + p1[2]) - center[2]
    u, v = frame
    cu = mx * u[0] + my * u[1] + mz * u[2]
    cv = mx * v[0] + my * v[1] + mz * v[2]
    return math.atan2(cv, cu)


def _route_tubular_segment_seam(
    segment,
    rings,
    mesh_analysis,
    alpha_vis=0.6,
    alpha_bend=1.2,
    alpha_twist=0.8,
):
    """
    Finds the minimum-cost longitudinal seam along a tubular segment using
    multi-source Dijkstra with cost:
      w(e) = len(e) * (1 + alpha_vis*(1 - concavity(e))
                         + alpha_bend*max(0, n_e . (-kappa_i))
                         + alpha_twist*|dphi_e|)
    Returns (transverse_cut_edges, longitudinal_cut_edges).
    """
    faces_per_edge = mesh_analysis.faces_per_edge
    face_normals = mesh_analysis.face_normals
    face_centers = mesh_analysis.face_centers
    edge_lengths = mesh_analysis.edge_lengths
    edge_vertices = mesh_analysis.edge_vertices
    vertex_positions = mesh_analysis.vertex_positions

    seg_rids = segment["rings"]
    spine = segment["spine"]
    is_closed = segment["is_closed_torus"]
    _tangents, kappas, frames = _compute_spine_frames(spine, is_closed)

    # Map each longitudinal spoke edge to (ring_local_index, edge_base_cost, phi)
    edge_ring_info = {}
    for idx_r, rid in enumerate(seg_rids):
        ring = rings[rid]
        kappa_i = kappas[idx_r]
        center_i = spine[idx_r]
        frame_i = frames[idx_r]

        for eidx in ring["spokes"]:
            length = max(1e-9, float(edge_lengths[eidx]) if eidx < len(edge_lengths) else 1e-3)
            flist = faces_per_edge[eidx] if eidx < len(faces_per_edge) else ()
            concavity = 0.0
            n_dot_neg_kappa = 0.0
            if len(flist) == 2:
                fa, fb = flist[0], flist[1]
                if (0 <= fa < len(face_centers) and 0 <= fb < len(face_centers)
                        and 0 <= fa < len(face_normals) and 0 <= fb < len(face_normals)):
                    if _edge_is_concave(face_centers[fa], face_normals[fa], face_centers[fb]):
                        concavity = 1.0
                    na = face_normals[fa]
                    nb = face_normals[fb]
                    n_e = normalize_vector((na[0] + nb[0], na[1] + nb[1], na[2] + nb[2]))
                    if n_e is not None:
                        dot = -(n_e[0] * kappa_i[0] + n_e[1] * kappa_i[1] + n_e[2] * kappa_i[2])
                        if dot > 0.0:
                            n_dot_neg_kappa = dot

            phi = _edge_azimuth(edge_vertices[eidx], vertex_positions, center_i, frame_i)
            base_mult = 1.0 + alpha_vis * (1.0 - concavity) + alpha_bend * n_dot_neg_kappa
            edge_ring_info[eidx] = (idx_r, length, base_mult, phi)

    # Vertices on start_rim and end_rim.
    start_verts = set()
    for eidx in segment["start_rim"]:
        if 0 <= eidx < len(edge_vertices):
            start_verts.update(edge_vertices[eidx])

    end_verts = set()
    for eidx in segment["end_rim"]:
        if 0 <= eidx < len(edge_vertices):
            end_verts.update(edge_vertices[eidx])

    # Build vertex adjacency over longitudinal spoke edges only, directed or
    # tracked by ring index progress so the seam walks monotonically 0 -> m-1.
    # For each spoke edge at ring idx_r, determine which vertex sits on the
    # entry rim side vs exit rim side of that ring.
    ring_edges_by_step = [[] for _ in range(len(seg_rids))]
    for idx_r, rid in enumerate(seg_rids):
        enter_side, exit_side = segment["ring_sides"][idx_r]
        enter_rim = set()
        for e in rings[rid]["side_0" if enter_side == 0 else "side_1"]:
            if 0 <= e < len(edge_vertices):
                enter_rim.update(edge_vertices[e])
        exit_rim = set()
        for e in rings[rid]["side_0" if exit_side == 0 else "side_1"]:
            if 0 <= e < len(edge_vertices):
                exit_rim.update(edge_vertices[e])

        for eidx in rings[rid]["spokes"]:
            v0, v1 = edge_vertices[eidx]
            if v0 in enter_rim and v1 in exit_rim:
                ring_edges_by_step[idx_r].append((v0, v1, eidx))
            elif v1 in enter_rim and v0 in exit_rim:
                ring_edges_by_step[idx_r].append((v1, v0, eidx))

    # Build layered DAG from layer 0 .. len(seg_rids): node = (layer, vertex)
    m = len(seg_rids)
    adj = {}
    for layer_idx, triples in enumerate(ring_edges_by_step):
        for va, vb, eidx in triples:
            adj.setdefault((layer_idx, va), []).append((layer_idx + 1, vb, eidx))

    def _dijkstra(sources, target_layer, required_end_vert=None):
        dist = {}
        prev = {}
        pq = []
        for sv in sorted(sources):
            node = (0, sv)
            dist[node] = 0.0
            heapq.heappush(pq, (0.0, node, None))

        while pq:
            cost, node, prev_phi = heapq.heappop(pq)
            if cost != dist.get(node, math.inf):
                continue
            layer_idx, vert = node
            if layer_idx == target_layer:
                if required_end_vert is not None and vert != required_end_vert:
                    continue
                path_edges = []
                cur = node
                while cur in prev:
                    p_node, pe = prev[cur]
                    path_edges.append(pe)
                    cur = p_node
                path_edges.reverse()
                return cost, path_edges

            for nxt_layer, nxt_vert, eidx in adj.get(node, ()):
                _ir, length, base_mult, phi = edge_ring_info[eidx]
                dphi = 0.0
                if prev_phi is not None:
                    diff = phi - prev_phi
                    dphi = abs(math.atan2(math.sin(diff), math.cos(diff)))
                w = length * (base_mult + alpha_twist * dphi)
                nxt_node = (nxt_layer, nxt_vert)
                ncost = cost + w
                if ncost < dist.get(nxt_node, math.inf):
                    dist[nxt_node] = ncost
                    prev[nxt_node] = (node, eidx)
                    heapq.heappush(pq, (ncost, nxt_node, phi))

        return math.inf, []

    if is_closed:
        # Transverse cut at R_0's start_rim; find minimum-cost closed
        # longitudinal loop starting and ending at the same vertex on start_rim.
        transverse = list(segment["start_rim"])
        best_cost = math.inf
        best_path = []
        for sv in sorted(start_verts):
            c, path = _dijkstra([sv], m, required_end_vert=sv)
            if c < best_cost:
                best_cost = c
                best_path = path
        if not best_path:
            _c, best_path = _dijkstra(start_verts, m)
        return transverse, best_path

    # Open or capped tubular segment: multi-source Dijkstra from start_rim to end_rim.
    _cost, best_path = _dijkstra(start_verts, m)
    return [], best_path


def plan_hard_surface_seams(mesh_analysis, material_analysis, settings, base_is_seam=None):
    """
    Plans hard-surface seams combining tubular spine longitudinal Dijkstra,
    closed torus transverse+longitudinal cuts, chamfer band grouping, and
    optional sharp-edge seeding.
    """
    result = HardSurfaceSeamResult()

    if not mesh_analysis or not getattr(mesh_analysis, "ok", False):
        result.errors.append("Mesh analysis is invalid.")
        return result

    edge_count = int(getattr(mesh_analysis, "edge_count", 0) or 0)
    if base_is_seam is not None and len(base_is_seam) == edge_count:
        is_seam = [bool(x) for x in base_is_seam]
    else:
        is_seam = [False] * edge_count

    # 1. Material boundaries if enabled.
    separate_by_material = bool(getattr(settings, "separate_by_material", True))
    if separate_by_material and material_analysis is not None:
        for eidx in (getattr(material_analysis, "material_boundary_edges", ()) or ()):
            if 0 <= eidx < edge_count:
                is_seam[eidx] = True

    # 2. Optional sharp-edge seeding from Blender sharp_edge attribute / BMesh.
    respect_sharp = bool(getattr(settings, "respect_sharp_edges", False))
    sharp_added = 0
    if respect_sharp:
        for eidx in (getattr(mesh_analysis, "sharp_edges", ()) or ()):
            if 0 <= eidx < edge_count and not is_seam[eidx]:
                is_seam[eidx] = True
                sharp_added += 1

    # 3. Tubular quad-ring detection and longitudinal Dijkstra routing.
    use_tubular = bool(getattr(settings, "hard_surface_tubular", True))
    if use_tubular:
        tubular_data = detect_tubular_rings(mesh_analysis)
        segments = tubular_data["segments"]
        rings = tubular_data["rings"]
        result.tubular_segments = segments
        result.junction_faces = set(tubular_data["junction_faces"])

        faces_per_edge = mesh_analysis.faces_per_edge
        face_normals = mesh_analysis.face_normals
        ring_of_face = tubular_data["ring_of_face"]

        for seg in segments:
            transverse, longitudinal = _route_tubular_segment_seam(
                seg, rings, mesh_analysis
            )
            for eidx in transverse:
                if 0 <= eidx < edge_count:
                    is_seam[eidx] = True
            for eidx in longitudinal:
                if 0 <= eidx < edge_count:
                    is_seam[eidx] = True

            # For capped open segments, ensure end rims are cut when they
            # border non-ring faces (end caps or junctions) with a crease.
            if not seg["is_closed_torus"]:
                for rim_edges in (seg["start_rim"], seg["end_rim"]):
                    rim_has_seam = any(
                        0 <= e < edge_count and is_seam[e] for e in rim_edges
                    )
                    if rim_has_seam:
                        continue
                    touches_cap = False
                    dihedrals = []
                    for eidx in rim_edges:
                        flist = faces_per_edge[eidx] if 0 <= eidx < len(faces_per_edge) else ()
                        if len(flist) == 2:
                            fa, fb = flist[0], flist[1]
                            if fa not in ring_of_face or fb not in ring_of_face:
                                touches_cap = True
                            if 0 <= fa < len(face_normals) and 0 <= fb < len(face_normals):
                                dihedrals.append(
                                    angle_between_degrees(face_normals[fa], face_normals[fb])
                                )
                    if touches_cap and dihedrals and (sum(dihedrals) / len(dihedrals)) >= 25.0:
                        for eidx in rim_edges:
                            if 0 <= eidx < edge_count:
                                is_seam[eidx] = True

    # 4. Chamfer/bevel band grouping: avoid isolating narrow chamfer strips or
    # corner caps into 1-face micro-islands by dropping one outer longitudinal
    # border side when both sides are cut (unless sharp edges were requested).
    chamfer_bands, chamfer_cand_info = _detect_chamfer_band_infos(
        mesh_analysis, angle_deg=35.0
    )
    result.chamfer_bands = chamfer_bands

    if chamfer_bands and not respect_sharp:
        faces_per_edge = getattr(mesh_analysis, "faces_per_edge", None) or []
        edges_per_face = getattr(mesh_analysis, "edges_per_face", None) or []
        face_normals = getattr(mesh_analysis, "face_normals", None) or []
        face_centers = getattr(mesh_analysis, "face_centers", None) or []
        face_areas = getattr(mesh_analysis, "face_areas", None) or []
        edge_vertices = getattr(mesh_analysis, "edge_vertices", None) or []
        max_cone = float(getattr(settings, "merge_max_cone_angle", 60.0) or 60.0)

        def _split_long_border_sides(band_faces):
            band_set = set(band_faces)
            long_borders = []
            short_borders = []
            for fi in band_faces:
                info = chamfer_cand_info.get(fi)
                if not info:
                    continue
                la, lb, sa, sb = info
                for eidx in (la, lb):
                    flist = faces_per_edge[eidx] if 0 <= eidx < len(faces_per_edge) else ()
                    if len(flist) == 2:
                        nf = flist[1] if flist[0] == fi else flist[0]
                        if nf not in band_set and eidx not in long_borders:
                            long_borders.append(eidx)
                for eidx in (sa, sb):
                    flist = faces_per_edge[eidx] if 0 <= eidx < len(faces_per_edge) else ()
                    if len(flist) == 2:
                        nf = flist[1] if flist[0] == fi else flist[0]
                        if nf not in band_set and eidx not in short_borders:
                            short_borders.append(eidx)

            if len(long_borders) < 2:
                return [], [], short_borders

            # Partition long_borders by shared vertices into longitudinal sides.
            vert_to_edges = {}
            for eidx in long_borders:
                if 0 <= eidx < len(edge_vertices):
                    for vi in edge_vertices[eidx]:
                        vert_to_edges.setdefault(vi, []).append(eidx)

            seen_e = set()
            comps = []
            for e_seed in long_borders:
                if e_seed in seen_e:
                    continue
                comp = []
                q = [e_seed]
                seen_e.add(e_seed)
                while q:
                    ce = q.pop()
                    comp.append(ce)
                    if 0 <= ce < len(edge_vertices):
                        for vi in edge_vertices[ce]:
                            for ne in vert_to_edges.get(vi, ()):
                                if ne not in seen_e:
                                    seen_e.add(ne)
                                    q.append(ne)
                comps.append(comp)

            if len(comps) == 2:
                return comps[0], comps[1], short_borders
            if len(comps) > 2:
                # Pair components smoothly or assign half/half ensuring opposite borders
                # across every quad in the band land on different sides.
                comps.sort(key=len, reverse=True)
                return comps[0], [e for c in comps[1:] for e in c], short_borders

            # Single vertex-connected component (e.g. closed loop touching at seam):
            # split by opposite edges across band quads.
            side_a = []
            side_b = []
            assigned = {}
            long_set = set(long_borders)
            for fi in band_faces:
                info = chamfer_cand_info.get(fi)
                if not info:
                    continue
                la, lb, _sa, _sb = info
                if la in long_set and lb in long_set:
                    if la not in assigned and lb not in assigned:
                        assigned[la] = 0
                        assigned[lb] = 1
                    elif la in assigned and lb not in assigned:
                        assigned[lb] = 1 - assigned[la]
                    elif lb in assigned and la not in assigned:
                        assigned[la] = 1 - assigned[lb]
            for eidx in long_borders:
                if assigned.get(eidx, 0) == 0:
                    side_a.append(eidx)
                else:
                    side_b.append(eidx)
            return side_a, side_b, short_borders

        all_short_borders = []
        for band in chamfer_bands:
            side_a_edges, side_b_edges, short_borders = _split_long_border_sides(band)
            all_short_borders.append((band, short_borders))
            if not side_a_edges or not side_b_edges:
                continue

            a_cut = sum(1 for e in side_a_edges if is_seam[e])
            b_cut = sum(1 for e in side_b_edges if is_seam[e])

            if a_cut > 0 and b_cut > 0:
                conc_a = 0
                conc_b = 0
                area_a = 0.0
                area_b = 0.0
                band_set = set(band)

                for eidx in side_a_edges:
                    flist = faces_per_edge[eidx]
                    if len(flist) == 2:
                        if flist[0] < len(face_centers) and flist[1] < len(face_centers):
                            if _edge_is_concave(face_centers[flist[0]], face_normals[flist[0]], face_centers[flist[1]]):
                                conc_a += 1
                        nf = flist[1] if flist[0] in band_set else flist[0]
                        if 0 <= nf < len(face_areas):
                            area_a += float(face_areas[nf])

                for eidx in side_b_edges:
                    flist = faces_per_edge[eidx]
                    if len(flist) == 2:
                        if flist[0] < len(face_centers) and flist[1] < len(face_centers):
                            if _edge_is_concave(face_centers[flist[0]], face_normals[flist[0]], face_centers[flist[1]]):
                                conc_b += 1
                        nf = flist[1] if flist[0] in band_set else flist[0]
                        if 0 <= nf < len(face_areas):
                            area_b += float(face_areas[nf])

                # Keep the more concave border (tie-break: keep the side bordering
                # smaller faces so the band merges with the larger adjacent face).
                if conc_a != conc_b:
                    drop_edges = side_b_edges if conc_a > conc_b else side_a_edges
                else:
                    drop_edges = side_a_edges if area_a >= area_b else side_b_edges

                for eidx in drop_edges:
                    if 0 <= eidx < edge_count:
                        is_seam[eidx] = False

        # Prevent 1-face micro-island isolation on corner/cap faces adjacent to
        # chamfer short borders when all of their edges were marked as seams.
        for band, short_borders in all_short_borders:
            band_set = set(band)
            for eidx in short_borders:
                if not is_seam[eidx]:
                    continue
                flist = faces_per_edge[eidx] if 0 <= eidx < len(faces_per_edge) else ()
                if len(flist) != 2:
                    continue
                bf = flist[0] if flist[0] in band_set else flist[1]
                nf = flist[1] if bf == flist[0] else flist[0]
                if nf in band_set or not (0 <= nf < len(edges_per_face)):
                    continue
                nf_edges = edges_per_face[nf]
                if not nf_edges:
                    continue
                # Check if nf is completely surrounded by seams (1-face micro-island).
                if all(0 <= e < edge_count and (is_seam[e] or len(faces_per_edge[e]) != 2) for e in nf_edges):
                    if 0 <= bf < len(face_normals) and 0 <= nf < len(face_normals):
                        if angle_between_degrees(face_normals[bf], face_normals[nf]) <= max_cone:
                            is_seam[eidx] = False

    result.is_seam = is_seam
    result.info.append(
        f"Hard-surface seams: {len(result.tubular_segments)} tubular segment(s), "
        f"{len(result.chamfer_bands)} chamfer band(s), {sharp_added} sharp edge(s) seeded."
    )
    result.ok = True
    return result
