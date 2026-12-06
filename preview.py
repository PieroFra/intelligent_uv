# pylint: disable=invalid-name
"""
Intelligent UV Mapping — NON-DESTRUCTIVE PREVIEW

Lets a run be looked at before it is kept.

Unwrapping overwrites two things that are expensive to recreate by hand: the
seams on the mesh and whatever was in the target UV layer. Blender's undo is
the usual safety net and it is not one here — the run enters and leaves Edit
Mode several times, calls operators that push their own undo steps, and on the
external path shells out to another process entirely. Pressing Ctrl+Z after that
lands somewhere unpredictable in the middle of the pipeline rather than before
it.

So the state is captured explicitly, before anything is written, and restored
exactly on request. Seams go into a boolean edge attribute rather than a Python
list because the list would not survive saving the file, closing Blender and
coming back to a preview still waiting to be judged.

The backup lives on the mesh and is removed the moment the preview is accepted,
or when a discard has put both the UVs and the seams back. A discard that only
half succeeded keeps it: it is then the only copy of what the run overwrote.
"""


from .utils import loop_uv, set_loop_uv

SEAM_BACKUP = "iuv_seam_backup"
UV_BACKUP_SUFFIX = "_preview_backup"
PREVIEW_TARGET_KEY = "iuv_preview_target_layer"
PREVIEW_CREATED_KEY = "iuv_preview_created"
PREVIEW_ACTIVE_KEY = "iuv_preview_active_layer"
_META_CACHE = {}
_ACTIVE_CACHE = {}


def _set_saved_active(mesh, name):
    """Records which UV layer was active before the preview ran."""
    if mesh is None:
        return
    value = str(name or "")
    _ACTIVE_CACHE[id(mesh)] = value
    try:
        mesh[PREVIEW_ACTIVE_KEY] = value
    except (TypeError, AttributeError):
        pass


def _get_saved_active(mesh):
    """Returns the recorded pre-preview active UV layer name (may be empty)."""
    if mesh is None:
        return ""
    try:
        if PREVIEW_ACTIVE_KEY in mesh:
            return str(mesh[PREVIEW_ACTIVE_KEY] or "")
    except (TypeError, AttributeError, KeyError):
        pass
    return _ACTIVE_CACHE.get(id(mesh), "")


def set_pending_target(mesh, uv_layer_name, created_by_preview):
    """Stores the resolved preview target UV layer name and creation flag."""
    if mesh is None:
        return
    name = str(uv_layer_name or "")
    created = bool(created_by_preview)
    _META_CACHE[id(mesh)] = (name, created)
    try:
        mesh[PREVIEW_TARGET_KEY] = name
        mesh[PREVIEW_CREATED_KEY] = 1 if created else 0
    except (TypeError, AttributeError):
        pass


def get_pending_target(mesh, fallback=None):
    """Returns (target_uv_layer_name, created_by_preview_or_None)."""
    if mesh is None:
        return fallback, None
    name = None
    created = None
    try:
        if PREVIEW_TARGET_KEY in mesh:
            name = str(mesh[PREVIEW_TARGET_KEY] or "") or None
        if PREVIEW_CREATED_KEY in mesh:
            created = bool(mesh[PREVIEW_CREATED_KEY])
    except (TypeError, AttributeError, KeyError):
        pass
    if name is None and id(mesh) in _META_CACHE:
        cached_name, cached_created = _META_CACHE[id(mesh)]
        name = cached_name or None
        if created is None:
            created = cached_created
    return (name or fallback), created


def clear_pending_target(mesh):
    """Clears stored preview target metadata from `mesh`."""
    if mesh is None:
        return
    _META_CACHE.pop(id(mesh), None)
    _ACTIVE_CACHE.pop(id(mesh), None)
    for key in (PREVIEW_TARGET_KEY, PREVIEW_CREATED_KEY, PREVIEW_ACTIVE_KEY):
        try:
            if key in mesh:
                del mesh[key]
        except (TypeError, AttributeError, KeyError):
            pass


def _edge_count(mesh):
    return len(getattr(mesh, "edges", []))


