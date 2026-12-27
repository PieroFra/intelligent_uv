# pylint: disable=invalid-name
"""
Intelligent UV Mapping — TEXEL DENSITY NORMALIZER

Texel density normalization across islands.
"""

import math

try:
    import bpy
except Exception:  # pragma: no cover - bpy ships with Blender
    bpy = None

from .mesh_analysis import compute_world_face_areas
from .uv_executor import MinimalUVExecutor
from .utils import (
    bulk_loop_ranges,
    loop_uv,
    polygon_loop_range,
    read_all_uvs,
    set_loop_uv,
    write_all_uvs,
)


# =============================================================================
# 11. TEXEL DENSITY NORMALIZER — Step 7
# =============================================================================

def world_area(obj):
    """
    Total face area of a mesh object in world space.

    Returns 0.0 for anything that is not a mesh object.
    """
    if not obj or getattr(obj, "type", None) != 'MESH':
        return 0.0

    mesh = obj.data
    if mesh is None:
        return 0.0

    matrix = getattr(obj, "matrix_world", None)
    areas = compute_world_face_areas(mesh, matrix)
    if areas:
        return max(0.0, float(sum(areas)))

    vertices = mesh.vertices
    total = 0.0

    for polygon in mesh.polygons:
        indices = polygon.vertices
        if len(indices) < 3:
            continue

        try:
            points = [matrix @ vertices[int(i)].co if matrix is not None else vertices[int(i)].co for i in indices]
        except Exception:
            continue

        # Fan triangulation from the first corner, so n-gons are handled
        # without depending on a triangulation modifier.
        ax, ay, az = points[0]
        for k in range(1, len(points) - 1):
            bx, by, bz = points[k]
            cx, cy, cz = points[k + 1]

            ux, uy, uz = bx - ax, by - ay, bz - az
            vx, vy, vz = cx - ax, cy - ay, cz - az
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            total += 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)

    return max(0.0, total)


def _mesh_identity_key(obj):
    mesh = getattr(obj, "data", None)
    if mesh is not None:
        as_ptr = getattr(mesh, "as_pointer", None)
        if callable(as_ptr):
            try:
                return ("ptr", int(as_ptr()))
            except Exception:
                pass
        return ("id", id(mesh))
    return ("obj", id(obj))


def global_target_density(objects, coverage=1.0, policy='FIRST_INSTANCE', active_object=None):
    """
    Shared texel density target for a set of objects.

    Linked instances sharing a mesh datablock are grouped and evaluated once
    using `policy`:
      - 'FIRST_INSTANCE' (default): first instance encountered
      - 'MAX_SCALE_INSTANCE': instance with largest world-space surface area
      - 'ACTIVE_INSTANCE': currently active object if in the group, else first
      - 'AVERAGE_INSTANCES': mean world-space area across instances

    The densest unique mesh fills the unit square at `coverage`, so every other
    mesh is scaled down instead of being packed at its own density.
    Returns a dict: {"ok", "target_density", "max_area", "objects", "meshes"}.
    """
    try:
        cov = float(coverage)
    except Exception:
        cov = 1.0

    if cov <= 1e-12:
        cov = 1.0

    policy_norm = str(policy or 'FIRST_INSTANCE').upper()
    if policy_norm not in (
        'FIRST_INSTANCE', 'MAX_SCALE_INSTANCE', 'ACTIVE_INSTANCE', 'AVERAGE_INSTANCES'
    ):
        policy_norm = 'FIRST_INSTANCE'

    if active_object is None and bpy is not None:
        try:
            ctx = getattr(bpy, "context", None)
            vl = getattr(ctx, "view_layer", None) if ctx is not None else None
            active_object = getattr(getattr(vl, "objects", None), "active", None)
            if active_object is None and ctx is not None:
                active_object = getattr(ctx, "active_object", None)
        except Exception:
            active_object = None

    groups = {}
    order = []
    for obj in (objects or []):
        if obj is None:
            continue
        key = _mesh_identity_key(obj)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(obj)

    max_area = 0.0
    valid = 0

    for key in order:
        group = groups[key]
        area = 0.0
        if policy_norm == 'MAX_SCALE_INSTANCE':
            areas = [world_area(o) for o in group]
            pos = [a for a in areas if a > 1e-12]
            area = max(pos) if pos else 0.0
        elif policy_norm == 'ACTIVE_INSTANCE':
            chosen = next((o for o in group if o is active_object), group[0])
            area = world_area(chosen)
        elif policy_norm == 'AVERAGE_INSTANCES':
            areas = [world_area(o) for o in group]
            pos = [a for a in areas if a > 1e-12]
            area = (sum(pos) / float(len(pos))) if pos else 0.0
        else:
            area = world_area(group[0])

        if area <= 1e-12:
            continue
        valid += 1
        max_area = max(max_area, area)

    if valid == 0 or max_area <= 1e-12:
        return {
            "ok": False,
            "target_density": 0.0,
            "max_area": 0.0,
            "objects": 0,
            "meshes": 0,
        }

    return {
        "ok": True,
        "target_density": cov / max_area,
        "max_area": max_area,
        "objects": valid,
        "meshes": valid,
    }


