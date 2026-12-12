# pylint: disable=invalid-name
"""Intelligent UV Mapping — preview / apply / discard operators."""

import bpy

from .. import preview
from ..uv_executor import MinimalUVExecutor
from ..validation import ContextGuard


def _settings(context):
    scene = getattr(context, "scene", None)
    return getattr(scene, "intelligent_uv_settings", None)


def _target_layer(settings, mesh=None):
    fallback = str(getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV")
    if mesh is not None:
        stored_name, _ = preview.get_pending_target(mesh, fallback=None)
        if stored_name:
            return stored_name
        resolved_name, _ = MinimalUVExecutor.resolve_target_uv_layer(mesh, settings)
        return resolved_name
    return fallback


def _mesh_key(mesh):
    if mesh is None:
        return ("none", 0)
    as_ptr = getattr(mesh, "as_pointer", None)
    if callable(as_ptr):
        try:
            return ("ptr", int(as_ptr()))
        except Exception:
            pass
    return ("id", id(mesh))


def _preview_target_objects(context, settings=None):
    """Unique mesh objects targeted by Preview (respecting process_selected)."""
    if settings is None:
        settings = _settings(context)
    process_selected = bool(getattr(settings, "process_selected", False)) if settings is not None else False
    if process_selected:
        selected = list(getattr(context, "selected_objects", ()) or ())
        candidates = [o for o in selected if o is not None and getattr(o, "type", None) == 'MESH']
        if not candidates:
            active = ContextGuard.get_context_object(context)
            if active is not None and getattr(active, "type", None) == 'MESH':
                candidates = [active]
    else:
        active = ContextGuard.get_context_object(context)
        candidates = [active] if (active is not None and getattr(active, "type", None) == 'MESH') else []

    unique = []
    seen = set()
    for item in candidates:
        mesh = getattr(item, "data", None)
        if mesh is None:
            continue
        key = _mesh_key(mesh)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _pending_target_objects(context):
    """Unique mesh objects in the current View Layer (or active) with a pending preview."""
    candidates = []
    active = ContextGuard.get_context_object(context)
    if active is not None and getattr(active, "type", None) == 'MESH':
        candidates.append(active)
    selected = list(getattr(context, "selected_objects", ()) or ())
    for item in selected:
        if item is not None and getattr(item, "type", None) == 'MESH':
            candidates.append(item)
    view_layer = getattr(context, "view_layer", None)
    vl_objects = getattr(view_layer, "objects", None) if view_layer is not None else None
    if vl_objects is not None:
        try:
            for item in vl_objects:
                if item is not None and getattr(item, "type", None) == 'MESH':
                    candidates.append(item)
        except Exception:
            pass

    if not candidates:
        return []

    pending = []
    seen = set()
    for item in candidates:
        mesh = getattr(item, "data", None)
        if mesh is None:
            continue
        key = _mesh_key(mesh)
        if key in seen:
            continue
        seen.add(key)
        if preview.has_pending(mesh):
            pending.append(item)
    return pending


def _mesh_poll(context):
    if _settings(context) is None:
        return False
    return bool(_preview_target_objects(context))


class IntelligentUV_OT_Preview(bpy.types.Operator):
    """Runs the unwrap, keeping everything it overwrites so it can be undone."""

    bl_idname = "intelligent_uv.preview"
    bl_label = "Preview"
    bl_description = (
        "Unwrap, but record the seams and UVs first so the result can be "
        "discarded exactly. Blender's own undo cannot be relied on here: the "
        "run enters Edit Mode repeatedly and calls operators that push their "
        "own undo steps"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        settings = _settings(context)
        if settings is None:
            return False
        targets = _preview_target_objects(context, settings)
        if not targets:
            return False
        # One preview at a time: a second capture would overwrite the first
        # backup and strand the original state.
        return not any(preview.has_pending(o.data) for o in targets)

    def execute(self, context):
        settings = _settings(context)
        targets = _preview_target_objects(context, settings)
        if not targets:
            self.report({'ERROR'}, "Select a mesh object first.")
            return {'CANCELLED'}

        if context.mode != 'OBJECT':
            try:
                bpy.ops.object.mode_set(mode='OBJECT')
            except Exception as exc:
                self.report({'ERROR'}, f"Could not switch to Object Mode: {exc}")
                return {'CANCELLED'}

        if bool(getattr(settings, "dry_run", False)):
            self.report(
                {'WARNING'},
                "Dry run is enabled; preview was not started because nothing "
                "would be written."
            )
            return {'CANCELLED'}

        captured = []
        for item in targets:
            target_name, will_create = MinimalUVExecutor.resolve_target_uv_layer(
                item.data, settings
            )
            ok, messages = preview.capture(
                item.data, target_name, created_by_preview=will_create
            )
            if not ok:
                for prev_mesh, prev_target in captured:
                    preview.clear_backups(prev_mesh, prev_target)
                for message in messages:
                    self.report({'WARNING'}, f"{item.name}: {message}")
                self.report(
                    {'ERROR'},
                    "Could not record the current state, so the run was not "
                    "started. Use Unwrap if you want to proceed without a preview."
                )
                return {'CANCELLED'}
            captured.append((item.data, target_name))

        try:
            status = bpy.ops.intelligent_uv.run()
        except Exception as exc:
            self.report({'ERROR'}, f"The run failed: {exc}")
            # The mesh may be half written; put it back rather than leaving a
            # preview the user did not get to see.
            for mesh_item, target_name in captured:
                reverted_ok, revert_msgs = preview.revert(mesh_item, target_name)
                if not reverted_ok:
                    for message in revert_msgs:
                        self.report({'WARNING'}, message)
            return {'CANCELLED'}

        if status == {'RUNNING_MODAL'}:
            self.report(
                {'INFO'},
                "Preview started asynchronously. Use Apply or Discard once "
                "it finishes."
            )
            return {'FINISHED'}

        if status != {'FINISHED'}:
            all_reverted = True
            for mesh_item, target_name in captured:
                reverted_ok, revert_msgs = preview.revert(mesh_item, target_name)
                if not reverted_ok:
                    all_reverted = False
                    for message in revert_msgs:
                        self.report({'WARNING'}, message)
            if not all_reverted:
                self.report(
                    {'ERROR'},
                    "The run was cancelled; preview could not be fully "
                    "reverted."
                )
            else:
                self.report({'ERROR'}, "The run was cancelled; preview reverted.")
            return {'CANCELLED'}

        self.report(
            {'INFO'},
            "Preview ready. Keep it with Apply, or put the mesh back with "
            "Discard."
        )
        return {'FINISHED'}


class IntelligentUV_OT_ApplyPreview(bpy.types.Operator):
    """Keeps the previewed result and drops the recorded state."""

    bl_idname = "intelligent_uv.apply_preview"
    bl_label = "Apply"
    bl_description = "Keep this result and delete the recorded previous state"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        if _settings(context) is None:
            return False
        obj = ContextGuard.get_context_object(context)
        if obj is not None and getattr(obj, "type", None) == 'MESH' and preview.has_pending(obj.data):
            return True
        if obj is None and not (getattr(context, "selected_objects", None) or ()):
            return False
        return bool(_pending_target_objects(context))

    def execute(self, context):
        settings = _settings(context)
        targets = _pending_target_objects(context)
        if not targets:
            return {'CANCELLED'}

        removed_parts = []
        for item in targets:
            removed = preview.clear_backups(
                item.data, _target_layer(settings, item.data)
            )
            for part in removed:
                if part not in removed_parts:
                    removed_parts.append(part)

        suffix = (
            f" ({len(targets)} meshes)" if len(targets) > 1 else ""
        )
        self.report(
            {'INFO'},
            f"Preview applied{suffix}."
            + (f" Dropped the recorded {' and '.join(removed_parts)}." if removed_parts else "")
        )
        return {'FINISHED'}


class IntelligentUV_OT_DiscardPreview(bpy.types.Operator):
    """Puts the mesh back exactly as it was before the preview."""

    bl_idname = "intelligent_uv.discard_preview"
    bl_label = "Discard"
    bl_description = (
        "Restore the seams and UVs recorded before the preview, and remove "
        "the UV layer if the preview created it"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if _settings(context) is None:
            return False
        obj = ContextGuard.get_context_object(context)
        if obj is not None and getattr(obj, "type", None) == 'MESH' and preview.has_pending(obj.data):
            return True
        if obj is None and not (getattr(context, "selected_objects", None) or ()):
            return False
        return bool(_pending_target_objects(context))

    def execute(self, context):
        settings = _settings(context)
        targets = _pending_target_objects(context)
        if not targets:
            return {'CANCELLED'}

        if context.mode != 'OBJECT':
            try:
                bpy.ops.object.mode_set(mode='OBJECT')
            except Exception as exc:
                self.report({'ERROR'}, f"Could not switch to Object Mode: {exc}")
                return {'CANCELLED'}

        all_ok = True
        multi = len(targets) > 1
        for item in targets:
            ok, results = preview.restore(
                item.data, _target_layer(settings, item.data)
            )
            if not ok:
                all_ok = False
            for levels, message in preview.restore_messages(ok, results):
                prefix = f"{item.name}: " if multi else ""
                self.report(levels, f"{prefix}{message}")

        # A half restore is not a discard: saying FINISHED here is what made
        # the operator report "back as it was" over a mesh that was not.
        return {'FINISHED'} if all_ok else {'CANCELLED'}


PREVIEW_CLASSES = (
    IntelligentUV_OT_Preview,
    IntelligentUV_OT_ApplyPreview,
    IntelligentUV_OT_DiscardPreview,
)
