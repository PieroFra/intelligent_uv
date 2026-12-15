# pylint: disable=invalid-name
"""
Intelligent UV Mapping — CHECKER MATERIAL & STRETCH OVERLAY

One-click QA helpers: a checker material toggle for visually inspecting UV
density, and a viewport stretch overlay written into a corner color
attribute.

Both features follow the same backup convention as `preview.py`: the state a
toggle overwrites is recorded on the mesh before anything is written, and
restored exactly on disable. The checker backup is a JSON string on the mesh
ID (slot material names plus per-polygon material indices), so it survives
saving and reloading the file.
"""

import json
import math

import bmesh
import bpy


CHECKER_MAT_PREFIX = "IUV_Checker_"
CHECKER_IMG_PREFIX = "IUV_CheckerImg_"
BACKUP_PROP_KEY = "iuv_checker_orig_materials"
STRETCH_ATTR_NAME = "IUV_Stretch_Map"

_AREA_EPSILON = 1e-12


# =============================================================================
# Checker material
# =============================================================================

def get_or_create_checker_material(resolution=1024, pattern='COLOR_GRID'):
    """
    Returns the shared checker material for this resolution and pattern,
    creating the generated image and the node material on first use.
    """
    try:
        res = max(64, int(resolution))
    except (TypeError, ValueError):
        res = 1024
    pat = 'UV_GRID' if pattern == 'UV_GRID' else 'COLOR_GRID'

    image_name = f"{CHECKER_IMG_PREFIX}{pat}_{res}"
    mat_name = f"{CHECKER_MAT_PREFIX}{pat}_{res}"

    image = bpy.data.images.get(image_name)
    if image is None:
        try:
            image = bpy.data.images.new(image_name, width=res, height=res)
        except TypeError:
            image = bpy.data.images.new(image_name, res, res)
        try:
            image.generated_type = pat
            image.generated_width = res
            image.generated_height = res
        except AttributeError:
            # Older builds expose fewer generated-image fields; the default
            # generated content is still a valid visual reference.
            pass

    material = bpy.data.materials.get(mat_name)
    if material is None:
        material = bpy.data.materials.new(mat_name)

    try:
        material.use_nodes = True
    except Exception:
        pass

    node_tree = getattr(material, "node_tree", None)
    if node_tree is None:
        return material

    output = None
    principled = None
    tex = None
    for node in node_tree.nodes:
        node_type = getattr(node, "type", "")
        if node_type == 'OUTPUT_MATERIAL' and output is None:
            output = node
        elif node_type == 'BSDF_PRINCIPLED' and principled is None:
            principled = node
        elif node_type == 'TEX_IMAGE' and getattr(node, "image", None) == image:
            tex = node

    if output is None:
        try:
            output = node_tree.nodes.new('ShaderNodeOutputMaterial')
        except Exception:
            return material
    if principled is None:
        try:
            principled = node_tree.nodes.new('ShaderNodeBsdfPrincipled')
        except Exception:
            return material
    if tex is None:
        try:
            tex = node_tree.nodes.new('ShaderNodeTexImage')
            tex.image = image
            try:
                tex.interpolation = 'Closest'
            except AttributeError:
                pass
        except Exception:
            return material

    try:
        if not tex.outputs['Color'].is_linked:
            node_tree.links.new(tex.outputs['Color'], principled.inputs['Base Color'])
    except Exception:
        pass
    try:
        if not principled.outputs['BSDF'].is_linked:
            node_tree.links.new(principled.outputs['BSDF'], output.inputs['Surface'])
    except Exception:
        pass

    return material


OBJ_BACKUP_PROP_KEY = "iuv_checker_obj_backup"
STRETCH_PREV_COLOR_KEY = "iuv_stretch_prev_active_color"