def save_seams(mesh):
    """
    Copies the current seams into a boolean edge attribute.

    Returns (ok, message).
    """
    edges = getattr(mesh, "edges", None)
    attributes = getattr(mesh, "attributes", None)

    if edges is None or attributes is None:
        return False, "This mesh does not expose edges or attributes."

    count = len(edges)
    if count == 0:
        return False, "The mesh has no edges."

    existing = attributes.get(SEAM_BACKUP)
    if existing is not None:
        try:
            attributes.remove(existing)
        except Exception as exc:
            return False, f"Could not clear the previous seam backup: {exc}"

    try:
        attribute = attributes.new(SEAM_BACKUP, 'BOOLEAN', 'EDGE')
    except Exception as exc:
        return False, f"Could not create the seam backup: {exc}"

    try:
        flags = [False] * count
        edges.foreach_get("use_seam", flags)
        attribute.data.foreach_set("value", flags)
    except Exception:
        # A: foreach_get/set on these is not available on every build.
        try:
            for i in range(count):
                attribute.data[i].value = bool(edges[i].use_seam)
        except Exception as exc:
            try:
                attributes.remove(attribute)
            except Exception:
                pass
            return False, f"Could not record the seams: {exc}"

    return True, f"Recorded {sum(1 for e in edges if e.use_seam)} existing seams."


def restore_seams(mesh):
    """Puts the recorded seams back. Returns (ok, message)."""
    edges = getattr(mesh, "edges", None)
    attributes = getattr(mesh, "attributes", None)

    if edges is None or attributes is None:
        return False, "This mesh does not expose edges or attributes."

    attribute = attributes.get(SEAM_BACKUP)
    if attribute is None:
        return False, "No seam backup on this mesh."

    count = min(len(edges), len(attribute.data))

    try:
        flags = [False] * count
        attribute.data.foreach_get("value", flags)
        edges.foreach_set("use_seam", flags)
    except Exception:
        # A: same fallback as above.
        try:
            for i in range(count):
                flags[i] = bool(attribute.data[i].value)
                edges[i].use_seam = flags[i]
        except Exception as exc:
            return False, f"Could not restore the seams: {exc}"

    return True, f"Restored {sum(1 for f in flags if f)} seams."


def save_uv_layer(mesh, name):
    """
    Copies the target UV layer aside, if it exists.

    Returns (ok, message). A missing layer is not a failure: it means the run
    is creating it, and discarding should delete it rather than restore
    anything.
    """
    uv_layers = getattr(mesh, "uv_layers", None)
    if uv_layers is None:
        return False, "This mesh has no UV layers."

    source = uv_layers.get(name)
    if source is None:
        return True, "No existing UV layer to preserve."

    backup_name = f"{name}{UV_BACKUP_SUFFIX}"

    existing = uv_layers.get(backup_name)
    if existing is not None:
        uv_layers.remove(existing)

    try:
        backup = uv_layers.new(name=backup_name)
    except Exception as exc:
        return False, f"Could not create the UV backup: {exc}"

    if backup is None:
        return False, "Could not create the UV backup."

    count = min(len(source.data), len(backup.data))
    for i in range(count):
        uv = loop_uv(source, i)
        if uv is not None:
            if not set_loop_uv(backup, i, uv[0], uv[1]):
                try:
                    uv_layers.remove(backup)
                except Exception:
                    pass
                return False, f"Could not preserve UV loop {i} of '{name}'."

    return True, f"Preserved the previous '{name}'."


def restore_uv_layer(mesh, name=None):
    """Puts the preserved UV layer back, or removes the one the run created."""
    uv_layers = getattr(mesh, "uv_layers", None)
    if uv_layers is None:
        return False, "This mesh has no UV layers."

    stored_name, stored_created = get_pending_target(mesh, fallback=name)
    name = stored_name or name
    if not name:
        return False, "No target UV layer recorded for preview restore."

    backup_name = f"{name}{UV_BACKUP_SUFFIX}"
    backup = uv_layers.get(backup_name)
    target = uv_layers.get(name)

    if stored_created is True or backup is None:
        # Nothing was preserved (or preview marked it newly created).
        if target is not None:
            uv_layers.remove(target)
            return True, f"Removed '{name}', which the preview created."
        if has_pending(mesh):
            # capture() ran with no pre-existing layer and the run was
            # cancelled before creating it: nothing to put back, but the
            # pending state must still be cleared.
            return True, f"No UV layer '{name}' existed before or after the preview."
        return False, "Nothing to restore."

    if target is None:
        return False, f"'{name}' is gone; cannot restore into it."

    count = min(len(backup.data), len(target.data))
    for i in range(count):
        uv = loop_uv(backup, i)
        if uv is not None:
            set_loop_uv(target, i, uv[0], uv[1])

    return True, f"Restored the previous '{name}'."


