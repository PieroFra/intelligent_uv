# pylint: disable=invalid-name
"""
Intelligent UV Mapping — NATIVE UV EXECUTOR

Native Blender unwrap, packing, coverage scaling and UV backup.
"""

import math
from contextlib import contextmanager

import bpy

from .utils import (
    loop_uv,
    read_all_uvs,
    set_loop_uv,
    uv_editor_override,
    write_all_uvs,
)


# =============================================================================
# 9. NATIVE UV EXECUTOR — Unwrap / Pack / Coverage
# =============================================================================

def _median(values):
    """Median of a list of numbers, 0.0 when the list is empty."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return 0.5 * (float(ordered[middle - 1]) + float(ordered[middle]))


class MinimalUVExecutor:
    """
    Native Blender UV generation.

    - `unwrap` respects the seams marked by SeamMarker, so the resulting
      islands match the planned regions (Smart UV Project ignores seams and is
      used only as a fallback when no seam was produced).
    - packing and coverage scaling are separate steps so they always run,
      independently of the island analysis outcome.
    """

    @staticmethod
    def set_active_uv_layer(uv_layers, uv):
        """
        Makes `uv` the active UV layer and VERIFIES it took effect.

        This matters more than it looks. `uv.unwrap` and `uv.pack_islands`
        write to whatever layer is active, while the analysis reads the layer
        by name. If the assignment silently fails, the tool unwraps into one
        layer and then measures another: every island reports near-zero UV
        area, texel density normalization is skipped, and coverage scaling
        reports degenerate bounds — all while the operators claim success.

        Two mechanisms are tried (direct assignment, then the index), and the
        result is read back rather than assumed. Returns True on success.
        """
        if uv_layers is None or uv is None:
            return False

        target_name = getattr(uv, "name", None)

        def _is_active():
            try:
                current = getattr(uv_layers, "active", None)
                if current is uv:
                    return True
                return (
                    target_name is not None
                    and getattr(current, "name", None) == target_name
                )
            except (AttributeError, TypeError):
                return False

        try:
            uv_layers.active = uv
        except (AttributeError, TypeError):
            # A: direct assignment is not available on every Blender build.
            pass

        if _is_active():
            return True

        # Fallback: address the layer by index instead of by reference.
        try:
            for index, layer in enumerate(uv_layers):
                if layer is uv or getattr(layer, "name", None) == target_name:
                    uv_layers.active_index = index
                    break
        except (AttributeError, TypeError, IndexError):
            # A: active_index is not exposed on every Blender build.
            pass

        if _is_active():
            return True

        print(
            f"[IUV_UV_EXECUTOR] Could not activate UV layer '{target_name}'. "
            "Unwrapping would write to a different layer than the one measured."
        )
        return False

    @classmethod
    def resolve_target_uv_layer(cls, mesh, settings):
        """
        Determines the target UV layer name and whether it will be newly created.

        Returns (resolved_name: str, will_create: bool).
        """
        mode = str(getattr(settings, "uv_layer_mode", "IN_PLACE") or "IN_PLACE")
        base = str(getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV").strip() or "SmartUV"
        uv_layers = getattr(mesh, "uv_layers", None) if mesh is not None else None
        if uv_layers is None:
            return base, True

        if hasattr(uv_layers, "keys"):
            existing = set(uv_layers.keys())
        else:
            existing = {str(getattr(layer, "name", "") or "") for layer in uv_layers}

        if mode == 'CREATE_NEW':
            if base not in existing:
                return base, True
            suffix = 1
            while f"{base}.{suffix:03d}" in existing:
                suffix += 1
            return f"{base}.{suffix:03d}", True

        return base, (base not in existing)

    @classmethod
    def ensure_uv_layer(cls, mesh, name):
        """
        Returns the target UV layer, creating it if needed, and makes it active.

        Raises when the layer cannot be made active: continuing would unwrap
        into one layer while reading another, which produces a silently empty
        result instead of a visible error.
        """
        uv_layers = getattr(mesh, "uv_layers", None)
        if uv_layers is None:
            return None

        uv = uv_layers.get(name)
        if not uv:
            if len(uv_layers) >= 8:
                raise RuntimeError(
                    f"Mesh already has the maximum of 8 UV layers; cannot create "
                    f"'{name}'. Remove or merge a UV layer first."
                )
            try:
                uv = uv_layers.new(name=name)
            except (AttributeError, TypeError):
                # A: the keyword form of uv_layers.new() is not on every build.
                try:
                    uv = uv_layers.new()
                except (AttributeError, TypeError) as exc:
                    # C: without a UV layer the whole pipeline is pointless;
                    # failing here beats an opaque failure later during unwrap.
                    raise RuntimeError(
                        f"Unable to create UV layer '{name}': {exc}"
                    ) from exc
            if uv is None:
                raise RuntimeError(
                    f"Mesh already has the maximum of 8 UV layers; cannot create "
                    f"'{name}'. Remove or merge a UV layer first."
                )

        if not cls.set_active_uv_layer(uv_layers, uv):
            raise RuntimeError(
                f"UV layer '{name}' exists but could not be made active. "
                "Unwrapping would write to a different layer than the one the "
                "analysis reads, producing empty islands and zero UV area."
            )

        return uv

    @staticmethod
    def get_uv_layer(mesh, name):
        try:
            uv_layers = getattr(mesh, "uv_layers", [])
            uv = uv_layers.get(name) if hasattr(uv_layers, "get") else None
            if not uv and len(uv_layers) > 0:
                uv = uv_layers[0]
            return uv
        except (AttributeError, TypeError, KeyError, IndexError) as exc:
            # B: callers treat None as "no layer", but a failed lookup on a mesh
            # that should have one needs to be traceable.
            print(f"[IUV_UV_EXECUTOR] Unable to read UV layer '{name}': {exc}")
            return None

    @classmethod
    def backup_uv_layer(cls, mesh, name):
        """
        Copies an existing UV layer to '<name>_backup' before it is overwritten.

        Undo across a modal operator that shells out to an external process is
        not something to rely on, so the previous layout gets an explicit copy.
        Returns (backed_up: bool, message: str).
        """
        try:
            uv_layers = getattr(mesh, "uv_layers", None)
            if uv_layers is None:
                return False, "No UV layers on this mesh."

            source = uv_layers.get(name)
            if source is None:
                return False, "No existing UV layer to back up."

            backup_name = f"{name}_backup"

            existing = uv_layers.get(backup_name)
            if existing is not None:
                uv_layers.remove(existing)
            elif len(uv_layers) >= 8:
                return False, (
                    f"Mesh already has the maximum of 8 UV layers; cannot create "
                    f"backup '{backup_name}'. Remove a UV layer or disable Backup UV Layer."
                )

            backup = uv_layers.new(name=backup_name)
            if backup is None:
                return False, (
                    f"Mesh already has the maximum of 8 UV layers; cannot create "
                    f"backup '{backup_name}'. Remove a UV layer or disable Backup UV Layer."
                )

            count = min(len(source.data), len(backup.data))

            # Bulk copy: one RNA call each way instead of two per loop.
            copied = False
            flat = read_all_uvs(source, count)
            if flat is not None and len(backup.data) == count:
                copied = write_all_uvs(backup, flat)

            if not copied:
                for i in range(count):
                    backup.data[i].uv = (source.data[i].uv[0], source.data[i].uv[1])

            # Creating a layer steals the active slot, and everything
            # downstream writes to whatever is active.
            if not cls.set_active_uv_layer(uv_layers, source):
                return False, (
                    f"Backup created, but '{name}' could not be restored as the "
                    "active UV layer; aborting before the unwrap writes to the "
                    "wrong layer."
                )

            return True, f"Previous UV layer copied to '{backup_name}'."
        except Exception as exc:
            return False, f"UV backup failed: {exc}"

    @staticmethod
    @contextmanager
    def _edit_mode(obj):
        """Enters Edit Mode on obj, restores the previous mode and active object on exit."""
        previous_mode = bpy.context.mode or 'OBJECT'
        view_layer = getattr(bpy.context, "view_layer", None)
        vl_objects = getattr(view_layer, "objects", None) if view_layer is not None else None
        previous_active = getattr(vl_objects, "active", None) if vl_objects is not None else None
        switched = False
        active_changed = False

        try:
            if vl_objects is not None and previous_active is not obj:
                try:
                    vl_objects.active = obj
                    active_changed = True
                except Exception:
                    pass
            try:
                if hasattr(obj, "select_set"):
                    obj.select_set(True)
            except Exception:
                pass
            if getattr(obj, "mode", 'OBJECT') != 'EDIT':
                with bpy.context.temp_override(object=obj, active_object=obj):
                    bpy.ops.object.mode_set(mode='EDIT')
                switched = True

            yield
        finally:
            if switched:
                try:
                    with bpy.context.temp_override(object=obj, active_object=obj):
                        bpy.ops.object.mode_set(mode='OBJECT')
                except Exception as exc:
                    # Best-effort restore inside a finally: this must stay broad,
                    # or a failure here would mask the exception being propagated.
                    print(f"[IUV_UV_EXECUTOR] Unable to restore Object Mode: {exc}")
            elif getattr(obj, "mode", 'OBJECT') == 'EDIT' and hasattr(obj, "update_from_editmode"):
                try:
                    obj.update_from_editmode()
                except Exception:
                    pass
            if active_changed and vl_objects is not None and previous_active is not None:
                try:
                    vl_objects.active = previous_active
                except Exception:
                    pass

    @staticmethod
    def _select_all(obj):
        try:
            with bpy.context.temp_override(object=obj, active_object=obj):
                bpy.ops.mesh.select_all(action='SELECT')
        except Exception as exc:
            raise RuntimeError(f"Unable to select all faces: {exc}") from exc

    @staticmethod
    def _count_unsolved_islands(mesh, uv_layer):
        """Counts UV islands whose unwrap collapsed to (near) zero area.

        Blender's ``uv.unwrap`` returns ``FINISHED`` even when it could not
        solve an island; the faces of that island come back with no UV area.
        This counts the connected UV islands (faces sharing an un-cut edge)
        whose total UV area is negligible compared to their 3D area.
        Returns (unsolved_count, total_island_count).
        """
        polygons = getattr(mesh, "polygons", None)
        loops = getattr(mesh, "loops", None)
        if not polygons or not loops or uv_layer is None:
            return 0, 0

        face_count = len(polygons)
        loop_count = len(loops)
        data = getattr(uv_layer, "data", None)
        if data is None or len(data) < loop_count:
            return 0, 0

        us = [0.0] * loop_count
        vs = [0.0] * loop_count
        for i in range(loop_count):
            uv = data[i].uv
            us[i] = float(uv[0])
            vs[i] = float(uv[1])

        loop_face = [-1] * loop_count
        loop_next = [-1] * loop_count
        face_loops = [[] for _ in range(face_count)]

        for fidx, poly in enumerate(polygons):
            start = int(getattr(poly, "loop_start", 0))
            total = int(getattr(poly, "loop_total", 0))
            for j in range(total):
                li = start + j
                if 0 <= li < loop_count:
                    loop_face[li] = fidx
                    face_loops[fidx].append(li)
                    nxt = start + ((j + 1) % total)
                    if 0 <= nxt < loop_count:
                        loop_next[li] = nxt

        face_area_3d = [0.0] * face_count
        for fidx, poly in enumerate(polygons):
            try:
                face_area_3d[fidx] = float(getattr(poly, "area", 0.0))
            except (AttributeError, TypeError, ValueError):
                face_area_3d[fidx] = 0.0

        # Group loops by mesh edge.
        edge_loops = {}
        for i in range(loop_count):
            try:
                eidx = int(loops[i].edge_index)
            except (AttributeError, TypeError, ValueError):
                eidx = -1
            if eidx >= 0:
                edge_loops.setdefault(eidx, []).append(i)

        parent = list(range(face_count))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb

        TOL_SQ = 1e-12

        for lis in edge_loops.values():
            n = len(lis)
            for a in range(n):
                fa = loop_face[lis[a]]
                if fa < 0:
                    continue
                na = loop_next[lis[a]]
                if na < 0:
                    continue
                a0 = (us[lis[a]], vs[lis[a]])
                a1 = (us[na], vs[na])
                for b in range(a + 1, n):
                    fb = loop_face[lis[b]]
                    if fb < 0 or fb == fa:
                        continue
                    nb = loop_next[lis[b]]
                    if nb < 0:
                        continue
                    b0 = (us[lis[b]], vs[lis[b]])
                    b1 = (us[nb], vs[nb])

                    # Same cut orientation or reversed.
                    d00 = (a0[0] - b0[0]) ** 2 + (a0[1] - b0[1]) ** 2
                    d11 = (a1[0] - b1[0]) ** 2 + (a1[1] - b1[1]) ** 2
                    d01 = (a0[0] - b1[0]) ** 2 + (a0[1] - b1[1]) ** 2
                    d10 = (a1[0] - b0[0]) ** 2 + (a1[1] - b0[1]) ** 2

                    if (d00 <= TOL_SQ and d11 <= TOL_SQ) or (
                        d01 <= TOL_SQ and d10 <= TOL_SQ
                    ):
                        union(fa, fb)

        # Connected components = UV islands.
        components = {}
        for fidx in range(face_count):
            components.setdefault(find(fidx), []).append(fidx)

        unsolved = 0
        total = len(components)

        densities = []
        for comp in components.values():
            uv_area = 0.0
            mesh_area = 0.0
            for fidx in comp:
                coords = [(us[li], vs[li]) for li in face_loops[fidx]]
                m = len(coords)
                if m >= 3:
                    s = 0.0
                    for i in range(m):
                        u1, v1 = coords[i]
                        u2, v2 = coords[(i + 1) % m]
                        s += u1 * v2 - u2 * v1
                    uv_area += abs(s) * 0.5
                mesh_area += face_area_3d[fidx]

            if mesh_area <= 1e-12:
                continue
            densities.append((uv_area, uv_area / mesh_area))

        # The threshold is relative to the layout's own median density, so it
        # does not move with the scene units: an absolute ratio such as 1e-5
        # declares a perfectly solved 40x40 plane failed as soon as the scene
        # is modelled in larger units. A collapsed island is one whose density
        # is a fraction of the typical one, or zero outright.
        threshold = 1e-4 * _median([density for _uv, density in densities])
        for uv_area, density in densities:
            if uv_area <= 1e-12 or density < threshold:
                unsolved += 1

        return unsolved, total

    @staticmethod
    def _call_unwrap(**kwargs):
        """
        Single seam through which every `bpy.ops.uv.unwrap` call is routed.

        Tests can replace this staticmethod to simulate a Blender build whose
        unwrap signature rejects a keyword or a method; production code always
        hits the real operator here.
        """
        return bpy.ops.uv.unwrap(**kwargs)

    @staticmethod
    def _is_organic_mesh(obj):
        """
        Deterministic organic/hard-surface classification for 'AUTO'.

        A mesh counts as organic when at least half of its faces are smooth
        shaded: characters and curved props are authored smooth, while panels
        and boxes stay flat. Returns False whenever the mesh cannot be read,
        so an unreadable mesh falls back to the classic Angle Based solver.
        """
        try:
            mesh = getattr(obj, "data", None)
            polygons = getattr(mesh, "polygons", None)
            if not polygons:
                return False
            total = len(polygons)
            smooth = sum(1 for poly in polygons if poly.use_smooth)
            return total > 0 and (smooth * 2) >= total
        except (AttributeError, TypeError, ReferenceError):
            return False

    @classmethod
    def resolve_unwrap_method(cls, obj, settings):
        """
        Resolves the effective unwrap method from `settings.unwrap_method`.

        'AUTO' picks 'MINIMUM_STRETCH' on organic meshes and 'ANGLE_BASED' on
        hard-surface ones. Any unknown value resolves to 'ANGLE_BASED'.

        Returns (method: str, resolved_from_auto: bool).
        """
        raw = str(
            getattr(settings, "unwrap_method", "ANGLE_BASED") or "ANGLE_BASED"
        )
        if raw == 'AUTO':
            organic = cls._is_organic_mesh(obj)
            return ('MINIMUM_STRETCH' if organic else 'ANGLE_BASED'), True
        if raw in ('ANGLE_BASED', 'CONFORMAL', 'MINIMUM_STRETCH'):
            return raw, False
        return 'ANGLE_BASED', False

    @classmethod
    def run_unwrap_solver(cls, obj, settings, margin):
        """
        Runs `bpy.ops.uv.unwrap` with cascading fallbacks across versions.

        Attempt order for 'MINIMUM_STRETCH':
          1. full signature (no_flip / iterations / use_subsurf_data, Blender 4.3+)
          2. shed the SLIM-only keywords (margin + use_subsurf_data)
          3. shed 'MINIMUM_STRETCH' itself (Blender 4.2: Angle Based)
          4. minimal signature (method + margin only)
        Other methods shed keywords the same way, without switching method.

        Every attempt catches (TypeError, ValueError, RuntimeError): TypeError
        means the signature rejects a keyword or method, ValueError an invalid
        value, RuntimeError an operator-level failure — all three fall through
        to the next tier instead of aborting the run.

        Returns the unwrap method actually applied (never None).
        Raises RuntimeError when every attempt failed.
        """
        method, _resolved_auto = cls.resolve_unwrap_method(obj, settings)

        no_flip = bool(getattr(settings, "unwrap_no_flip", True))
        try:
            iterations = int(getattr(settings, "slim_iterations", 10))
        except (TypeError, ValueError):
            iterations = 10
        iterations = max(1, min(100, iterations))
        use_subsurf = bool(getattr(settings, "use_subsurf_data", False))

        margin = max(0.0, min(0.5, float(margin)))

        attempts = []
        if method == 'MINIMUM_STRETCH':
            attempts.append((
                method,
                dict(
                    method=method, margin=margin, no_flip=no_flip,
                    iterations=iterations, use_subsurf_data=use_subsurf,
                ),
            ))
            attempts.append((
                method,
                dict(method=method, margin=margin, use_subsurf_data=use_subsurf),
            ))
            # Blender 4.2 has no SLIM solver: fall back to Angle Based.
            attempts.append((
                'ANGLE_BASED',
                dict(method='ANGLE_BASED', margin=margin,
                     use_subsurf_data=use_subsurf),
            ))
            attempts.append((
                method,
                dict(method=method, margin=margin),
            ))
            attempts.append((
                'ANGLE_BASED',
                dict(method='ANGLE_BASED', margin=margin),
            ))
        else:
            attempts.append((
                method,
                dict(method=method, margin=margin, use_subsurf_data=use_subsurf),
            ))
            attempts.append((
                method,
                dict(method=method, margin=margin),
            ))
        # Last resort: the bare operator, whatever its signature is.
        attempts.append(('ANGLE_BASED', {}))

        last_error = None
        for attempt_method, kwargs in attempts:
            try:
                cls._call_unwrap(**kwargs)
                if attempt_method != method:
                    print(
                        "[IUV_UV_EXECUTOR] Unwrap method '"
                        f"{method}' unavailable; used '{attempt_method}' instead."
                    )
                return attempt_method
            except (TypeError, ValueError, RuntimeError) as exc:
                last_error = exc

        raise RuntimeError(f"Unwrap failed: {last_error}")

    @classmethod
    def execute_unwrap(cls, obj, settings, margin_uv, use_seams=True, uv_layer_name=None):
        """
        Creates/activates the target UV layer and unwraps the mesh.

        Returns a dict describing what was executed.
        """
        mesh = getattr(obj, "data", None)
        if not mesh:
            raise RuntimeError("Mesh data is unavailable.")

        uv_name = str(
            uv_layer_name or getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV"
        )
        # mesh.uv_layers.new() returns None while the object is in Edit Mode;
        # step out to Object Mode first so ensure_uv_layer works from any mode.
        prev_mode = getattr(obj, "mode", 'OBJECT') or 'OBJECT'
        if prev_mode != 'OBJECT':
            try:
                with bpy.context.temp_override(object=obj, active_object=obj):
                    bpy.ops.object.mode_set(mode='OBJECT')
            except Exception:
                pass
        if cls.ensure_uv_layer(mesh, uv_name) is None:
            raise RuntimeError(f"Unable to ensure UV layer '{uv_name}'.")

        island_margin = max(0.0, min(0.5, float(margin_uv)))
        method_used = "unwrap"
        unwrap_method_used = None

        with cls._edit_mode(obj):
            cls._select_all(obj)

            with bpy.context.temp_override(object=obj, active_object=obj):
                if use_seams:
                    unwrap_method_used = cls.run_unwrap_solver(
                        obj, settings, island_margin
                    )
                else:
                    # No seams planned: fall back to Smart UV Project so the
                    # mesh does not end up as one overlapping island.
                    method_used = "smart_project"
                    angle_deg = float(getattr(settings, "curvature_threshold", 60.0))
                    angle_rad = math.radians(max(1.0, min(179.0, angle_deg)))

                    try:
                        bpy.ops.uv.smart_project(
                            angle_limit=angle_rad,
                            island_margin=island_margin,
                            correct_aspect=True,
                            scale_to_bounds=False,
                        )
                    except TypeError:
                        # A: older Smart UV Project signatures reject some keywords.
                        try:
                            bpy.ops.uv.smart_project(angle_limit=angle_rad)
                        except Exception as exc:
                            raise RuntimeError(f"Smart UV Project failed: {exc}") from exc
                    except Exception as exc:
                        raise RuntimeError(f"Smart UV Project failed: {exc}") from exc

        uv_layer = cls.get_uv_layer(mesh, uv_name)
        unsolved_count, total_islands = cls._count_unsolved_islands(
            mesh, uv_layer
        )

        if unsolved_count > 0:
            warning = (
                f"Unwrap failed to solve {unsolved_count} of "
                f"{total_islands} island(s)."
            )
        else:
            warning = ""

        return {
            "uv_layer": uv_name,
            "method": method_used,
            "unwrap_method_used": unwrap_method_used or "ANGLE_BASED",
            "margin_uv": island_margin,
            "unsolved_islands": unsolved_count,
            "islands_total": total_islands,
            "warning": warning,
        }


    @classmethod
    def minimize_stretch(cls, obj, uv_layer_name, iterations=32):
        """
        Relaxes the UVs to reduce angular and area stretch.

        `uv.unwrap` solves for angle preservation and stops. It does not try to
        even out the stretch that remains, which is what leaves a checker
        pattern looking sheared on long or twisted shapes even when the seams
        are placed well. `uv.minimize_stretch` iteratively relaxes the layout
        toward lower distortion while keeping the island boundaries fixed, so
        it improves the interior without changing what was cut.

        Runs before packing: it moves UVs inside each island, so the layout has
        to be re-packed afterwards.

        Returns (success: bool, message: str).
        """
        try:
            iterations = max(1, min(1000, int(iterations)))
        except (TypeError, ValueError):
            iterations = 32

        mesh = getattr(obj, "data", None)
        uv_layers = getattr(mesh, "uv_layers", None)

        if uv_layers is None:
            return False, "No UV layers to relax."

        target = uv_layers.get(uv_layer_name) if uv_layer_name else None
        if target is None:
            return False, f"UV layer '{uv_layer_name}' not found; nothing relaxed."

        if not cls.set_active_uv_layer(uv_layers, target):
            return False, (
                f"UV layer '{uv_layer_name}' could not be made active; "
                "relaxation would have moved a different layer."
            )

        try:
            with cls._edit_mode(obj):
                cls._select_all(obj)

                with uv_editor_override() as has_uv_editor:
                    try:
                        bpy.ops.uv.select_all(action='SELECT')
                    except (RuntimeError, AttributeError, TypeError):
                        # A: the UV selection operator needs a UV editor and is
                        # not always available; relaxation can still proceed.
                        pass

                    try:
                        bpy.ops.uv.minimize_stretch(iterations=iterations)
                    except TypeError:
                        # A: the iterations keyword is not on every signature.
                        bpy.ops.uv.minimize_stretch()
                    except RuntimeError as exc:
                        if not has_uv_editor:
                            return False, (
                                "Minimize Stretch needs an open UV Editor area."
                            )
                        return False, f"Minimize Stretch failed: {exc}"

            return True, f"UV stretch relaxed ({iterations} iterations)."
        except Exception as exc:
            return False, f"Minimize Stretch failed: {exc}"

    @staticmethod
    def _call_pack_islands(**kwargs):
        """
        Single seam through which every `bpy.ops.uv.pack_islands` call is routed.

        Tests can replace this staticmethod to simulate a Blender build whose
        packer signature rejects a keyword; production code always hits the
        real operator here.
        """
        return bpy.ops.uv.pack_islands(**kwargs)

    @classmethod
    def pack_islands(cls, obj, margin_uv, preserve_scale=False, uv_layer_name=None,
                     pack_rotation_mode='ANY', respect_pinned_uvs=True):
        """
        Packs the UV islands. Returns (success: bool, message: str).

        `uv_layer_name` is not optional in practice: `uv.pack_islands` operates
        on whatever layer is ACTIVE, while everything downstream reads the layer
        by name. Creating the backup layer steals the active slot, so without an
        explicit activation here the packer rearranges the backup and leaves the
        real layer unpacked — which shows up as hundreds of overlapping islands
        while every step still reports success.

        `preserve_scale` maps to the packer's `scale` option, inverted.
        Blender rescales islands to fill the UV square by default, which
        silently undoes texel density normalization: the islands are made
        uniform, then the packer resizes them again to fit. When normalization
        is on, the packer must only translate and rotate.

        `pack_rotation_mode` caps how much the packer may turn an island:
        'ANY' allows free rotation for maximum density, 'CARDINAL' restricts
        it to 90-degree steps, 'AXIS_ALIGNED' forbids any tilt, and 'NONE'
        forbids rotation outright — the mode that preserves a World Z-Up
        alignment set before packing.

        `respect_pinned_uvs` asks the packer to keep user-pinned islands
        locked (Blender 4.2+); on builds without the keyword the request is
        shed one tier at a time instead of failing the pack.

        `uv.pack_islands` polls for a UV editor, hence the context override.
        """
        island_margin = max(0.0, min(0.5, float(margin_uv)))

        rotation_mode = str(pack_rotation_mode or 'ANY').upper()
        if rotation_mode not in ('ANY', 'CARDINAL', 'AXIS_ALIGNED', 'NONE'):
            rotation_mode = 'ANY'
        rotate = rotation_mode != 'NONE'

        if uv_layer_name:
            mesh = getattr(obj, "data", None)
            uv_layers = getattr(mesh, "uv_layers", None)
            target = uv_layers.get(uv_layer_name) if uv_layers is not None else None

            if target is None:
                return False, f"UV layer '{uv_layer_name}' not found; nothing packed."

            if not cls.set_active_uv_layer(uv_layers, target):
                return False, (
                    f"UV layer '{uv_layer_name}' could not be made active; "
                    "packing would have rearranged a different layer."
                )

        try:
            with cls._edit_mode(obj):
                cls._select_all(obj)

                with uv_editor_override() as has_uv_editor:
                    try:
                        bpy.ops.uv.select_all(action='SELECT')
                    except (RuntimeError, AttributeError, TypeError):
                        # A: the UV selection operator polls for a UV editor and
                        # is not always available; packing can still proceed.
                        pass

                    # Full signature first, then shed one keyword tier at a
                    # time so a slightly older Blender keeps as much of the
                    # request as its operator can express.
                    full = dict(
                        margin=island_margin,
                        scale=not preserve_scale,
                        rotate=rotate,
                        # Pack against the island's real outline rather than
                        # its bounding box. A UV shell is almost never
                        # rectangular, so AABB packing reserves the empty
                        # corners of every island and wastes them.
                        shape_method='CONCAVE',
                    )
                    if rotate:
                        # Free rotation beats the axis-aligned and cardinal
                        # modes on organic outlines; on hard surface the
                        # packer settles on an axis anyway. A locked mode
                        # expresses itself through rotate=False alone.
                        full['rotate_method'] = rotation_mode
                    if respect_pinned_uvs:
                        full['pin'] = True
                        full['pin_method'] = 'LOCKED'

                    attempts = [full]
                    for drop in ('pin_method', 'pin'):
                        last = attempts[-1]
                        if drop in last:
                            attempts.append(
                                {k: v for k, v in last.items() if k != drop}
                            )
                    last = attempts[-1]
                    if any(k in last for k in ('rotate_method', 'shape_method')):
                        attempts.append(
                            {
                                k: v for k, v in last.items()
                                if k not in ('rotate_method', 'shape_method')
                            }
                        )
                    attempts.append(dict(
                        margin=island_margin,
                        scale=not preserve_scale,
                        rotate=rotate,
                    ))
                    attempts.append(dict(margin=island_margin))
                    attempts.append({})

                    packed = False
                    last_error = None
                    try:
                        for pack_kwargs in attempts:
                            try:
                                cls._call_pack_islands(**pack_kwargs)
                                packed = True
                                break
                            except TypeError as exc:
                                # A: the newer keywords are not on every build.
                                last_error = exc
                        if not packed:
                            raise last_error
                    except RuntimeError as exc:
                        if not has_uv_editor:
                            return False, (
                                "Pack Islands needs an open UV Editor area. "
                                "Open a UV Editor and run again to pack the islands."
                            )
                        return False, f"Pack Islands failed: {exc}"

            return True, (
                "UV islands packed (relative sizes preserved)."
                if preserve_scale else "UV islands packed."
            )
        except Exception as exc:
            return False, f"Pack Islands failed: {exc}"

    @staticmethod
    def _measure_uv_fill_from_coords(mesh, flat_uvs):
        """Shoelace UV area sum over finite polygon loops."""
        polygons = getattr(mesh, "polygons", ())
        loop_count = len(getattr(mesh, "loops", ()))
        if not polygons or loop_count == 0 or not flat_uvs:
            return 0.0

        total_area = 0.0
        for poly in polygons:
            start = int(getattr(poly, "loop_start", 0))
            total = int(getattr(poly, "loop_total", 0))
            if total < 3 or start < 0 or start + total > loop_count:
                continue
            pts = [
                (float(flat_uvs[(start + k) * 2]), float(flat_uvs[(start + k) * 2 + 1]))
                for k in range(total)
            ]
            if not all(math.isfinite(u) and math.isfinite(v) for u, v in pts):
                continue
            area2 = 0.0
            for i in range(total):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % total]
                area2 += x1 * y2 - x2 * y1
            total_area += abs(area2) * 0.5
        return total_area

    @classmethod
    def apply_target_coverage(cls, mesh, uv_layer, settings, island_analysis=None):
        """
        Uniformly scales the whole UV layout toward `target_coverage` real fill
        while keeping the layout inside [0, 1]^2.

        Relative island sizes (and therefore texel density) are preserved.
        Returns (success: bool, message: str).
        """
        del island_analysis
        if not mesh or not uv_layer:
            return False, "Mesh or UV layer unavailable for coverage scaling."

        if bool(getattr(settings, "respect_pinned_uvs", False)):
            try:
                if any(bool(getattr(d, "pin_uv", False)) for d in getattr(uv_layer, "data", ())):
                    return True, "Coverage scaling skipped to preserve pinned UVs."
            except Exception:
                pass

        try:
            target_coverage = float(getattr(settings, "target_coverage", 0.95) or 0.95)
        except (AttributeError, TypeError, ValueError):
            print("[IUV_UV_EXECUTOR] Invalid target_coverage setting; using 0.95.")
            target_coverage = 0.95

        target_coverage = max(0.2, min(1.0, target_coverage))

        try:
            uv_layers = getattr(mesh, "uv_layers", None)
            if uv_layers is not None:
                cls.set_active_uv_layer(uv_layers, uv_layer)
        except (AttributeError, TypeError):
            pass

        try:
            loop_count = len(mesh.loops)
            if loop_count == 0:
                return False, "The mesh has no loops."

            flat = read_all_uvs(uv_layer, loop_count)
            using_bulk = flat is not None
            if using_bulk:
                coords = [float(v) for v in flat]
            else:
                coords = []
                for i in range(loop_count):
                    uv = loop_uv(uv_layer, i)
                    if uv is None:
                        coords.extend((0.0, 0.0))
                    else:
                        coords.extend((float(uv[0]), float(uv[1])))

            def _bounds(buf):
                mn_u = mn_v = float("inf")
                mx_u = mx_v = -float("inf")
                for idx in range(0, len(buf), 2):
                    u, v = buf[idx], buf[idx + 1]
                    if not (math.isfinite(u) and math.isfinite(v)):
                        continue
                    if u < mn_u:
                        mn_u = u
                    if u > mx_u:
                        mx_u = u
                    if v < mn_v:
                        mn_v = v
                    if v > mx_v:
                        mx_v = v
                return mn_u, mx_u, mn_v, mx_v

            min_u, max_u, min_v, max_v = _bounds(coords)
            if not (min_u < max_u and min_v < max_v):
                return False, "Degenerate UV bounds: coverage scaling skipped."

            initial_max_dim = max(max_u - min_u, max_v - min_v)
            if initial_max_dim <= 1e-8:
                return False, "Degenerate UV bounds: coverage scaling skipped."

            bbox_scale = target_coverage / initial_max_dim
            pad = min(0.005, max(0.001, (1.0 - target_coverage) * 0.25))
            max_allowed_dim = max(0.2, 1.0 - 2.0 * pad)
            clamped_to_bounds = False

            cur_fill = cls._measure_uv_fill_from_coords(mesh, coords)
            if cur_fill <= 1e-12:
                scale = min(bbox_scale, max_allowed_dim / initial_max_dim)
                if bbox_scale > scale + 1e-9:
                    clamped_to_bounds = True
                center_u = (min_u + max_u) * 0.5
                center_v = (min_v + max_v) * 0.5
                for i in range(loop_count):
                    coords[i * 2] = 0.5 + (coords[i * 2] - center_u) * scale
                    coords[i * 2 + 1] = 0.5 + (coords[i * 2 + 1] - center_v) * scale
                actual_fill = cls._measure_uv_fill_from_coords(mesh, coords)
            else:
                for _ in range(4):
                    min_u, max_u, min_v, max_v = _bounds(coords)
                    cur_max_dim = max(max_u - min_u, max_v - min_v)
                    if cur_max_dim <= 1e-8:
                        break
                    desired_scale = math.sqrt(target_coverage / max(cur_fill, 1e-12))
                    max_scale = max_allowed_dim / cur_max_dim
                    step_scale = min(desired_scale, max_scale)
                    if desired_scale > max_scale + 1e-9:
                        clamped_to_bounds = True

                    center_u = (min_u + max_u) * 0.5
                    center_v = (min_v + max_v) * 0.5
                    if abs(step_scale - 1.0) > 1e-6 or abs(center_u - 0.5) > 1e-6 or abs(center_v - 0.5) > 1e-6:
                        for i in range(loop_count):
                            if math.isfinite(coords[i * 2]) and math.isfinite(coords[i * 2 + 1]):
                                coords[i * 2] = 0.5 + (coords[i * 2] - center_u) * step_scale
                                coords[i * 2 + 1] = 0.5 + (coords[i * 2 + 1] - center_v) * step_scale

                    cur_fill = cls._measure_uv_fill_from_coords(mesh, coords)
                    if clamped_to_bounds or abs(cur_fill - target_coverage) <= 0.002:
                        break
                actual_fill = cur_fill

            if using_bulk:
                for i in range(len(coords)):
                    flat[i] = coords[i]
                if not write_all_uvs(uv_layer, flat):
                    return False, "Coverage scaling failed: bulk UV write refused."
            else:
                for i in range(loop_count):
                    set_loop_uv(uv_layer, i, coords[i * 2], coords[i * 2 + 1])

            if hasattr(mesh, "update"):
                mesh.update()

            bound_note = (
                ", clamped to [0, 1] bounds"
                if (clamped_to_bounds and actual_fill < target_coverage - 0.02)
                else ""
            )
            return (
                True,
                f"UV layout scaled: fill {actual_fill:.1%} "
                f"(target {target_coverage:.0%}, bbox scale {bbox_scale:.2f}x{bound_note}).",
            )
        except Exception as exc:
            return False, f"Coverage scaling failed: {exc}"