def is_checker_active(obj):
    """True when `obj` is a mesh carrying a checker backup."""
    if obj is None or getattr(obj, "type", None) != 'MESH':
        return False
    mesh = getattr(obj, "data", None)
    if mesh is None:
        return False
    try:
        return (BACKUP_PROP_KEY in mesh) or (OBJ_BACKUP_PROP_KEY in obj)
    except (TypeError, KeyError):
        return False


def _read_backup(mesh):
    """Parses the checker backup JSON. Returns (slots, indices, fake_users) or None."""
    try:
        raw = mesh[BACKUP_PROP_KEY]
    except (KeyError, TypeError):
        return None
    try:
        data = json.loads(raw)
        slots = list(data.get("slots", []))
        indices = list(data.get("indices", []))
        fake_users = dict(data.get("fake_users", {}) or {})
    except (ValueError, TypeError, AttributeError):
        return None
    return slots, indices, fake_users


def _write_backup(mesh, slots, indices, fake_users=None):
    payload = {"slots": slots, "indices": indices}
    if fake_users:
        payload["fake_users"] = dict(fake_users)
    try:
        mesh[BACKUP_PROP_KEY] = json.dumps(payload)
    except (TypeError, OverflowError):
        pass


def _read_obj_slot_backup(obj):
    try:
        raw = obj[OBJ_BACKUP_PROP_KEY]
        data = json.loads(raw)
        return dict(data.get("obj_slots", {}) or {}), dict(data.get("fake_users", {}) or {})
    except Exception:
        return None


def _write_obj_slot_backup(obj, obj_slots, fake_users=None):
    payload = {"obj_slots": obj_slots}
    if fake_users:
        payload["fake_users"] = dict(fake_users)
    try:
        obj[OBJ_BACKUP_PROP_KEY] = json.dumps(payload)
    except (TypeError, OverflowError):
        pass


def _protect_material_fake_user(mat, fake_users):
    """Protects single-user materials from being purged across .blend save/reload."""
    if mat is None:
        return
    name = getattr(mat, "name", None)
    if not name or name in fake_users:
        return
    try:
        fake_users[name] = bool(getattr(mat, "use_fake_user", False))
        mat.use_fake_user = True
    except Exception:
        pass


def _restore_material_fake_users(fake_users):
    for name, prev in (fake_users or {}).items():
        mat = bpy.data.materials.get(name) if name else None
        if mat is not None:
            try:
                mat.use_fake_user = bool(prev)
            except Exception:
                pass


def _assign_checker(obj, material):
    """Points every material slot at `material`, creating one slot if needed."""
    slots = getattr(obj, "material_slots", None)
    if not slots:
        materials = getattr(obj.data, "materials", None)
        if materials is None:
            return 0
        try:
            materials.append(material)
        except Exception:
            return 0
        return 1
    count = 0
    for slot in slots:
        try:
            slot.material = material
            count += 1
        except Exception:
            continue
    return count


def enable_checker(obj, resolution=1024, pattern='COLOR_GRID'):
    """
    Turns the checker material on for `obj`.

    The first call records the original slots and per-polygon material indices
    on the mesh. A call while the checker is already active only swaps the
    assigned checker material (new resolution/pattern); the original backup is
    never overwritten. Returns True when the checker is on afterwards.
    """
    if obj is None or getattr(obj, "type", None) != 'MESH':
        return False
    mesh = getattr(obj, "data", None)
    if mesh is None:
        return False

    material = get_or_create_checker_material(resolution, pattern)

    if is_checker_active(obj):
        _assign_checker(obj, material)
        return True

    # Capture DATA-linked slots from mesh.materials and OBJECT-linked slots per object.
    mesh_mats = getattr(mesh, "materials", None) or ()
    slots = []
    mesh_fake_users = {}
    for mat in mesh_mats:
        slots.append(mat.name if mat is not None else None)
        _protect_material_fake_user(mat, mesh_fake_users)

    obj_slots = {}
    obj_fake_users = {}
    for idx, slot in enumerate(getattr(obj, "material_slots", None) or ()):
        if getattr(slot, "link", 'DATA') == 'OBJECT':
            mat = getattr(slot, "material", None)
            obj_slots[str(idx)] = mat.name if mat is not None else None
            _protect_material_fake_user(mat, obj_fake_users)

    indices = []
    for poly in getattr(mesh, "polygons", None) or ():
        try:
            indices.append(int(poly.material_index))
        except (TypeError, ValueError):
            indices.append(0)

    if BACKUP_PROP_KEY not in mesh:
        _write_backup(mesh, slots, indices, mesh_fake_users)
    if obj_slots:
        _write_obj_slot_backup(obj, obj_slots, obj_fake_users)

    assigned = _assign_checker(obj, material)
    if assigned == 0 and not (getattr(obj, "material_slots", None)):
        # No slot could be created or filled: leave no dangling backup.
        _restore_material_fake_users(mesh_fake_users)
        _restore_material_fake_users(obj_fake_users)
        try:
            del mesh[BACKUP_PROP_KEY]
        except (KeyError, TypeError):
            pass
        try:
            del obj[OBJ_BACKUP_PROP_KEY]
        except (KeyError, TypeError):
            pass
        return False
    return True