def _shoelace_area_2d(pts):
    n = len(pts)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        u0, v0 = pts[i]
        u1, v1 = pts[(i + 1) % n]
        acc += u0 * v1 - u1 * v0
    return 0.5 * abs(acc)


def _measure_faces_uv_area_and_centroid(mesh, uv_layer, faces, uv_flat=None, ranges=None):
    polygons = getattr(mesh, "polygons", ())
    loop_count = len(getattr(mesh, "loops", ()))
    uv_area = 0.0
    sum_u = 0.0
    sum_v = 0.0
    uv_count = 0

    for fidx in faces:
        if not (0 <= fidx < len(polygons)):
            continue
        if uv_flat is not None and ranges is not None:
            start = int(ranges[0][fidx])
            end = min(start + int(ranges[1][fidx]), loop_count)
            pts = [
                (float(uv_flat[li * 2]), float(uv_flat[li * 2 + 1]))
                for li in range(start, end)
            ]
        else:
            start, end = polygon_loop_range(polygons[fidx])
            pts = []
            for li in range(start, min(end, loop_count)):
                uv = loop_uv(uv_layer, li)
                if uv is not None:
                    pts.append(uv)

        if len(pts) >= 3 and all(math.isfinite(u) and math.isfinite(v) for u, v in pts):
            uv_area += _shoelace_area_2d(pts)
        for u, v in pts:
            if math.isfinite(u) and math.isfinite(v):
                sum_u += u
                sum_v += v
                uv_count += 1

    cu = (sum_u / float(uv_count)) if uv_count else 0.0
    cv = (sum_v / float(uv_count)) if uv_count else 0.0
    return uv_area, cu, cv


def measure_texel_density_px_m(obj, uv_layer, faces, resolution_px, unit_scale=1.0, unit='PX_M'):
    """
    Measures area-weighted physical texel density over `faces` in world space.

    Formula:
      TD_px_m = resolution_px * sqrt(sum(A_UV) / (sum(A_3D_world) * unit_scale^2))
      TD_px_cm = TD_px_m * 0.01
    """
    if obj is None or getattr(obj, "type", None) != 'MESH' or uv_layer is None:
        return 0.0

    mesh = getattr(obj, "data", None)
    if mesh is None:
        return 0.0

    polygons = getattr(mesh, "polygons", ())
    face_count = len(polygons)
    if face_count == 0:
        return 0.0

    face_list = list(range(face_count)) if faces is None else [int(f) for f in faces if 0 <= int(f) < face_count]
    if not face_list:
        return 0.0

    world_areas = compute_world_face_areas(mesh, getattr(obj, "matrix_world", None))
    if not world_areas or len(world_areas) != face_count:
        return 0.0

    a_3d = sum(max(0.0, float(world_areas[f])) for f in face_list)
    if a_3d <= 1e-12:
        return 0.0

    loop_count = len(getattr(mesh, "loops", ()))
    uv_flat = read_all_uvs(uv_layer, loop_count)
    ranges = bulk_loop_ranges(mesh, face_count)
    a_uv, _cu, _cv = _measure_faces_uv_area_and_centroid(
        mesh, uv_layer, face_list, uv_flat=uv_flat, ranges=ranges
    )
    if a_uv <= 1e-12:
        return 0.0

    try:
        res = max(1.0, float(resolution_px or 2048.0))
    except (TypeError, ValueError):
        res = 2048.0
    try:
        u_scale = max(1e-9, float(unit_scale or 1.0))
    except (TypeError, ValueError):
        u_scale = 1.0

    td_m = res * math.sqrt(a_uv / (a_3d * (u_scale * u_scale)))
    if str(unit or 'PX_M').upper() == 'PX_CM':
        return td_m * 0.01
    return td_m


