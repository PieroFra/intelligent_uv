# pylint: disable=invalid-name
"""Intelligent UV Mapping — pre-flight check operator."""


from .. import checker
from ..mesh_analysis import MeshAnalyzer
from ..preflight import BLOCKER, Preflight
from ..validation import ContextGuard

from .base import IntelligentUVBaseOperator


def _target_mesh_objects(context):
    """Selected mesh objects, or the active mesh object when nothing is selected."""
    selected = [
        obj for obj in (getattr(context, "selected_objects", None) or ())
        if obj is not None and getattr(obj, "type", None) == 'MESH'
    ]
    if selected:
        return selected
    obj = getattr(context, "active_object", None)
    if obj is not None and getattr(obj, "type", None) == 'MESH':
        return [obj]
    return []


class IntelligentUV_OT_ToggleChecker(IntelligentUVBaseOperator):
    """Toggles the checker material on the selected meshes."""

    bl_idname = "intelligent_uv.toggle_checker"
    bl_label = "Checker"
    bl_description = (
        "Show a checker material on the selected meshes to spot UV density "
        "and texture stretch problems at a glance. Press again to restore "
        "the original materials"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(_target_mesh_objects(context))

    def execute(self, context):
        objs = _target_mesh_objects(context)
        if not objs:
            self.report({'WARNING'}, "No mesh object selected.")
            return {'CANCELLED'}

        settings = context.scene.intelligent_uv_settings
        resolution = checker.resolution_from_settings(settings)
        pattern = str(getattr(settings, "checker_pattern", 'COLOR_GRID'))

        enabled, count = checker.toggle_checker(objs, resolution, pattern)
        state = "enabled" if enabled else "disabled"
        self.report({'INFO'}, f"Checker {state} on {count} mesh(es).")
        return {'FINISHED'}


class IntelligentUV_OT_ToggleStretchMap(IntelligentUVBaseOperator):
    """Toggles the viewport stretch overlay on the selected meshes."""

    bl_idname = "intelligent_uv.toggle_stretch_map"
    bl_label = "Stretch Map"
    bl_description = (
        "Color the selected meshes from blue (low stretch) to red (high "
        "stretch) using the active UV layer. Press again to remove the "
        "overlay"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(_target_mesh_objects(context))

    def execute(self, context):
        objs = _target_mesh_objects(context)
        if not objs:
            self.report({'WARNING'}, "No mesh object selected.")
            return {'CANCELLED'}

        enabled, count = checker.toggle_stretch_overlay(objs)
        if enabled and count == 0:
            self.report(
                {'WARNING'},
                "No mesh changed: the stretch overlay needs a UV layer.",
            )
            return {'CANCELLED'}
        state = "enabled" if enabled else "disabled"
        self.report({'INFO'}, f"Stretch overlay {state} on {count} mesh(es).")
        return {'FINISHED'}


class IntelligentUV_OT_Check(IntelligentUVBaseOperator):
    """Reports what would spoil the unwrap, without changing anything."""

    bl_idname = "intelligent_uv.check"
    bl_label = "Check Mesh"
    bl_description = (
        "Look for the problems that make unwrapping fail, and say what to do "
        "about each one. Changes nothing"
    )
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        obj = ContextGuard.get_context_object(context)
        return bool(obj) and obj.type == 'MESH'

    def execute(self, context):
        obj = ContextGuard.get_context_object(context)

        if getattr(obj, "mode", 'OBJECT') == 'EDIT' and hasattr(obj, "update_from_editmode"):
            try:
                obj.update_from_editmode()
            except Exception:
                pass

        try:
            mesh_analysis = MeshAnalyzer.analyze(obj.data)
        except Exception as exc:
            self.report({'ERROR'}, f"Could not read the mesh: {exc}")
            return {'CANCELLED'}

        result = Preflight.run(obj, mesh_analysis)

        # Blockers first: a list ordered by severity is read top-down and the
        # reader stops when they have enough to act on.
        for finding in result.findings:
            level = (
                {'ERROR'} if finding.severity == BLOCKER
                else {'WARNING'} if finding.severity == "WARNING"
                else {'INFO'}
            )
            self.report(level, finding.format())

        self.report(
            {'INFO'} if result.ok else {'WARNING'}, result.summary()
        )
        return {'FINISHED'}