def disable_checker(obj):
    """
    Restores the exact original material slots (both DATA and OBJECT linked)
    and polygon material indices, then removes the backup. Returns False when
    the checker was not active.
    """
    if obj is None or getattr(obj, "type", None) != 'MESH':
        return False
    mesh = getattr(obj, "data", None)
    if mesh is None or not is_checker_active(obj):
        return False

    backup = _read_backup(mesh)
    obj_backup = _read_obj_slot_backup(obj)
    # The keys go first: even a half-restore must not leave the mesh marked
    # as checker-active, or a later toggle would skip the capture.
    try:
        del mesh[BACKUP_PROP_KEY]
    except (KeyError, TypeError):
        pass
    try:
        del obj[OBJ_BACKUP_PROP_KEY]
    except (KeyError, TypeError):
        pass

    restored_any = False
    if backup is not None:
        slots, indices, mesh_fake_users = backup
        materials = getattr(mesh, "materials", None)
        if materials is not None:
            slot_names = [name if isinstance(name, str) else None for name in slots]
            if not slot_names:
                try:
                    materials.clear()
                except Exception:
                    pass
            else:
                while len(materials) > len(slot_names):
                    try:
                        materials.pop(index=-1)
                    except Exception:
                        break
                while len(materials) < len(slot_names):
                    try:
                        materials.append(None)
                    except Exception:
                        break
                for i, name in enumerate(slot_names):
                    mat = bpy.data.materials.get(name) if name else None
                    try:
                        materials[i] = mat
                    except Exception:
                        continue

            polygon_count = len(getattr(mesh, "polygons", None) or ())
            slot_count = len(materials) if slot_names else 0
            for i, value in enumerate(indices):
                if i >= polygon_count:
                    break
                try:
                    index = int(value)
                except (TypeError, ValueError):
                    continue
                if index >= slot_count:
                    index = max(slot_count - 1, 0)
                try:
                    mesh.polygons[i].material_index = index
                except Exception:
                    continue
            _restore_material_fake_users(mesh_fake_users)
            restored_any = True

    if obj_backup is not None:
        obj_slots, obj_fake_users = obj_backup
        mslots = getattr(obj, "material_slots", None) or ()
        for k, name in obj_slots.items():
            try:
                idx = int(k)
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(mslots):
                mat = bpy.data.materials.get(name) if name else None
                try:
                    mslots[idx].material = mat
                except Exception:
                    continue
        _restore_material_fake_users(obj_fake_users)
        restored_any = True

    try:
        mesh.update()
    except Exception:
        pass
    return restored_any


def _dedupe_mesh_objects(objs):
    """Deduplicates mesh objects by underlying mesh datablock."""
    unique = []
    seen = set()
    for obj in (objs or []):
        if obj is None or getattr(obj, "type", None) != 'MESH':
            continue
        mesh = getattr(obj, "data", None)
        if mesh is None:
            continue
        key = mesh.as_pointer() if hasattr(mesh, "as_pointer") else id(mesh)
        if key in seen:
            continue
        seen.add(key)
        unique.append(obj)
    return unique


