# pylint: disable=invalid-name
"""
Intelligent UV Mapping — UDIM TILES

Spreads the layout across several texture tiles instead of one square.

Texture sets and UDIM answer the same question — one image is not enough — and
answer it differently. Texture sets give each material its own image, all
addressed by the same 0-1 coordinates, so the sets sit on top of each other.
UDIM lays the images out side by side in one continuous coordinate space: tile
1001 is 0-1, tile 1002 is 1-2 in U, and a renderer given a filename with a
<UDIM> token picks the right image from the coordinate itself.

Which to use is not a quality decision. Texture sets are what a real-time engine
wants, because it draws one material at a time and a shared coordinate space
costs it nothing. UDIM is what a film or texturing pipeline wants, because
Substance and RenderMan both address tiles natively and a single UV layout that
spills across four tiles is simpler to author than four sets.

The offsetting here is deliberately dumb: each group is already packed into 0-1
by the time it arrives, and moving it to tile N is adding an integer. Everything
that decides *how* the islands are packed happened earlier, which is what keeps
this from turning into a second packer.
"""

from dataclasses import dataclass
import json
import math

import bpy

from .mesh_analysis import compute_world_face_areas
from .utils import (
    bulk_loop_ranges,
    loop_uv,
    polygon_loop_range,
    read_all_uvs,
    set_loop_uv,
    uv_editor_override,
    write_all_uvs,
)
from .uv_executor import MinimalUVExecutor

# UDIM numbering: 1001 is the first tile, and U advances by one per tile with a
# row of ten before V increments. The convention is fixed, not a choice.
FIRST_TILE = 1001
TILES_PER_ROW = 10


class UDIMResult:
    """What the UDIM pass assigned and moved."""
    def __init__(self):
        self.tiles = 0
        self.moved_islands = 0
        self.assignments = {}
        self.per_tile_counts = {}
        self.mode = ""
        self.messages = []

    def tile_numbers(self):
        return sorted(
            tile_number(u, v) for (u, v) in set(self.assignments.values())
        )


def tile_number(tile_u, tile_v):
    """UDIM number for a tile position."""
    return FIRST_TILE + tile_u + tile_v * TILES_PER_ROW


def tile_position(index):
    """Tile position for the index-th tile, filling rows of ten."""
    return index % TILES_PER_ROW, index // TILES_PER_ROW


@dataclass
class MaterialTileRule:
    """Per-material UDIM placement rule."""
    material: str
    action: str = "PIN_TILE"  # 'PIN_TILE' | 'GROUP_TOGETHER' | 'ISOLATE'
    tile: int = FIRST_TILE
    group: str = ""


def _tile_pos_from_spec(spec):
    if isinstance(spec, (tuple, list)) and len(spec) == 2:
        return max(0, int(spec[0])), max(0, int(spec[1]))
    try:
        val = int(spec)
    except (TypeError, ValueError):
        return (0, 0)
    if val >= FIRST_TILE:
        return tile_position(val - FIRST_TILE)
    return tile_position(max(0, val))


def parse_material_tile_rules(raw_json):
    """
    Parses JSON rules for UDIM placement into a list of MaterialTileRule.

    Supports:
    - JSON array of objects: `[{"material": "Wood", "action": "PIN_TILE", "tile": 1002}]`
    - JSON object keyed by material: `{"Wood": {"action": "PIN_TILE", "tile": 1002}}`
      or `{"Wood": 1002}`
    Returns [] for empty or invalid input.
    """
    if raw_json is None:
        return []

    if isinstance(raw_json, str):
        text = raw_json.strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except Exception:
            return []
    elif isinstance(raw_json, (list, dict)):
        data = raw_json
    else:
        return []

    rules = []
    if isinstance(data, dict):
        items = []
        for mat_name, spec in data.items():
            if isinstance(spec, dict):
                entry = dict(spec)
                entry.setdefault("material", str(mat_name))
                items.append(entry)
            else:
                items.append({"material": str(mat_name), "action": "PIN_TILE", "tile": spec})
    elif isinstance(data, list):
        items = [x for x in data if isinstance(x, dict)]
    else:
        return []

    for item in items:
        mat = str(item.get("material", "") or "").strip()
        if not mat:
            continue
        action = str(item.get("action", "PIN_TILE") or "PIN_TILE").strip().upper()
        if action not in ("PIN_TILE", "GROUP_TOGETHER", "ISOLATE"):
            action = "PIN_TILE"
        raw_tile = item.get("tile", FIRST_TILE)
        try:
            tile_val = int(raw_tile)
        except (TypeError, ValueError):
            tile_val = FIRST_TILE
        group_val = str(item.get("group", "") or "").strip()
        rules.append(MaterialTileRule(
            material=mat,
            action=action,
            tile=tile_val,
            group=group_val,
        ))
    return rules


def _material_name_for_group(material_analysis, gid):
    groups = getattr(material_analysis, "material_groups", None) or {}
    info = groups.get(gid) or {}
    key = str(info.get("key", "") or "")
    if key.startswith("MATERIAL:"):
        return key[len("MATERIAL:"):]
    return key


