# pylint: disable=invalid-name
"""Intelligent UV Mapping — shared operator base."""

import bpy

from .. import api
from ..mesh_analysis import MeshAnalyzer
from ..validation import ContextGuard


class IntelligentUVBaseOperator(bpy.types.Operator):
    """Shared analysis pipeline for the add-on operators."""

    bl_options = {'REGISTER', 'UNDO'}

    def _report(self, msg_type, message):
        if message:
            self.report({msg_type}, message)

    def _run_analysis(self, context):
        """
        Runs guard -> mesh -> material -> margin -> seam planning.

        Returns a dict on success, or None after reporting the error.
        """
        guard_result = ContextGuard.validate_for_uv(context)
        if not guard_result.ok:
            self._report("ERROR", f"Blocked: {guard_result.error_message()}")
            return None

        # The guard's warnings are non-blocking, which is not the same as
        # ignorable: they say the run cannot see what the user sees, and the
        # result will not match the viewport. Saying nothing leaves the user
        # to discover that from the output.
        for warning in getattr(guard_result, "warnings", None) or []:
            self._report("WARNING", warning)

        obj = guard_result.object
        settings = context.scene.intelligent_uv_settings

        # Seam marking and UV writes require Object Mode.
        if context.mode != 'OBJECT':
            try:
                bpy.ops.object.mode_set(mode='OBJECT')
            except Exception as exc:
                self._report("ERROR", f"Unable to switch to Object Mode: {exc}")
                return None

        try:
            mesh_analysis = MeshAnalyzer.analyze(obj.data)
        except Exception as exc:
            self._report("ERROR", f"Mesh analysis failed: {exc}")
            return None

        if not mesh_analysis.ok:
            self._report(
                "ERROR",
                "Mesh analysis failed: " + (
                    " | ".join(mesh_analysis.errors) or "unknown error."
                ),
            )
            return None

        # Pre-flight quality gate: non-manifold edges are the top cause of
        # failed unfolds downstream (RizomUV reports them as
        # BijectionFailedIslandIDs and keeps the pre-computed UVs), so warn
        # early while the mesh is still cheap to fix.
        non_manifold = len(
            getattr(mesh_analysis, "non_manifold_edges", None) or ())
        if non_manifold:
            self._report(
                "WARNING",
                f"{obj.name}: {non_manifold} non-manifold edges. Unfold "
                "may fail on the affected islands; consider Mesh > Clean Up "
                "> Merge by Distance and Select > All by Trait > "
                "Non Manifold to inspect them."
            )

        return api.analyze_and_plan(
            obj=obj,
            settings=settings,
            context=context,
            report=self._report,
            mesh_analysis=mesh_analysis,
        )