def toggle_checker(objs, resolution=1024, pattern='COLOR_GRID'):
    """
    Toggles the checker on every mesh in `objs` (handling both shared mesh
    datablocks and per-object OBJECT-linked material slots).

    Returns (enabled, count): `count` is the number of unique meshes changed.
    """
    all_meshes = [
        obj for obj in (objs or [])
        if obj is not None and getattr(obj, "type", None) == 'MESH' and getattr(obj, "data", None) is not None
    ]
    unique_meshes = _dedupe_mesh_objects(all_meshes)
    if not unique_meshes:
        return False, 0

    if any(is_checker_active(obj) for obj in all_meshes):
        changed_ptrs = set()
        for obj in all_meshes:
            if disable_checker(obj):
                ptr = obj.data.as_pointer() if hasattr(obj.data, "as_pointer") else id(obj.data)
                changed_ptrs.add(ptr)
        return False, len(changed_ptrs)

    changed_ptrs = set()
    for obj in all_meshes:
        if enable_checker(obj, resolution, pattern):
            ptr = obj.data.as_pointer() if hasattr(obj.data, "as_pointer") else id(obj.data)
            changed_ptrs.add(ptr)
    return True, len(changed_ptrs)


def resolution_from_settings(settings):
    """
    Maps `texture_resolution_mode` to a pixel resolution for the checker image.
    """
    mode = str(getattr(settings, "texture_resolution_mode", "2K") or "2K")
    if mode == '1K':
        return 1024
    if mode == '4K':
        return 4096
    if mode == 'CUSTOM':
        try:
            return max(64, int(getattr(settings, "custom_texture_resolution", 2048)))
        except (TypeError, ValueError):
            return 2048
    return 2048


# =============================================================================
# Stretch overlay (per-face stretch score as a corner color attribute)
# =============================================================================

def _polygon_area_2d(points):
    """Shoelace area of a polygon given as (u, v) points."""
    total = 0.0
    n = len(points)
    for i in range(n):
        u1, v1 = points[i]
        u2, v2 = points[(i + 1) % n]
        total += u1 * v2 - u2 * v1
    return abs(total) * 0.5


def _corner_angles(points):
    """Interior angles, in degrees, of a polygon given as points."""
    angles = []
    n = len(points)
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


def _face_uv_geometry(face, layer):
    """Returns (uv_area, uv_points) for a bmesh face on the given UV layer."""
    points = []
    for loop in face.loops:
        uv = loop[layer].uv
        points.append((float(uv[0]), float(uv[1])))
    return _polygon_area_2d(points), points


def _face_mean_angle_error(face, uv_points):
    """
    Mean absolute difference between the 3D and the UV corner angles of a
    bmesh face, normalized to [0..1] over 180 degrees.
    """
    corners_3d = [tuple(loop.vert.co) for loop in face.loops]
    if len(corners_3d) != len(uv_points) or len(corners_3d) < 3:
        return None
    angles_3d = _corner_angles(corners_3d)
    angles_uv = _corner_angles(uv_points)

    errors = [
        abs(a3 - a2) for a3, a2 in zip(angles_3d, angles_uv)
        if a3 is not None and a2 is not None
    ]
    if not errors:
        return None
    return sum(errors) / len(errors) / 180.0