def assign_with_rules(island_analysis, material_analysis, rules, max_tiles=20,
                      auto_spill=False, target_fill=0.78):
    """
    Assigns UDIM tiles honoring MaterialTileRule entries (`PIN_TILE`,
    `GROUP_TOGETHER`, `ISOLATE`) and optional `auto_spill` when a tile's
    island area exceeds `target_fill`.

    Returns {island_id: (tile_u, tile_v)}.
    """
    islands = getattr(island_analysis, "islands", None) or []
    if not islands:
        return {}

    face_group = getattr(material_analysis, "face_material_group", None) or {}
    max_tiles = max(1, int(max_tiles or 20))

    rule_by_exact = {}
    rule_by_lower = {}
    for r in (rules or ()):
        if isinstance(r, dict):
            parsed = parse_material_tile_rules([r])
            if not parsed:
                continue
            r = parsed[0]
        rule_by_exact[r.material] = r
        rule_by_lower[r.material.lower()] = r

    island_group = {}
    for rec in islands:
        tally = {}
        for fidx in rec.get("faces", ()):
            g = face_group.get(fidx)
            if g is not None:
                tally[g] = tally.get(g, 0) + 1
        island_group[rec.get("id")] = max(tally, key=tally.get) if tally else 0

    groups = sorted(set(island_group.values()))
    group_to_rule = {}
    for g in groups:
        mname = _material_name_for_group(material_analysis, g)
        rule = rule_by_exact.get(mname) or rule_by_lower.get(mname.lower())
        if rule is not None:
            group_to_rule[g] = rule

    group_to_tile = {}
    reserved_tiles = set()
    isolated_tiles = set()

    # 1. PIN_TILE rules first
    for g in groups:
        rule = group_to_rule.get(g)
        if rule and rule.action == "PIN_TILE":
            pos = _tile_pos_from_spec(rule.tile)
            group_to_tile[g] = pos
            reserved_tiles.add(pos)

    def _next_free_pos(avoid_set):
        idx = 0
        while idx < max(max_tiles, 100):
            pos = tile_position(idx)
            if pos not in avoid_set:
                return pos
            idx += 1
        return tile_position(len(avoid_set))

    # 2. ISOLATE rules get dedicated unshared tiles
    for g in groups:
        rule = group_to_rule.get(g)
        if rule and rule.action == "ISOLATE":
            pos = _tile_pos_from_spec(rule.tile) if rule.tile > FIRST_TILE else None
            if pos is None or pos in reserved_tiles or pos in isolated_tiles:
                pos = _next_free_pos(reserved_tiles | isolated_tiles)
            group_to_tile[g] = pos
            reserved_tiles.add(pos)
            isolated_tiles.add(pos)

    # 3. GROUP_TOGETHER rules share a tile per group key (or tile hint)
    shared_group_tiles = {}
    for g in groups:
        rule = group_to_rule.get(g)
        if rule and rule.action == "GROUP_TOGETHER":
            gkey = rule.group or f"TILE:{rule.tile}"
            if gkey not in shared_group_tiles:
                hint = _tile_pos_from_spec(rule.tile) if rule.tile >= FIRST_TILE else None
                if hint is not None and hint not in isolated_tiles and hint not in shared_group_tiles.values():
                    pos = hint
                else:
                    pos = _next_free_pos(isolated_tiles | set(shared_group_tiles.values()) | reserved_tiles)
                shared_group_tiles[gkey] = pos
                reserved_tiles.add(pos)
            group_to_tile[g] = shared_group_tiles[gkey]

    # 4. Unruled materials take remaining tiles (never sharing ISOLATE tiles)
    non_isolated_cursor = 0
    for g in groups:
        if g in group_to_tile:
            continue
        chosen = None
        for offset in range(max_tiles):
            cand = tile_position((non_isolated_cursor + offset) % max_tiles)
            if cand not in isolated_tiles and cand not in reserved_tiles:
                chosen = cand
                non_isolated_cursor = (non_isolated_cursor + offset + 1) % max_tiles
                break
        if chosen is None:
            for offset in range(max_tiles):
                cand = tile_position((non_isolated_cursor + offset) % max_tiles)
                if cand not in isolated_tiles:
                    chosen = cand
                    non_isolated_cursor = (non_isolated_cursor + offset + 1) % max_tiles
                    break
        if chosen is None:
            chosen = _next_free_pos(isolated_tiles)
        group_to_tile[g] = chosen

    assignments = {
        iid: group_to_tile[g]
        for iid, g in island_group.items()
        if g in group_to_tile
    }

    if auto_spill and len(islands) >= 2:
        fill_cap = max(0.2, min(0.98, float(target_fill or 0.78)))
        by_tile = {}
        for rec in islands:
            iid = rec.get("id")
            t = assignments.get(iid)
            if t is not None:
                by_tile.setdefault(t, []).append(rec)

        used_tiles = set(by_tile.keys())
        for t in sorted(list(by_tile.keys())):
            recs = by_tile[t]
            if len(recs) < 2:
                continue
            total_area = sum(max(0.0, float(r.get("uv_area", 0.0) or 0.0)) for r in recs)
            if total_area <= fill_cap:
                continue
            # Keep largest islands in `t` up to fill_cap, spill overflow to new tiles
            ordered_recs = sorted(
                recs,
                key=lambda r: (-max(0.0, float(r.get("uv_area", 0.0) or 0.0)), int(r.get("id", 0) or 0)),
            )
            cur_tile = t
            cur_load = 0.0
            for idx_r, r in enumerate(ordered_recs):
                a = max(1e-6, float(r.get("uv_area", 0.0) or 0.0))
                if idx_r > 0 and cur_load + a > fill_cap:
                    cur_tile = _next_free_pos(used_tiles)
                    used_tiles.add(cur_tile)
                    cur_load = 0.0
                assignments[r.get("id")] = cur_tile
                cur_load += a

    return assignments


def assign_by_material(island_analysis, material_analysis, max_tiles=100):
    """
    One tile per material, in slot order.

    Slot order rather than area order on purpose: an artist who reorders their
    material slots expects the tiles to follow, and a layout whose tile numbers
    shuffle whenever a material grows is impossible to keep textures matched
    to.

    Returns {island_id: (tile_u, tile_v)}.
    """
    islands = getattr(island_analysis, "islands", None) or []
    face_group = getattr(material_analysis, "face_material_group", None) or {}

    if not islands:
        return {}

    island_group = {}
    for record in islands:
        tally = {}
        for fidx in record.get("faces", ()):
            group = face_group.get(fidx)
            if group is not None:
                tally[group] = tally.get(group, 0) + 1

        # The dominant material owns the island. An island straddling two
        # materials has to land somewhere, and splitting it would undo the
        # seam planning that put it together.
        island_group[record.get("id")] = max(tally, key=tally.get) if tally else 0

    max_tiles = max(1, int(max_tiles or 1))
    groups = sorted(set(island_group.values()))
    slot_to_tile = {
        group: tile_position(i % max_tiles) for i, group in enumerate(groups)
    }

    return {
        island_id: slot_to_tile[group]
        for island_id, group in island_group.items()
        if group in slot_to_tile
    }


