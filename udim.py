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

import math

import bpy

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


def _shelf_pack_tile(mesh, uv_layer, tile_records, margin_uv):
    """
    Pure-Python deterministic 2D shelf packer for one UDIM tile into [0, 1]^2.
    """
    polygons = mesh.polygons
    loop_count = len(mesh.loops)
    gap = max(1e-4, float(margin_uv))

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
        return

    items.sort(key=lambda it: (-it[5], -it[4], int(it[0] or 0)))
    total_box_area = sum((it[4] + gap) * (it[5] + gap) for it in items)
    max_w = max(it[4] for it in items)
    target_w = max(max_w + gap, math.sqrt(total_box_area) * 1.05)

    cur_x = gap
    cur_y = gap
    shelf_h = 0.0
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
                set_loop_uv(uv_layer, li, uv[0] + du, uv[1] + dv)
        cur_x += w + gap
        if h > shelf_h:
            shelf_h = h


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


def pack_per_tile(obj, uv_layer_name, island_analysis, assignments, margin_uv,
                  preserve_scale=True, report=None):
    """
    Packs each UDIM tile's assigned islands independently into [0, 1]^2
    before tile offsets are applied.

    Uses Blender's `uv.pack_islands` when available and falls back to a
    deterministic 2D shelf packer when the UV editor operator is unavailable.
    Clamps/scales tile coordinates strictly inside [pad, 1 - pad] so no face
    straddles tile borders. Returns the number of tiles packed.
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
    polygons = mesh.polygons
    packed_tiles = 0
    ordered_tiles = sorted(by_tile.keys())

    # Try Blender's native packer per tile first; fall back per tile to the
    # deterministic shelf packer if the UV operator fails poll() headless.
    scene = getattr(bpy.context, "scene", None)
    tool_settings = getattr(scene, "tool_settings", None)
    prev_sync = getattr(tool_settings, "use_uv_select_sync", None)
    prev_select_mode = None
    if tool_settings is not None and hasattr(tool_settings, "mesh_select_mode"):
        try:
            prev_select_mode = tuple(bool(m) for m in tool_settings.mesh_select_mode)
        except Exception:
            prev_select_mode = None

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

        with MinimalUVExecutor._edit_mode(obj):
            for tile in ordered_tiles:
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
                    # Always pass scale=True so Blender packs each tile's subset
                    # tightly into [0, 1]^2 instead of leaving islands scattered
                    # from the full-mesh layout; cross-tile texel density
                    # uniformity (preserve_scale=True) is enforced afterwards.
                    try:
                        bpy.ops.uv.pack_islands(
                            margin=island_margin,
                            scale=True,
                            rotate=True,
                            shape_method='CONCAVE',
                            rotate_method='ANY',
                        )
                        used_blender_pack = True
                    except TypeError:
                        try:
                            bpy.ops.uv.pack_islands(
                                margin=island_margin,
                                scale=True,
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
                else:
                    # Leave Edit Mode temporarily or mark for pure-Python shelf pack
                    by_tile[tile] = (tile_records, True)
                    continue
                by_tile[tile] = (tile_records, False)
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

    # Re-fetch UV layer reference after leaving Edit Mode (Blender reallocates
    # loop customdata pointers across mode transitions).
    target = mesh.uv_layers.get(uv_layer_name) if getattr(mesh, "uv_layers", None) is not None else target
    if target is None:
        return packed_tiles

    # Run deterministic shelf-packer in Object Mode for any tile that fell back
    for tile in ordered_tiles:
        tile_records, needs_shelf = by_tile[tile]
        if needs_shelf:
            _shelf_pack_tile(mesh, target, tile_records, island_margin)
            packed_tiles += 1

    # Uniformly fit each packed tile into [pad, 1 - pad]^2 so no face
    # straddles tile borders, then equalize texel density across tiles when
    # preserve_scale=True by downscaling looser tiles to the bottleneck tile.
    pad = max(0.002, min(0.02, island_margin if island_margin > 0 else 0.005))
    target_span = max(0.1, 1.0 - 2.0 * pad)

    tile_stats = []
    loop_count = len(mesh.loops)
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

        if preserve_scale and len(tile_stats) > 1 and uv_flat is not None:
            densities = {}
            starts, totals = ranges if ranges is not None else (None, None)
            for tile, tile_faces, *_rest in tile_stats:
                a3d = 0.0
                auv = 0.0
                for fidx in tile_faces:
                    if not (0 <= fidx < len(polygons)):
                        continue
                    a3d += max(0.0, float(getattr(polygons[fidx], "area", 0.0)))
                    if starts is not None and totals is not None:
                        s_i = int(starts[fidx])
                        e_i = s_i + int(totals[fidx])
                    else:
                        s_i, e_i = polygon_loop_range(polygons[fidx])
                    n_i = min(e_i, loop_count) - s_i
                    if n_i >= 3:
                        acc = 0.0
                        for k in range(n_i):
                            i0 = (s_i + k) * 2
                            i1 = (s_i + ((k + 1) % n_i)) * 2
                            acc += (
                                float(uv_flat[i0]) * float(uv_flat[i1 + 1])
                                - float(uv_flat[i1]) * float(uv_flat[i0 + 1])
                            )
                        auv += 0.5 * abs(acc)
                if a3d > 1e-12 and auv > 1e-12:
                    densities[tile] = math.sqrt(auv / a3d)
            if len(densities) > 1:
                min_d = min(densities.values())
                for tile, _tf, _mnu, _mnv, _mxu, _mxv, _sp, lis in tile_stats:
                    d_t = densities.get(tile)
                    if d_t and d_t > min_d * (1.0 + 1e-5):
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
          report=None, obj=None, margin_uv=None, preserve_scale=True):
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
        max_tiles = max(2, int(getattr(settings, "udim_max_tiles", 20) or 20))
    except (TypeError, ValueError):
        max_tiles = 20

    assignments = assign_by_material(
        island_analysis, material_analysis, max_tiles=max_tiles
    )
    mode = "material"

    if len(set(assignments.values())) < 2:
        islands = getattr(island_analysis, "islands", None) or []
        if len(islands) >= 2 and max_tiles >= 2:
            assignments = assign_balanced(
                island_analysis, max_tiles=max_tiles
            )
            mode = "balanced"

    if not assignments or len(set(assignments.values())) < 2:
        say(
            "INFO",
            "UDIM skipped: fewer than two islands or materials available for multi-tile layout."
        )
        return result

    tiles = set(assignments.values())
    result.mode = mode
    result.assignments = assignments
    result.tiles = len(tiles)

    counts = {}
    for tile in assignments.values():
        counts[tile] = counts.get(tile, 0) + 1
    result.per_tile_counts = dict(sorted(counts.items()))

    if obj is not None:
        uv_name = getattr(uv_layer, "name", None) or str(
            getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV"
        )
        m_uv = 0.005 if margin_uv is None else float(margin_uv)
        pack_per_tile(
            obj, uv_name, island_analysis, assignments, m_uv,
            preserve_scale=preserve_scale, report=report,
        )
        refreshed = MinimalUVExecutor.get_uv_layer(mesh, uv_name)
        if refreshed is not None:
            uv_layer = refreshed

    result.moved_islands = offset_islands(
        mesh, uv_layer, island_analysis, assignments, report=None
    )

    numbers = result.tile_numbers()
    say(
        "INFO",
        f"UDIM ({mode}): {result.tiles} tiles ({numbers[0]}-{numbers[-1]}), "
        f"{result.moved_islands} islands moved. Name textures with a <UDIM> "
        "token so the renderer picks the right one."
    )

    return result