def compute_face_stretch_scores(obj, uv_layer_name=None):
    """
    Per-face stretch score in [0.0..1.0] on the active (or named) UV layer.

    The score combines two independent errors, in the same spirit as
    `distortion.py`: how far the face's UV area per unit of 3D area sits from
    the mesh mean (area stretch), and how far its corner angles drifted
    (angle stretch). The result is normalized so the worst face of the mesh
    reads 1.0.

    Zero-area faces score 0.0; a missing UV layer yields an empty list.
    """
    if obj is None or getattr(obj, "type", None) != 'MESH':
        return []
    mesh = getattr(obj, "data", None)
    if mesh is None:
        return []

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        if not bm.faces:
            return []

        uv_layers = bm.loops.layers.uv
        layer = uv_layers.get(uv_layer_name) if uv_layer_name else None
        if layer is None:
            try:
                layer = uv_layers.active
            except Exception:
                layer = None
        if layer is None and len(uv_layers):
            layer = uv_layers[0]
        if layer is None:
            return []

        densities = []
        angle_terms = []
        for face in bm.faces:
            area_3d = face.calc_area()
            if area_3d <= _AREA_EPSILON:
                # A degenerate face carries no measurable stretch.
                densities.append(None)
                angle_terms.append(None)
                continue

            uv_area, uv_points = _face_uv_geometry(face, layer)
            densities.append(uv_area / area_3d)

            if uv_area <= 1e-14:
                # Fully collapsed in UV: maximum angle term; the area term
                # below already saturates through the normalization.
                angle_terms.append(1.0)
            else:
                angle_terms.append(_face_mean_angle_error(face, uv_points))

        valid = [d for d in densities if d is not None and math.isfinite(d)]
        if not valid:
            return [0.0] * len(bm.faces)
        mean_density = sum(valid) / len(valid)

        raw = []
        for density, angle_term in zip(densities, angle_terms):
            if density is None:
                raw.append(0.0)
                continue
            if not math.isfinite(density):
                raw.append(0.0)
                continue
            area_term = abs(density - mean_density) / max(mean_density, 1e-12)
            angle = angle_term if angle_term is not None else 0.0
            raw.append(0.5 * area_term + 0.5 * angle)

        peak = max(raw) if raw else 0.0
        if not math.isfinite(peak) or peak <= 1e-9:
            return [0.0] * len(raw)
        return [min(1.0, value / peak) for value in raw]
    finally:
        bm.free()


def _stretch_ramp(score):
    """
    Maps [0.0..1.0] onto blue -> green -> yellow -> red (RGBA tuple).
    """
    s = min(1.0, max(0.0, float(score)))
    if s <= 1.0 / 3.0:
        t = s * 3.0
        color = (0.0, t, 1.0 - t)
    elif s <= 2.0 / 3.0:
        t = (s - 1.0 / 3.0) * 3.0
        color = (t, 1.0, 0.0)
    else:
        t = (s - 2.0 / 3.0) * 3.0
        color = (1.0, 1.0 - t, 0.0)
    return (color[0], color[1], color[2], 1.0)


def apply_stretch_color_attribute(obj, uv_layer_name=None):
    """
    Writes the per-face stretch score into the `IUV_Stretch_Map` corner color
    attribute and makes it active. Returns False on missing UVs or when the
    attribute cannot be created.
    """
    if obj is None or getattr(obj, "type", None) != 'MESH':
        return False
    mesh = getattr(obj, "data", None)
    if mesh is None:
        return False

    scores = compute_face_stretch_scores(obj, uv_layer_name)
    if not scores:
        return False

    attributes = getattr(mesh, "color_attributes", None)
    if attributes is None:
        return False

    existing = attributes.get(STRETCH_ATTR_NAME)
    if existing is None:
        # Preserve previous active color attribute name so clearing restores it.
        prev_active = getattr(attributes, "active_color", None)
        if prev_active is not None and getattr(prev_active, "name", None) != STRETCH_ATTR_NAME:
            try:
                mesh[STRETCH_PREV_COLOR_KEY] = str(prev_active.name)
            except Exception:
                pass
    else:
        try:
            attributes.remove(existing)
        except Exception:
            pass

    attribute = None
    for attr_type in ('BYTE_COLOR', 'FLOAT_COLOR'):
        try:
            attribute = attributes.new(STRETCH_ATTR_NAME, attr_type, 'CORNER')
        except Exception:
            attribute = None
        if attribute is not None:
            break
    if attribute is None:
        return False

    loop_count = len(getattr(mesh, "loops", []) or [])
    colors = [0.0] * (loop_count * 4)
    for poly in getattr(mesh, "polygons", None) or ():
        index = getattr(poly, "index", 0)
        score = scores[index] if 0 <= index < len(scores) else 0.0
        r, g, b, a = _stretch_ramp(score)
        start = getattr(poly, "loop_start", 0)
        for i in range(start, min(start + len(poly.vertices), loop_count)):
            base = i * 4
            colors[base] = r
            colors[base + 1] = g
            colors[base + 2] = b
            colors[base + 3] = a

    written = False
    try:
        attribute.data.foreach_set("color", colors)
        written = True
    except Exception:
        try:
            for i in range(loop_count):
                base = i * 4
                attribute.data[i].color = (
                    colors[base], colors[base + 1],
                    colors[base + 2], colors[base + 3],
                )
            written = True
        except Exception:
            written = False
    if not written:
        try:
            attributes.remove(attribute)
        except Exception:
            pass
        return False

    try:
        attributes.active_color = attribute
    except Exception:
        # Viewport may keep a previous active attribute; the data is there.
        pass

    try:
        mesh.update()
    except Exception:
        pass
    return True