def assign_balanced(island_analysis, max_tiles=20, target_tile_fill=0.75):
    """
    Deterministic area-balanced tile assignment for meshes with >= 2 islands.

    Uses greedy First-Fit-Decreasing by island UV area (ties broken by
    -face_count, id) across k tiles (2 <= k <= min(max_tiles, len(islands))).
    Returns {island_id: (tile_u, tile_v)}.
    """
    islands = getattr(island_analysis, "islands", None) or []
    if len(islands) < 2 or max_tiles < 2:
        return {}

    total_area = sum(max(0.0, float(r.get("uv_area", 0.0) or 0.0)) for r in islands)
    fill_target = max(0.1, float(target_tile_fill or 0.75))
    area_tiles = int(math.ceil(total_area / fill_target)) if total_area > 0 else 2
    island_tiles = int(math.ceil(len(islands) / 4.0))
    k = min(int(max_tiles), len(islands), max(2, area_tiles, island_tiles))
    if k < 2:
        return {}

    ordered = sorted(
        islands,
        key=lambda r: (
            -max(0.0, float(r.get("uv_area", 0.0) or 0.0)),
            -int(r.get("face_count", len(r.get("faces", ()))) or 0),
            int(r.get("id", 0) or 0),
        ),
    )

    tile_loads = [0.0] * k
    assignments = {}
    for record in ordered:
        best_idx = min(range(k), key=lambda idx: (tile_loads[idx], idx))
        area = max(1e-9, float(record.get("uv_area", 0.0) or 0.0))
        tile_loads[best_idx] += area
        assignments[record.get("id")] = tile_position(best_idx)

    return assignments


def _shelf_pack_tile(mesh, uv_layer, tile_records, margin_uv,
                     preserve_scale=False, box=(0.0, 0.0, 1.0, 1.0), grid_size=512):
    """
    Deterministic per-tile fallback packer using `packer.bitmask_pack_islands`.

    When `preserve_scale=True`, never falls back to unbounded shelf coordinates
    outside `box`: returns False on overflow so the caller can spill or clamp.
    When `preserve_scale=False` and NumPy/bitmask is unavailable, runs a bounded
    pure-Python shelf fallback scaled inside `box`.
    """
    try:
        from . import packer
        pack_res = packer.bitmask_pack_islands(
            mesh,
            uv_layer,
            tile_records,
            margin_uv=margin_uv,
            rotation_mode='ANY',
            respect_pinned_uvs=False,
            grid_size=grid_size,
            box=box,
            preserve_scale=preserve_scale,
        )
        if pack_res.ok:
            return True
    except Exception:
        pass

    if preserve_scale:
        return False

    polygons = mesh.polygons
    loop_count = len(mesh.loops)
    gap = max(1e-4, float(margin_uv))
    bx0, by0, bx1, by1 = (float(c) for c in box)
    bw = max(1e-4, bx1 - bx0)
    bh = max(1e-4, by1 - by0)

    items = []
    for rec in tile_records:
        faces = rec.get("faces", ())
        min_u = min_v = float("inf")
        max_u = max_v = -float("inf")
        loop_indices = []
        for fidx in faces:
            if not (0 <= fidx < len(polygons)):
                continue
            start, end = polygon_loop_range(polygons[fidx])
            for li in range(start, min(end, loop_count)):
                uv = loop_uv(uv_layer, li)
                if uv is None:
                    continue
                u, v = uv
                if not (math.isfinite(u) and math.isfinite(v)):
                    continue
                loop_indices.append(li)
                if u < min_u:
                    min_u = u
                if u > max_u:
                    max_u = u
                if v < min_v:
                    min_v = v
                if v > max_v:
                    max_v = v
        if not loop_indices or min_u == float("inf"):
            continue
        w = max(1e-6, max_u - min_u)
        h = max(1e-6, max_v - min_v)
        items.append((rec.get("id", 0), loop_indices, min_u, min_v, w, h))

    if not items:
        return False

    items.sort(key=lambda it: (-it[5], -it[4], int(it[0] or 0)))
    total_box_area = sum((it[4] + gap) * (it[5] + gap) for it in items)
    max_w = max(it[4] for it in items)
    target_w = max(max_w + gap, math.sqrt(total_box_area) * 1.05)

    cur_x = gap
    cur_y = gap
    shelf_h = 0.0
    placed_coords = []
    out_max_u = gap
    out_max_v = gap
    for _iid, loop_indices, min_u, min_v, w, h in items:
        if cur_x > gap and cur_x + w + gap > target_w:
            cur_x = gap
            cur_y += shelf_h + gap
            shelf_h = 0.0
        du = cur_x - min_u
        dv = cur_y - min_v
        for li in loop_indices:
            uv = loop_uv(uv_layer, li)
            if uv is not None:
                nu, nv = uv[0] + du, uv[1] + dv
                placed_coords.append((li, nu, nv))
                if nu > out_max_u:
                    out_max_u = nu
                if nv > out_max_v:
                    out_max_v = nv
        cur_x += w + gap
        if h > shelf_h:
            shelf_h = h

    if placed_coords:
        scale_fit = min(bw / max(out_max_u, 1e-6), bh / max(out_max_v, 1e-6), 1.0)
        for li, nu, nv in placed_coords:
            set_loop_uv(uv_layer, li, bx0 + nu * scale_fit, by0 + nv * scale_fit)
    return True


