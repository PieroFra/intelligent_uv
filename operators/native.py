# pylint: disable=invalid-name
"""
Intelligent UV Mapping — NATIVE PIPELINE

Everything that happens to a single object once its seams are decided: unwrap,
recover what failed, relax, measure, orient, stack, pack, report.

The order is not arbitrary and most of it is load-bearing. Recovery has to see
a finished unwrap to know what failed. Relaxation moves UVs inside islands, so
it must precede packing. Orientation and stacking change island shapes and
positions, so they precede packing too. UDIM comes last because it assumes
everything already sits in 0-1.
"""

from .. import api


class NativePipelineMixin:
    """The per-object unwrap pipeline."""

    def _run_native(self, context, state, skip_unwrap=False):
        """
        Native unwrap (optional), texel density, packing and coverage.

        Returns True when the object completed. The caller uses this instead of
        marking every object successful unconditionally, which would report a
        failed object as completed.
        """
        try:
            ok = api.run_native_pipeline(
                state=state,
                context=context,
                report=self._report,
                mark_failed=self._mark_failed,
                global_density=getattr(self, "_global_density", None),
                skip_unwrap=skip_unwrap,
            )
        except Exception:
            api.cleanup_failed_uv_layer(state)
            raise
        if not ok:
            api.cleanup_failed_uv_layer(state)
        return ok

    def _relief_cuts(self, obj, state):
        api.run_relief_cuts(obj, state, report=self._report)

    def _analyze_islands(self, state, native):
        # Region ids are per-face and survive the RizomUV round trip, so the
        # planner partition is a valid hint regardless of the native flag. The
        # parameter is kept for signature stability.
        return api.analyze_islands(state, native=native, report=self._report)

    def _final_report(self, state):
        api.build_final_report(state, report=self._report)

    # ------------------------------------------------------------------
    # Native edition fallbacks
    #
    # The native edition strips the external engine mixin from the operator,
    # so the two methods the shared pipeline calls there must exist here.
    # ------------------------------------------------------------------

    def _start_external(self, context, state, already_modal=False):
        del context, state, already_modal
        return None

    def _cleanup_bridge(self, failed=False):
        del failed
        self._bridge_ctx = None