def apply_target_td_px_m(
    obj,
    island_analysis,
    target_td,
    resolution_px,
    unit_scale=1.0,
    unit='PX_M',
    uv_layer_name=None,
    target_coverage=0.95,
    allow_udim_overflow=False,
    island_ids=None,
):
    """
    Scales islands to an explicit physical texel density (`px/m` or `px/cm`).

    Never silently shrinks `px/m` on overflow: returns `overflow_ratio > 1.0`
    and `required_tiles` so callers can warn or trigger automatic UDIM spill.
    Returns {"ok", "message", "scaled_islands", "overflow_ratio", "required_tiles"}.
    """
    if not obj or getattr(obj, "type", None) != 'MESH':
        return {
            "ok": False,
            "message": "Invalid object.",
            "scaled_islands": 0,
            "overflow_ratio": 0.0,
            "required_tiles": 1,
        }

    if not island_analysis or not getattr(island_analysis, "ok", False):
        return {
            "ok": False,
            "message": "Island analysis unavailable or invalid.",
            "scaled_islands": 0,
            "overflow_ratio": 0.0,
            "required_tiles": 1,
        }

    mesh = obj.data
    uv_name = str(uv_layer_name or "SmartUV")
    uv_layer = MinimalUVExecutor.get_uv_layer(mesh, uv_name)
    if uv_layer is None:
        return {
            "ok": False,
            "message": f"No UV layer found ('{uv_name}').",
            "scaled_islands": 0,
            "overflow_ratio": 0.0,
            "required_tiles": 1,
        }

    islands = getattr(island_analysis, "islands", None) or []
    if not islands:
        return {
            "ok": True,
            "message": "No islands to scale.",
            "scaled_islands": 0,
            "overflow_ratio": 0.0,
            "required_tiles": 1,
        }

    unit_norm = str(unit or 'PX_M').upper()
    unit_label = "px/cm" if unit_norm == 'PX_CM' else "px/m"
    try:
        td_val = max(1e-6, float(target_td))
    except (TypeError, ValueError):
        return {
            "ok": False,
            "message": "Invalid target texel density.",
            "scaled_islands": 0,
            "overflow_ratio": 0.0,
            "required_tiles": 1,
        }

    td_m = td_val * 100.0 if unit_norm == 'PX_CM' else td_val
    res = max(1.0, float(resolution_px or 2048.0))
    u_scale = max(1e-9, float(unit_scale or 1.0))

    # UV area per world Blender-unit^2
    desired_density = ((td_m / res) ** 2) * (u_scale * u_scale)

    polygons = mesh.polygons
    face_count = len(polygons)
    loop_count = len(mesh.loops)
    world_areas = compute_world_face_areas(mesh, getattr(obj, "matrix_world", None))
    if not world_areas or len(world_areas) != face_count:
        return {
            "ok": False,
            "message": "World-space face area calculation failed.",
            "scaled_islands": 0,
            "overflow_ratio": 0.0,
            "required_tiles": 1,
        }

    uv_flat = read_all_uvs(uv_layer, loop_count)
    ranges = bulk_loop_ranges(mesh, face_count)
    use_bulk = uv_flat is not None and ranges is not None

    target_id_set = None if island_ids is None else {int(i) for i in island_ids}

    scaled_islands = 0
    total_uv_after = 0.0

    for rec in islands:
        faces = [int(f) for f in (rec.get("faces") or ()) if 0 <= int(f) < face_count]
        if not faces:
            continue

        cur_uv_area, cu, cv = _measure_faces_uv_area_and_centroid(
            mesh, uv_layer, faces, uv_flat=uv_flat, ranges=ranges
        )
        w_area = sum(max(0.0, float(world_areas[f])) for f in faces)

        should_scale = target_id_set is None or int(rec.get("id", -1)) in target_id_set
        if not should_scale or cur_uv_area <= 1e-12 or w_area <= 1e-12:
            total_uv_after += max(0.0, cur_uv_area)
            continue

        wanted_uv_area = desired_density * w_area
        scale = math.sqrt(wanted_uv_area / cur_uv_area)
        scale = max(1e-4, min(1e4, scale))

        if abs(scale - 1.0) > 1e-5:
            for fidx in faces:
                if use_bulk:
                    start = int(ranges[0][fidx])
                    end = min(start + int(ranges[1][fidx]), loop_count)
                    for li in range(start, end):
                        u = float(uv_flat[li * 2])
                        v = float(uv_flat[li * 2 + 1])
                        uv_flat[li * 2] = cu + (u - cu) * scale
                        uv_flat[li * 2 + 1] = cv + (v - cv) * scale
                else:
                    start, end = polygon_loop_range(polygons[fidx])
                    for li in range(start, min(end, loop_count)):
                        uv = loop_uv(uv_layer, li)
                        if uv is None:
                            continue
                        set_loop_uv(
                            uv_layer, li,
                            cu + (uv[0] - cu) * scale,
                            cv + (uv[1] - cv) * scale,
                        )
            scaled_islands += 1

        total_uv_after += cur_uv_area * scale * scale

    if use_bulk and scaled_islands:
        if not write_all_uvs(uv_layer, uv_flat):
            return {
                "ok": False,
                "message": "Target TD scaling failed: bulk UV write refused.",
                "scaled_islands": 0,
                "overflow_ratio": 0.0,
                "required_tiles": 1,
            }

    if hasattr(mesh, "update"):
        try:
            mesh.update()
        except Exception:
            pass

    cap = max(0.1, float(target_coverage or 0.95))
    overflow_ratio = total_uv_after / cap
    required_tiles = max(1, int(math.ceil(overflow_ratio)))

    msg = f"Applied {td_val:.0f} {unit_label} to {scaled_islands} island(s) at {int(res)}px."
    if overflow_ratio > 1.0:
        if allow_udim_overflow:
            msg += (
                f" Overflow {overflow_ratio:.2f}x over 1 tile at {td_val:.0f} {unit_label}; "
                f"auto-spilling across {required_tiles} UDIM tiles."
            )
        else:
            msg += (
                f" Warning: {overflow_ratio:.2f}x over 1 tile at {td_val:.0f} {unit_label} "
                "(preserved exact texel density; enable UDIM overflow or lower target TD)."
            )

    return {
        "ok": True,
        "message": msg,
        "scaled_islands": scaled_islands,
        "overflow_ratio": float(overflow_ratio),
        "required_tiles": required_tiles,
    }