def has_stretch_overlay(obj):
    """True when `obj` is a mesh carrying the stretch color attribute."""
    if obj is None or getattr(obj, "type", None) != 'MESH':
        return False
    mesh = getattr(obj, "data", None)
    attributes = getattr(mesh, "color_attributes", None) if mesh else None
    return attributes is not None and attributes.get(STRETCH_ATTR_NAME) is not None


def clear_stretch_color_attribute(obj):
    """
    Removes the `IUV_Stretch_Map` color attribute if present.
    Returns True when an attribute was removed.
    """
    if obj is None or getattr(obj, "type", None) != 'MESH':
        return False
    mesh = getattr(obj, "data", None)
    attributes = getattr(mesh, "color_attributes", None) if mesh else None
    if attributes is None:
        return False
    attribute = attributes.get(STRETCH_ATTR_NAME)
    if attribute is None:
        return False
    try:
        attributes.remove(attribute)
    except Exception:
        return False
    prev_name = None
    try:
        prev_name = mesh.get(STRETCH_PREV_COLOR_KEY)
        if STRETCH_PREV_COLOR_KEY in mesh:
            del mesh[STRETCH_PREV_COLOR_KEY]
    except Exception:
        prev_name = None
    if isinstance(prev_name, str) and prev_name:
        prev_attr = attributes.get(prev_name)
        if prev_attr is not None:
            try:
                attributes.active_color = prev_attr
            except Exception:
                pass
    try:
        mesh.update()
    except Exception:
        pass
    return True


def toggle_stretch_overlay(objs):
    """
    Toggles the stretch overlay on every unique mesh datablock in `objs`.

    Handles Edit Mode safely by temporarily switching to Object Mode and
    restoring the previous mode afterwards.
    """
    meshes = _dedupe_mesh_objects(objs)
    if not meshes:
        return False, 0

    active_obj = getattr(bpy.context, "active_object", None)
    prev_mode = getattr(active_obj, "mode", 'OBJECT') if active_obj is not None else 'OBJECT'
    switched = False
    if prev_mode != 'OBJECT':
        try:
            bpy.ops.object.mode_set(mode='OBJECT')
            switched = True
        except Exception:
            switched = False

    try:
        if any(has_stretch_overlay(obj) for obj in meshes):
            count = sum(1 for obj in meshes if clear_stretch_color_attribute(obj))
            return False, count

        count = sum(1 for obj in meshes if apply_stretch_color_attribute(obj))
        return True, count
    finally:
        if switched and active_obj is not None:
            try:
                bpy.context.view_layer.objects.active = active_obj
                bpy.ops.object.mode_set(mode=prev_mode)
            except Exception:
                pass
