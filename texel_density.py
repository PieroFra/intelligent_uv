# pylint: disable=invalid-name
"""
Intelligent UV Mapping — TEXEL DENSITY NORMALIZER

Texel density normalization across islands.
"""

import math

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

    matrix = obj.matrix_world
    vertices = mesh.vertices
    total = 0.0

    for polygon in mesh.polygons:
        indices = polygon.vertices
        if len(indices) < 3:
            continue

        try:
            points = [matrix @ vertices[int(i)].co for i in indices]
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


def global_target_density(objects, coverage=1.0):
    """
    Shared texel density target for a set of objects.

    The densest object fills the unit square at `coverage`, so every other
    object is scaled down instead of being packed at its own density.
    Returns a dict: {"ok", "target_density", "max_area", "objects"}.
    """
    try:
        cov = float(coverage)
    except Exception:
        cov = 1.0

    if cov <= 1e-12:
        cov = 1.0

    max_area = 0.0
    valid = 0
    seen_meshes = set()

    for obj in (objects or []):
        mesh = getattr(obj, "data", None)
        if mesh is not None:
            as_ptr = getattr(mesh, "as_pointer", None)
            mesh_key = int(as_ptr()) if callable(as_ptr) else id(mesh)
            if mesh_key in seen_meshes:
                continue
            seen_meshes.add(mesh_key)

        area = world_area(obj)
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
        "meshes": len(seen_meshes) if seen_meshes else valid,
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

        total_uv_area = 0.0
        total_mesh_area = 0.0
        island_areas = []

        for record in islands:
            try:
                uv_area = max(0.0, float(record.get("uv_area", 0.0) or 0.0))
            except Exception:
                uv_area = 0.0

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

        # The shared target is measured in world units (`global_target_density`
        # divides by `world_area`), while the per-island areas below come from
        # the mesh in object space. Convert once, here: with max(|scale|)^2 the
        # desired UV area is in the same units as the target, so the same
        # declared density is really reached whatever the object scale.
        area_scale = 1.0
        obj_scale = getattr(obj, "scale", None)
        if obj_scale is not None:
            try:
                area_scale = max(abs(float(component)) for component in obj_scale) ** 2
            except (TypeError, ValueError):
                area_scale = 1.0

        if not math.isfinite(area_scale) or area_scale <= 1e-12:
            area_scale = 1.0

        polygons = mesh.polygons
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