def _tile_uv_bounds(mesh, uv_layer, faces, uv_flat=None, ranges=None):
    polygons = mesh.polygons
    loop_count = len(mesh.loops)
    min_u = min_v = float("inf")
    max_u = max_v = -float("inf")
    loop_indices = []
    for fidx in faces:
        if not (0 <= fidx < len(polygons)):
            continue
        if uv_flat is not None and ranges is not None:
            start = ranges[0][fidx]
            end = min(start + ranges[1][fidx], loop_count)
        else:
            start, end = polygon_loop_range(polygons[fidx])
            end = min(end, loop_count)
        for li in range(start, end):
            if uv_flat is not None:
                u, v = float(uv_flat[li * 2]), float(uv_flat[li * 2 + 1])
            else:
                uv = loop_uv(uv_layer, li)
                if uv is None:
                    continue
                u, v = uv
            if not (math.isfinite(u) and math.isfinite(v)):
                continue
            loop_indices.append(li)
            if u < min_u:
                min_u = u
            if u > max_u:
                max_u = u
            if v < min_v:
                min_v = v
            if v > max_v:
                max_v = v
    return min_u, min_v, max_u, max_v, loop_indices


def _compute_island_uv_metrics(mesh, uv_layer, faces, world_areas, uv_flat=None, ranges=None):
    polygons = mesh.polygons
    loop_count = len(mesh.loops)
    a3d = 0.0
    auv = 0.0
    sum_u = 0.0
    sum_v = 0.0
    uv_cnt = 0
    loop_indices = []
    starts = ranges[0] if ranges is not None else None
    totals = ranges[1] if ranges is not None else None

    for fidx in faces:
        if not (0 <= fidx < len(polygons)):
            continue
        a3d += max(
            0.0,
            float(world_areas[fidx]) if world_areas and fidx < len(world_areas)
            else float(getattr(polygons[fidx], "area", 0.0)),
        )
        if uv_flat is not None and starts is not None and totals is not None:
            s_i = int(starts[fidx])
            e_i = min(s_i + int(totals[fidx]), loop_count)
            pts = [(float(uv_flat[li * 2]), float(uv_flat[li * 2 + 1])) for li in range(s_i, e_i)]
            flis = range(s_i, e_i)
        else:
            s_i, e_i = polygon_loop_range(polygons[fidx])
            e_i = min(e_i, loop_count)
            pts = []
            flis = []
            for li in range(s_i, e_i):
                uv = loop_uv(uv_layer, li)
                if uv is not None:
                    pts.append(uv)
                    flis.append(li)
        n_i = len(pts)
        if n_i >= 3 and all(math.isfinite(u) and math.isfinite(v) for u, v in pts):
            acc = 0.0
            for k in range(n_i):
                u0, v0 = pts[k]
                u1, v1 = pts[(k + 1) % n_i]
                acc += u0 * v1 - u1 * v0
            auv += 0.5 * abs(acc)
        for li, (u, v) in zip(flis, pts):
            if math.isfinite(u) and math.isfinite(v):
                sum_u += u
                sum_v += v
                uv_cnt += 1
                loop_indices.append(li)

    cu = (sum_u / float(uv_cnt)) if uv_cnt else 0.0
    cv = (sum_v / float(uv_cnt)) if uv_cnt else 0.0
    return a3d, auv, cu, cv, loop_indices