def clear_backups(mesh, name=None):
    """Drops both backups and metadata. Called when a preview is accepted or discarded."""
    removed = []
    stored_name, _ = get_pending_target(mesh, fallback=name)
    name = stored_name or name

    attributes = getattr(mesh, "attributes", None)
    if attributes is not None:
        attribute = attributes.get(SEAM_BACKUP)
        if attribute is not None:
            try:
                attributes.remove(attribute)
                removed.append("seams")
            except Exception:
                # B: a leftover attribute is harmless but should be visible.
                print("[IUV_PREVIEW] Could not remove the seam backup.")

    uv_layers = getattr(mesh, "uv_layers", None)
    if uv_layers is not None and name:
        backup = uv_layers.get(f"{name}{UV_BACKUP_SUFFIX}")
        if backup is not None:
            try:
                uv_layers.remove(backup)
                removed.append("UVs")
            except Exception:
                print("[IUV_PREVIEW] Could not remove the UV backup.")

    clear_pending_target(mesh)
    return removed


def has_pending(mesh):
    """True when a preview on this mesh is still waiting to be judged."""
    attributes = getattr(mesh, "attributes", None)
    return attributes is not None and attributes.get(SEAM_BACKUP) is not None


def capture(mesh, uv_layer_name, created_by_preview=None):
    """
    Records everything a run is about to overwrite.

    Returns (ok, messages). Seams are captured first: if that fails there is
    no safe preview, and creating the UV backup alone would leave the mesh
    half-protected in a way that looks fine until a discard is attempted.
    """
    messages = []

    uv_layers = getattr(mesh, "uv_layers", None)
    if created_by_preview is None:
        created_flag = uv_layers is None or uv_layers.get(uv_layer_name) is None
    else:
        created_flag = bool(created_by_preview)

    # Recorded before the backup layer is created: uv_layers.new() makes the
    # new layer active, which would otherwise be mistaken for the original.
    active_name = ""
    if uv_layers is not None and uv_layers.active is not None:
        active_name = uv_layers.active.name or ""

    ok, message = save_seams(mesh)
    messages.append(message)
    if not ok:
        return False, messages

    ok, message = save_uv_layer(mesh, uv_layer_name)
    messages.append(message)
    if not ok:
        # Roll the seam backup back rather than leaving it dangling.
        clear_backups(mesh, uv_layer_name)
        return False, messages

    set_pending_target(mesh, uv_layer_name, created_flag)
    _set_saved_active(mesh, active_name)
    return True, messages


def restore(mesh, uv_layer_name=None):
    """
    Undoes a previewed run and reports each part separately.

    Returns (ok, results) where results is a list of (part, ok, message) and
    ok is True only when every part came back. The backups are dropped only
    then: while one restore has failed they are the last copy of what the run
    overwrote, and deleting them turns a bad discard into lost work.
    """
    stored_name, _ = get_pending_target(mesh, fallback=uv_layer_name)
    target_name = stored_name or uv_layer_name
    results = []

    ok_uv, message = restore_uv_layer(mesh, target_name)
    results.append(("UVs", ok_uv, message))

    ok_seams, message = restore_seams(mesh)
    results.append(("Seams", ok_seams, message))

    ok = ok_uv and ok_seams

    if ok:
        # Read before clear_backups drops the metadata; applied after, so the
        # removal of the backup layer cannot leave another layer active.
        active_name = _get_saved_active(mesh)
        clear_backups(mesh, target_name)
        if active_name:
            uv_layers = getattr(mesh, "uv_layers", None)
            if uv_layers is not None:
                layer = uv_layers.get(active_name)
                if layer is not None:
                    uv_layers.active = layer

    if hasattr(mesh, "update"):
        try:
            mesh.update()
        except Exception:
            # A: mesh.update() is not required on every Blender version.
            pass

    return ok, results


def restore_messages(ok, results):
    """
    The lines to show after a restore, as (levels, message) pairs.

    One line per part so the user can see which half came back, and a closing
    line that admits it when the mesh is not as it was.
    """
    messages = []

    for part, part_ok, message in results:
        messages.append(({"INFO"} if part_ok else {"WARNING"},
                         f"{part}: {message}"))

    if ok:
        messages.append(
            ({"INFO"}, "Preview discarded; the mesh is back as it was."))
    else:
        failed = ", ".join(part for part, part_ok, _m in results if not part_ok)
        messages.append(
            ({"WARNING"},
             f"Preview NOT undone: {failed} could not be restored. The "
             "recorded copies were kept on the mesh and the preview is still "
             "pending, so nothing is lost: put back what the restore could not "
             "find (a renamed or deleted layer, for instance) and press "
             "Discard again."))

    return messages


def revert(mesh, uv_layer_name):
    """Undoes a previewed run completely. Returns (ok, messages)."""
    ok, results = restore(mesh, uv_layer_name)
    return ok, [message for _part, _part_ok, message in results]