class TexelDensityNormalizer:
    """
    Normalizes texel density across UV islands using:
    - IslandExtractor data (UV area per island)
    - MeshAnalyzer face areas (real 3D area per face)

    Applied before the final packing, so the packer only repositions islands.
    """

    @staticmethod
    def _island_mesh_area(island_record, mesh_analysis):
        face_areas = getattr(mesh_analysis, "face_areas", None)
        if not face_areas:
            return 0.0

        total = 0.0
        for fidx in island_record.get("faces", []):
            try:
                fidx = int(fidx)
                if 0 <= fidx < len(face_areas):
                    total += float(face_areas[fidx])
            except Exception:
                continue

        return max(0.0, total)

    @classmethod
    def normalize(cls, obj, island_analysis, mesh_analysis, settings=None,
                  target_density=None, uv_layer_name=None):
        """
        Scales each island so texel density is uniform. Must run in Object Mode.

        Returns a dict: {"ok", "message", "normalized_islands"}.
        """
        if not obj or obj.type != 'MESH':
            return {"ok": False, "message": "Invalid object.", "normalized_islands": 0}

        if not island_analysis or not getattr(island_analysis, "ok", False):
            return {
                "ok": False,
                "message": "Island analysis unavailable or invalid.",
                "normalized_islands": 0,
            }

        mesh = obj.data
        uv_name = str(
            uv_layer_name
            or (getattr(settings, "uv_layer_name", "SmartUV") if settings else "SmartUV")
            or "SmartUV"
        )
        uv_layer = MinimalUVExecutor.get_uv_layer(mesh, uv_name)

        if not uv_layer:
            return {
                "ok": False,
                "message": f"No UV layer found for normalization ('{uv_name}').",
                "normalized_islands": 0,
            }

        islands = island_analysis.islands or []
        if not islands:
            return {"ok": True, "message": "No islands to normalize.", "normalized_islands": 0}

        polygons = getattr(mesh, "polygons", ())
        face_count = len(polygons) if polygons is not None else 0
        world_areas = compute_world_face_areas(mesh, getattr(obj, "matrix_world", None))
        use_world_areas = bool(world_areas) and len(world_areas) == face_count and sum(world_areas) > 1e-12

        total_uv_area = 0.0
        total_mesh_area = 0.0
        island_areas = []

        for record in islands:
            try:
                uv_area = max(0.0, float(record.get("uv_area", 0.0) or 0.0))
            except Exception:
                uv_area = 0.0

            if use_world_areas:
                mesh_area = 0.0
                for fidx in record.get("faces", []):
                    try:
                        fi = int(fidx)
                        if 0 <= fi < face_count:
                            mesh_area += max(0.0, float(world_areas[fi]))
                    except Exception:
                        continue
            else:
                mesh_area = cls._island_mesh_area(record, mesh_analysis)

            total_uv_area += uv_area
            total_mesh_area += mesh_area
            island_areas.append((record, uv_area, mesh_area))

        if total_uv_area <= 1e-8 or total_mesh_area <= 1e-8:
            return {
                "ok": True,
                "message": "Texel density normalization skipped (zero UV or mesh area).",
                "normalized_islands": 0,
            }

        # Uniform target density, in UV units^2 per world unit^2. An explicit
        # target comes from the batch run and is shared by every object.
        shared_density = None
        if target_density is not None:
            try:
                shared_density = float(target_density)
            except Exception:
                shared_density = None

            if shared_density is not None and shared_density <= 1e-12:
                shared_density = None

        if shared_density is not None:
            density = shared_density
            density_label = f"{density:.4f} (global)"
        else:
            density = total_uv_area / total_mesh_area
            density_label = f"{density:.4f}"

        # Exact per-face world-space areas already account for anisotropic
        # object scales; only fall back to uniform max(|scale|)^2 when world
        # vertex/polygon evaluation is unavailable.
        area_scale = 1.0
        if not use_world_areas:
            obj_scale = getattr(obj, "scale", None)
            if obj_scale is not None:
                try:
                    area_scale = max(abs(float(component)) for component in obj_scale) ** 2
                except (TypeError, ValueError):
                    area_scale = 1.0

            if not math.isfinite(area_scale) or area_scale <= 1e-12:
                area_scale = 1.0

        loop_count = len(mesh.loops)
        normalized_count = 0
        clamped_islands = 0

        # Bulk read: the whole layer is loaded once, scaled in memory and
        # written back once, instead of two RNA calls per loop.
        uv_flat = read_all_uvs(uv_layer, loop_count)
        ranges = bulk_loop_ranges(mesh, len(polygons))
        use_bulk = uv_flat is not None and ranges is not None

        for record, uv_area, mesh_area in island_areas:
            if uv_area <= 1e-8 or mesh_area <= 1e-8:
                continue

            desired_uv_area = density * mesh_area * area_scale
            wanted_scale = math.sqrt(desired_uv_area / uv_area)

            # Clamp to avoid destructive scaling on degenerate islands. An
            # island the clamp stops is NOT at the shared density, so it is
            # counted and reported instead of being hidden behind a claim of
            # complete normalization.
            scale = max(0.05, min(20.0, wanted_scale))
            if abs(scale - wanted_scale) > 1e-9:
                clamped_islands += 1

            if abs(scale - 1.0) < 1e-4:
                continue

            centroid_u = float(record.get("centroid_u", 0.0) or 0.0)
            centroid_v = float(record.get("centroid_v", 0.0) or 0.0)

            try:
                for fidx in record.get("faces", []):
                    fidx = int(fidx)
                    if not (0 <= fidx < len(polygons)):
                        continue

                    if use_bulk:
                        start = ranges[0][fidx]
                        end = min(start + ranges[1][fidx], loop_count)
                        for i in range(start, end):
                            u = float(uv_flat[i * 2])
                            v = float(uv_flat[i * 2 + 1])
                            uv_flat[i * 2] = centroid_u + (u - centroid_u) * scale
                            uv_flat[i * 2 + 1] = centroid_v + (v - centroid_v) * scale
                    else:
                        start, end = polygon_loop_range(polygons[fidx])
                        for i in range(start, min(end, loop_count)):
                            uv = loop_uv(uv_layer, i)
                            if uv is None:
                                continue

                            u, v = uv
                            set_loop_uv(
                                uv_layer, i,
                                centroid_u + (u - centroid_u) * scale,
                                centroid_v + (v - centroid_v) * scale,
                            )

                normalized_count += 1
            except Exception as exc:
                return {
                    "ok": False,
                    "message": (
                        f"Normalization failed on island {record.get('id', '?')}: {exc}"
                    ),
                    "normalized_islands": normalized_count,
                }

        if use_bulk and normalized_count:
            if not write_all_uvs(uv_layer, uv_flat):
                return {
                    "ok": False,
                    "message": "Normalization failed: bulk UV write refused.",
                    "normalized_islands": 0,
                    "clamped_islands": clamped_islands,
                }

        if hasattr(mesh, "update"):
            try:
                mesh.update()
            except Exception:
                # A: mesh.update() is not required on every Blender version and
                # refuses in Edit Mode, where the edit mesh is authoritative anyway.
                pass

        message = (
            f"Texel density normalized on {normalized_count} islands at "
            f"{density_label} UV units^2 per world unit^2."
        )
        if clamped_islands:
            message += (
                f" {clamped_islands} island(s) clamped (scale limited to "
                f"0.05..20x): they stay off the target density."
            )

        return {
            "ok": True,
            "message": message,
            "normalized_islands": normalized_count,
            "clamped_islands": clamped_islands,
        }