def pack_per_tile(obj, uv_layer_name, island_analysis, assignments, margin_uv,
                  preserve_scale=True, report=None, preserve_px_m=False,
                  auto_spill=False, grid_size=512):
    """
    Packs each UDIM tile's assigned islands into [0, 1]^2 before tile offsets.

    - When `preserve_scale=False`: independent per-tile fill into [pad, 1-pad]^2.
    - When `preserve_scale=True and not preserve_px_m`: computes common
      sustainable density `d* = min_t sqrt(A_max / S_t)` BEFORE packing each
      tile with `scale=False`, then applies a post-pack cross-tile uniform
      safety rescale (or `auto_spill`) so parity is exact and straddle == 0.
    - When `preserve_px_m=True`: preserves physical px/m scale (never downscales
      across tiles) and optionally spills overflowing tiles onto extra tiles.
    """
    mesh = getattr(obj, "data", None)
    if mesh is None or not island_analysis or not assignments:
        return 0

    uv_layers = getattr(mesh, "uv_layers", None)
    target = uv_layers.get(uv_layer_name) if uv_layers is not None else None
    if target is None:
        return 0

    if not MinimalUVExecutor.set_active_uv_layer(uv_layers, target):
        return 0

    by_tile = {}
    for rec in (island_analysis.islands or []):
        tile = assignments.get(rec.get("id"))
        if tile is None:
            continue
        by_tile.setdefault(tile, []).append(rec)

    if not by_tile:
        return 0

    island_margin = max(0.0, min(0.5, float(margin_uv)))
    pad = max(0.002, min(0.02, island_margin if island_margin > 0 else 0.005))
    target_span = max(0.1, 1.0 - 2.0 * pad)
    polygons = mesh.polygons
    loop_count = len(mesh.loops)
    world_areas = compute_world_face_areas(mesh, getattr(obj, "matrix_world", None))
    ordered_tiles = sorted(by_tile.keys())

    # ------------------------------------------------------------------
    # Pre-pack cross-tile TD parity (strictly gated on preserve_scale and
    # not preserve_px_m): scale every island to common sustainable d* BEFORE
    # per-tile packing with scale=False.
    # ------------------------------------------------------------------
    if preserve_scale and not preserve_px_m:
        uv_flat = read_all_uvs(target, loop_count)
        ranges = bulk_loop_ranges(mesh, len(polygons))
        tile_3d = {}
        island_metrics = []

        for tile in ordered_tiles:
            s_t = 0.0
            for rec in by_tile[tile]:
                a3d, auv, cu, cv, lis = _compute_island_uv_metrics(
                    mesh, target, rec.get("faces", ()), world_areas,
                    uv_flat=uv_flat, ranges=ranges,
                )
                s_t += a3d
                island_metrics.append((a3d, auv, cu, cv, lis))
            if s_t > 1e-12:
                tile_3d[tile] = s_t

        if tile_3d:
            a_max = 0.90 * (target_span * target_span)
            d_star = min(math.sqrt(a_max / s_t) for s_t in tile_3d.values())
            if math.isfinite(d_star) and d_star > 1e-9:
                changed_pre = False
                for a3d, auv, cu, cv, lis in island_metrics:
                    if a3d <= 1e-12 or auv <= 1e-12 or not lis:
                        continue
                    cur_d = math.sqrt(auv / a3d)
                    if cur_d <= 1e-12:
                        continue
                    sc = max(0.01, min(100.0, d_star / cur_d))
                    if abs(sc - 1.0) <= 1e-5:
                        continue
                    for li in lis:
                        if uv_flat is not None:
                            u = float(uv_flat[li * 2])
                            v = float(uv_flat[li * 2 + 1])
                            uv_flat[li * 2] = cu + (u - cu) * sc
                            uv_flat[li * 2 + 1] = cv + (v - cv) * sc
                        else:
                            uv = loop_uv(target, li)
                            if uv is not None:
                                set_loop_uv(
                                    target, li,
                                    cu + (uv[0] - cu) * sc,
                                    cv + (uv[1] - cv) * sc,
                                )
                    changed_pre = True
                if changed_pre:
                    if uv_flat is not None:
                        write_all_uvs(target, uv_flat)
                    if hasattr(mesh, "update"):
                        mesh.update()

    # ------------------------------------------------------------------
    # Per-tile packing (Blender native first, Bitmask fallback headless)
    # ------------------------------------------------------------------
    packed_tiles = 0
    scene = getattr(bpy.context, "scene", None)
    tool_settings = getattr(scene, "tool_settings", None)
    prev_sync = getattr(tool_settings, "use_uv_select_sync", None)
    prev_select_mode = None
    if tool_settings is not None and hasattr(tool_settings, "mesh_select_mode"):
        try:
            prev_select_mode = tuple(bool(m) for m in tool_settings.mesh_select_mode)
        except Exception:
            prev_select_mode = None

    pack_scale_arg = not bool(preserve_scale)

    def _run_blender_pack_tiles(tile_list):
        nonlocal packed_tiles
        with MinimalUVExecutor._edit_mode(obj):
            for tile in tile_list:
                tile_records = by_tile[tile]
                tile_faces = set()
                for rec in tile_records:
                    tile_faces.update(rec.get("faces", ()))
                if not tile_faces:
                    continue

                import bmesh
                bm = bmesh.from_edit_mesh(mesh)
                bm.faces.ensure_lookup_table()
                try:
                    bm.select_mode = {'FACE'}
                except Exception:
                    pass
                uv_lay = bm.loops.layers.uv.get(uv_layer_name) or bm.loops.layers.uv.active
                for v in bm.verts:
                    v.select = False
                for e in bm.edges:
                    e.select = False
                for f in bm.faces:
                    sel = f.index in tile_faces
                    f.select = sel
                    if uv_lay is not None:
                        for loop in f.loops:
                            if hasattr(loop, "uv_select_vert"):
                                loop.uv_select_vert = sel
                            if hasattr(loop, "uv_select_edge"):
                                loop.uv_select_edge = sel
                            uv_data = loop[uv_lay]
                            if hasattr(uv_data, "select"):
                                uv_data.select = sel
                            if hasattr(uv_data, "select_edge"):
                                uv_data.select_edge = sel
                bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)

                used_blender_pack = False
                with uv_editor_override() as has_uv_editor:
                    try:
                        bpy.ops.uv.pack_islands(
                            margin=island_margin,
                            scale=pack_scale_arg,
                            rotate=True,
                            shape_method='CONCAVE',
                            rotate_method='ANY',
                        )
                        used_blender_pack = True
                    except TypeError:
                        try:
                            bpy.ops.uv.pack_islands(
                                margin=island_margin,
                                scale=pack_scale_arg,
                                rotate=True,
                            )
                            used_blender_pack = True
                        except TypeError:
                            bpy.ops.uv.pack_islands(margin=island_margin)
                            used_blender_pack = True
                    except RuntimeError:
                        used_blender_pack = False
                        del has_uv_editor

                if used_blender_pack:
                    packed_tiles += 1
                    by_tile[tile] = (tile_records, False)
                else:
                    by_tile[tile] = (tile_records, True)

    try:
        if tool_settings is not None and hasattr(tool_settings, "use_uv_select_sync"):
            try:
                tool_settings.use_uv_select_sync = False
            except Exception:
                pass
        if tool_settings is not None and hasattr(tool_settings, "mesh_select_mode"):
            try:
                tool_settings.mesh_select_mode = (False, False, True)
            except Exception:
                pass

        _run_blender_pack_tiles(ordered_tiles)
    except Exception as exc:
        if report:
            report("WARNING", f"Native per-tile pack fallback triggered: {exc}")
        for tile in ordered_tiles:
            val = by_tile[tile]
            if isinstance(val, list):
                by_tile[tile] = (val, True)
    finally:
        if tool_settings is not None:
            if prev_sync is not None and hasattr(tool_settings, "use_uv_select_sync"):
                try:
                    tool_settings.use_uv_select_sync = prev_sync
                except Exception:
                    pass
            if prev_select_mode is not None and hasattr(tool_settings, "mesh_select_mode"):
                try:
                    tool_settings.mesh_select_mode = prev_select_mode
                except Exception:
                    pass

    target = mesh.uv_layers.get(uv_layer_name) if getattr(mesh, "uv_layers", None) is not None else target
    if target is None:
        return packed_tiles

    box_pad = (pad, pad, 1.0 - pad, 1.0 - pad)

    # Pre-clamp any single island whose minimum rotated UV span exceeds the tile
    # usable span (`target_span`); no tile split can prevent single-island straddling.
    if preserve_scale and (preserve_px_m or auto_spill):
        from .orientation import min_area_angle
        uv_flat_pre = read_all_uvs(target, loop_count)
        ranges_pre = bulk_loop_ranges(mesh, len(polygons))
        clamped_any = False
        safe_cap = target_span * 0.94
        for tile in ordered_tiles:
            tile_records, _ = by_tile[tile]
            for rec in tile_records:
                faces = rec.get("faces", ())
                _a3d, _auv, cu, cv, lis = _compute_island_uv_metrics(
                    mesh, target, faces, world_areas,
                    uv_flat=uv_flat_pre, ranges=ranges_pre,
                )
                if not lis:
                    continue
                if uv_flat_pre is not None:
                    pts = [(float(uv_flat_pre[li * 2]), float(uv_flat_pre[li * 2 + 1])) for li in lis]
                else:
                    pts = [uv for li in lis for uv in (loop_uv(target, li),) if uv is not None]
                if not pts:
                    continue
                unrot_span = max(
                    max(p[0] for p in pts) - min(p[0] for p in pts),
                    max(p[1] for p in pts) - min(p[1] for p in pts),
                )
                ang, _ab, _aa = min_area_angle(pts)
                if abs(ang) > 1e-6:
                    ca, sa = math.cos(ang), math.sin(ang)
                    rpts = [((p[0] - cu) * ca - (p[1] - cv) * sa, (p[0] - cu) * sa + (p[1] - cv) * ca) for p in pts]
                    rot_span = max(
                        max(p[0] for p in rpts) - min(p[0] for p in rpts),
                        max(p[1] for p in rpts) - min(p[1] for p in rpts),
                    )
                else:
                    rot_span = unrot_span
                best_span = min(unrot_span, rot_span)
                if best_span > safe_cap and best_span > 1e-9:
                    sc = safe_cap / best_span
                    for li in lis:
                        if uv_flat_pre is not None:
                            uv_flat_pre[li * 2] = cu + (float(uv_flat_pre[li * 2]) - cu) * sc
                            uv_flat_pre[li * 2 + 1] = cv + (float(uv_flat_pre[li * 2 + 1]) - cv) * sc
                        else:
                            uv = loop_uv(target, li)
                            if uv is not None:
                                set_loop_uv(target, li, cu + (uv[0] - cu) * sc, cv + (uv[1] - cv) * sc)
                    clamped_any = True
                    if report:
                        report(
                            "WARNING",
                            f"Island {rec.get('id')} exceeds single tile at target px/m; clamped to fit tile.",
                        )
        if clamped_any:
            if uv_flat_pre is not None:
                write_all_uvs(target, uv_flat_pre)
            if hasattr(mesh, "update"):
                mesh.update()

    # Run bitmask fallback in Object Mode for any tile where Blender pack failed
    overflowed_tiles = set()
    for tile in list(ordered_tiles):
        tile_records, needs_fallback = by_tile[tile]
        if needs_fallback:
            ok_bm = _shelf_pack_tile(
                mesh, target, tile_records, island_margin,
                preserve_scale=preserve_scale, box=box_pad, grid_size=grid_size,
            )
            if ok_bm:
                packed_tiles += 1
            else:
                overflowed_tiles.add(tile)
                if not auto_spill and preserve_scale and not preserve_px_m:
                    _shelf_pack_tile(
                        mesh, target, tile_records, island_margin,
                        preserve_scale=False, box=box_pad, grid_size=grid_size,
                    )
                    packed_tiles += 1

    # Auto-spill overflowing multi-island tiles using maximal-fit subset + spill
    if auto_spill and preserve_scale:
        from . import packer
        uv_flat_sp = read_all_uvs(target, loop_count)
        ranges_sp = bulk_loop_ranges(mesh, len(polygons))
        used_tiles = set(by_tile.keys())

        def _next_tile():
            idx = 0
            while True:
                pos = tile_position(idx)
                if pos not in used_tiles:
                    used_tiles.add(pos)
                    return pos
                idx += 1

        pending = list(sorted(by_tile.keys()))
        max_rounds = max(16, len(island_analysis.islands or []) * 2)
        rounds = 0
        while pending and rounds < max_rounds:
            rounds += 1
            tile = pending.pop(0)
            tile_records, _ = by_tile[tile]
            if not tile_records:
                continue
            tile_faces = [fidx for rec in tile_records for fidx in rec.get("faces", ())]
            mn_u, mn_v, mx_u, mx_v, lis = _tile_uv_bounds(
                mesh, target, tile_faces, uv_flat=uv_flat_sp, ranges=ranges_sp
            )
            out_of_box = (
                not lis
                or mn_u < pad - 1e-4
                or mx_u > 1.0 - pad + 1e-4
                or mn_v < pad - 1e-4
                or mx_v > 1.0 - pad + 1e-4
            )
            if tile not in overflowed_tiles and not out_of_box:
                continue

            if len(tile_records) == 1:
                ok_single = packer.bitmask_pack_islands(
                    mesh, target, tile_records,
                    margin_uv=island_margin, rotation_mode='ANY',
                    respect_pinned_uvs=False, grid_size=grid_size,
                    box=box_pad, preserve_scale=True,
                ).ok
                if not ok_single:
                    packer.bitmask_pack_islands(
                        mesh, target, tile_records,
                        margin_uv=island_margin, rotation_mode='ANY',
                        respect_pinned_uvs=False, grid_size=grid_size,
                        box=box_pad, preserve_scale=False,
                    )
                    if report:
                        report(
                            "WARNING",
                            f"Island {tile_records[0].get('id')} exceeds single tile at target px/m; clamped to fit tile.",
                        )
                overflowed_tiles.discard(tile)
                uv_flat_sp = read_all_uvs(target, loop_count)
                continue

            sorted_recs = sorted(
                tile_records,
                key=lambda r: (
                    -_compute_island_uv_metrics(
                        mesh, target, r.get("faces", ()), world_areas,
                        uv_flat=uv_flat_sp, ranges=ranges_sp,
                    )[1],
                    int(r.get("id", 0) or 0),
                ),
            )
            # Binary search largest fitting prefix [0:k] in box_pad
            lo, hi = 1, len(sorted_recs)
            best_k = 0
            while lo <= hi:
                mid = (lo + hi) // 2
                res_try = packer.bitmask_pack_islands(
                    mesh, target, sorted_recs[:mid],
                    margin_uv=island_margin, rotation_mode='ANY',
                    respect_pinned_uvs=False, grid_size=grid_size,
                    box=box_pad, preserve_scale=True,
                )
                if res_try.ok:
                    best_k = mid
                    lo = mid + 1
                else:
                    hi = mid - 1

            if best_k == 0:
                best_k = 1
                packer.bitmask_pack_islands(
                    mesh, target, sorted_recs[:1],
                    margin_uv=island_margin, rotation_mode='ANY',
                    respect_pinned_uvs=False, grid_size=grid_size,
                    box=box_pad, preserve_scale=False,
                )
                if report:
                    report(
                        "WARNING",
                        f"Island {sorted_recs[0].get('id')} exceeds single tile at target px/m; clamped to fit tile.",
                    )
            else:
                packer.bitmask_pack_islands(
                    mesh, target, sorted_recs[:best_k],
                    margin_uv=island_margin, rotation_mode='ANY',
                    respect_pinned_uvs=False, grid_size=grid_size,
                    box=box_pad, preserve_scale=True,
                )

            stay_recs = sorted_recs[:best_k]
            move_recs = sorted_recs[best_k:]
            by_tile[tile] = (stay_recs, False)
            overflowed_tiles.discard(tile)
            if move_recs:
                new_t = _next_tile()
                by_tile[new_t] = (move_recs, False)
                for mr in move_recs:
                    assignments[mr.get("id")] = new_t
                ok_new = packer.bitmask_pack_islands(
                    mesh, target, move_recs,
                    margin_uv=island_margin, rotation_mode='ANY',
                    respect_pinned_uvs=False, grid_size=grid_size,
                    box=box_pad, preserve_scale=True,
                ).ok
                if not ok_new:
                    overflowed_tiles.add(new_t)
                pending.append(new_t)
                packed_tiles += 1

            uv_flat_sp = read_all_uvs(target, loop_count)

        ordered_tiles = sorted(by_tile.keys())

    # ------------------------------------------------------------------
    # Post-pack bounds & cross-tile parity safety pass
    # ------------------------------------------------------------------
    tile_stats = []
    uv_flat = read_all_uvs(target, loop_count)
    ranges = bulk_loop_ranges(mesh, len(polygons))

    for tile in ordered_tiles:
        tile_records, _ = by_tile[tile]
        tile_faces = [fidx for rec in tile_records for fidx in rec.get("faces", ())]
        mn_u, mn_v, mx_u, mx_v, lis = _tile_uv_bounds(
            mesh, target, tile_faces, uv_flat=uv_flat, ranges=ranges
        )
        if not lis or mn_u == float("inf"):
            continue
        span = max(mx_u - mn_u, mx_v - mn_v, 1e-9)
        tile_stats.append((tile, tile_faces, mn_u, mn_v, mx_u, mx_v, span, lis))

    if tile_stats:
        if preserve_px_m:
            # Preserve physical px/m inside [pad, 1-pad]^2; if any tile still
            # exceeds target_span, clamp/fit uniformly into [pad, 1-pad]^2 so
            # straddle == 0 is strictly guaranteed.
            for _tile, _tf, mn_u, mn_v, mx_u, mx_v, span, lis in tile_stats:
                cu = (mn_u + mx_u) * 0.5
                cv = (mn_v + mx_v) * 0.5
                scale = min(1.0, target_span / span) if span > target_span else 1.0
                if scale < 1.0 - 1e-6 or abs(0.5 - cu) > 1e-6 or abs(0.5 - cv) > 1e-6:
                    for li in lis:
                        if uv_flat is not None:
                            u = float(uv_flat[li * 2])
                            v = float(uv_flat[li * 2 + 1])
                            uv_flat[li * 2] = 0.5 + (u - cu) * scale
                            uv_flat[li * 2 + 1] = 0.5 + (v - cv) * scale
                        else:
                            uv = loop_uv(target, li)
                            if uv is not None:
                                set_loop_uv(
                                    target, li,
                                    0.5 + (uv[0] - cu) * scale,
                                    0.5 + (uv[1] - cv) * scale,
                                )
        elif not preserve_scale:
            # Independent per-tile fill into [pad, 1 - pad]^2
            for _tile, _tf, mn_u, mn_v, mx_u, mx_v, span, lis in tile_stats:
                scale = target_span / span
                cu = (mn_u + mx_u) * 0.5
                cv = (mn_v + mx_v) * 0.5
                for li in lis:
                    if uv_flat is not None:
                        u = float(uv_flat[li * 2])
                        v = float(uv_flat[li * 2 + 1])
                        uv_flat[li * 2] = 0.5 + (u - cu) * scale
                        uv_flat[li * 2 + 1] = 0.5 + (v - cv) * scale
                    else:
                        uv = loop_uv(target, li)
                        if uv is not None:
                            set_loop_uv(
                                target, li,
                                0.5 + (uv[0] - cu) * scale,
                                0.5 + (uv[1] - cv) * scale,
                            )
        else:
            # Cross-tile uniform safety rescale so no tile exceeds [pad, 1-pad]^2
            max_span = max(item[6] for item in tile_stats)
            s_safe = min(1.0, target_span / max_span) if max_span > target_span else 1.0
            for _tile, _tf, mn_u, mn_v, mx_u, mx_v, _span, lis in tile_stats:
                cu = (mn_u + mx_u) * 0.5
                cv = (mn_v + mx_v) * 0.5
                for li in lis:
                    if uv_flat is not None:
                        u = float(uv_flat[li * 2])
                        v = float(uv_flat[li * 2 + 1])
                        uv_flat[li * 2] = 0.5 + (u - cu) * s_safe
                        uv_flat[li * 2 + 1] = 0.5 + (v - cv) * s_safe
                    else:
                        uv = loop_uv(target, li)
                        if uv is not None:
                            set_loop_uv(
                                target, li,
                                0.5 + (uv[0] - cu) * s_safe,
                                0.5 + (uv[1] - cv) * s_safe,
                            )

            # Final cross-tile TD parity verification using world areas
            if len(tile_stats) > 1 and uv_flat is not None:
                densities = {}
                for tile, tile_faces, *_rest in tile_stats:
                    a3d, auv, _cu, _cv, _lis = _compute_island_uv_metrics(
                        mesh, target, tile_faces, world_areas,
                        uv_flat=uv_flat, ranges=ranges,
                    )
                    if a3d > 1e-12 and auv > 1e-12:
                        densities[tile] = math.sqrt(auv / a3d)
                if len(densities) > 1:
                    min_d = min(densities.values())
                    for tile, _tf, _mnu, _mnv, _mxu, _mxv, _sp, lis in tile_stats:
                        d_t = densities.get(tile)
                        if d_t and d_t > min_d * (1.0 + 1e-4):
                            s_eq = min_d / d_t
                            for li in lis:
                                uv_flat[li * 2] = 0.5 + (float(uv_flat[li * 2]) - 0.5) * s_eq
                                uv_flat[li * 2 + 1] = 0.5 + (float(uv_flat[li * 2 + 1]) - 0.5) * s_eq

        if uv_flat is not None:
            write_all_uvs(target, uv_flat)
        if hasattr(mesh, "update"):
            mesh.update()

    return packed_tiles


def offset_islands(mesh, uv_layer, island_analysis, assignments, report=None):
    """
    Moves each island into its assigned tile.

    Islands are assumed to be packed into 0-1 already, so this adds the tile
    index to every coordinate. An island that is not in 0-1 is moved by the
    same amount anyway rather than being normalised: silently rescaling
    someone's layout is worse than leaving it visibly in the wrong place.

    Returns the number of islands moved.
    """
    islands = getattr(island_analysis, "islands", None) or []
    if not islands or uv_layer is None or not assignments:
        return 0

    polygons = mesh.polygons
    loop_count = len(mesh.loops)
    moved = 0

    for record in islands:
        island_id = record.get("id")
        target = assignments.get(island_id)

        if target is None:
            continue

        tile_u, tile_v = target
        if tile_u == 0 and tile_v == 0:
            # Tile 1001 is where everything already is.
            continue

        for fidx in record.get("faces", ()):
            if not (0 <= fidx < len(polygons)):
                continue

            start, end = polygon_loop_range(polygons[fidx])
            for i in range(start, min(end, loop_count)):
                uv = loop_uv(uv_layer, i)
                if uv is not None:
                    set_loop_uv(uv_layer, i, uv[0] + tile_u, uv[1] + tile_v)

        moved += 1

    if moved and hasattr(mesh, "update"):
        mesh.update()

    if report and moved:
        report("INFO", f"Moved {moved} islands into their UDIM tiles.")

    return moved


def apply(mesh, uv_layer, island_analysis, material_analysis, settings,
          report=None, obj=None, margin_uv=None, preserve_scale=True,
          preserve_px_m=False, auto_spill=None, min_tiles=1):
    """
    Assigns tiles, optionally packs per tile, and moves the islands. Returns a UDIMResult.
    """
    result = UDIMResult()

    def say(level, message):
        result.messages.append(message)
        if report:
            report(level, message)

    if uv_layer is None or island_analysis is None or not island_analysis.ok:
        say("WARNING", "UDIM skipped: no usable UV layer or island analysis.")
        return result

    try:
        max_tiles = max(2, int(getattr(settings, "udim_max_tiles", 20) or 20), int(min_tiles or 1))
    except (TypeError, ValueError):
        max_tiles = 20

    spill = (
        bool(getattr(settings, "udim_auto_spill", False))
        if auto_spill is None else bool(auto_spill)
    )
    raw_rules = str(getattr(settings, "udim_material_rules", "") or "")
    rules = parse_material_tile_rules(raw_rules) if raw_rules.strip() else []

    if rules:
        assignments = assign_with_rules(
            island_analysis, material_analysis, rules,
            max_tiles=max_tiles, auto_spill=spill,
        )
        mode = "rules"
    else:
        assignments = assign_by_material(
            island_analysis, material_analysis, max_tiles=max_tiles
        )
        mode = "material"

        if len(set(assignments.values())) < 2 or (preserve_px_m and len(set(assignments.values())) < int(min_tiles or 1)):
            islands = getattr(island_analysis, "islands", None) or []
            if len(islands) >= 2 and max_tiles >= 2:
                assignments = assign_balanced(
                    island_analysis, max_tiles=max_tiles
                )
                mode = "balanced"

    if not assignments or (len(set(assignments.values())) < 2 and not rules and not spill):
        say(
            "INFO",
            "UDIM skipped: fewer than two islands or materials available for multi-tile layout."
        )
        return result

    if obj is not None:
        uv_name = getattr(uv_layer, "name", None) or str(
            getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV"
        )
        m_uv = 0.005 if margin_uv is None else float(margin_uv)
        try:
            grid_size = int(getattr(settings, "pack_grid_size", 512) or 512)
        except (TypeError, ValueError):
            grid_size = 512
        pack_per_tile(
            obj, uv_name, island_analysis, assignments, m_uv,
            preserve_scale=preserve_scale, report=report,
            preserve_px_m=preserve_px_m, auto_spill=spill, grid_size=grid_size,
        )
        refreshed = MinimalUVExecutor.get_uv_layer(mesh, uv_name)
        if refreshed is not None:
            uv_layer = refreshed

    tiles = set(assignments.values())
    result.mode = mode
    result.assignments = assignments
    result.tiles = len(tiles)

    counts = {}
    for tile in assignments.values():
        counts[tile] = counts.get(tile, 0) + 1
    result.per_tile_counts = dict(sorted(counts.items()))

    result.moved_islands = offset_islands(
        mesh, uv_layer, island_analysis, assignments, report=None
    )

    numbers = result.tile_numbers()
    if numbers:
        say(
            "INFO",
            f"UDIM ({mode}): {result.tiles} tiles ({numbers[0]}-{numbers[-1]}), "
            f"{result.moved_islands} islands moved. Name textures with a <UDIM> "
            "token so the renderer picks the right one."
        )

    return result
