# pylint: disable=invalid-name
"""
Intelligent UV Mapping — BATCH QUEUE

The queue half of the Run operator, kept apart from the unwrapping itself.

Processing several objects is not a loop around a single-object run. The
external engine path is modal: it starts a process, returns control to Blender
and is called back on a timer, so the "next object" cannot be the next
iteration of a for loop — there is no loop to be in by then. The queue is
therefore explicit state that both the synchronous and the modal path advance,
which is why it reads as more machinery than the job seems to need.
"""


import bpy

from ..validation import ContextGuard
from .. import texel_density


class BatchQueueMixin:
    """Queue state and its bookkeeping. Mixed into the Run operator."""

    def _drain_queue(self, context, already_modal=False):
        """
        Processes queue items until one starts an external process or the
        queue runs out.

        This loop is what makes the native path handle more than one object:
        _process_current() only ever handles a single item.
        """
        while not self._queue_is_finished():
            status = self._process_current(context, already_modal=already_modal)
            if status is not None:
                return status

        return self._finish_batch(context, aborted=False)

    @staticmethod
    def _mesh_key(obj):
        mesh = getattr(obj, "data", None)
        if mesh is None:
            return ("no_data", id(obj))
        as_ptr = getattr(mesh, "as_pointer", None)
        if callable(as_ptr):
            try:
                return ("ptr", int(as_ptr()))
            except Exception:
                pass
        return ("id", id(mesh))

    def _build_queue(self, context):
        """Mesh objects to process, or None when there is nothing valid."""
        settings = context.scene.intelligent_uv_settings
        process_selected = bool(getattr(settings, "process_selected", False))

        if process_selected:
            selected = list(getattr(context, "selected_objects", ()) or ())
            queue = [o for o in selected if o is not None and o.type == 'MESH']
        else:
            active = ContextGuard.get_context_object(context)
            queue = [active] if (active and active.type == 'MESH') else []

        if not queue:
            self._report(
                "ERROR",
                "No selected mesh objects found. Select at least one mesh object, "
                "or disable Process Selected."
                if process_selected else
                "No active mesh object found. Select a mesh object first."
            )
            return None

        unique = []
        order = []
        groups = {}
        for obj in queue:
            key = self._mesh_key(obj)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(obj)

        policy = str(getattr(settings, "linked_td_policy", "FIRST_INSTANCE") or "FIRST_INSTANCE").upper()
        active_obj = None
        try:
            active_obj = context.view_layer.objects.active
        except Exception:
            active_obj = None

        for key in order:
            group = groups[key]
            chosen = group[0]
            if len(group) > 1:
                if policy == 'MAX_SCALE_INSTANCE':
                    chosen = max(group, key=texel_density.world_area)
                elif policy == 'ACTIVE_INSTANCE':
                    chosen = next((o for o in group if o is active_obj), group[0])
            unique.append(chosen)

        self._object_total = len(queue)
        self._mesh_total = len(unique)
        self._linked_groups = groups
        return unique

    def _init_batch(self, queue, context=None):
        self._queue = queue
        self._queue_index = 0
        self._queue_total = len(queue)
        if not getattr(self, "_object_total", 0):
            self._object_total = self._queue_total
        if not getattr(self, "_mesh_total", 0):
            self._mesh_total = self._queue_total
        self._ok_names = []
        self._failed_names = []
        self._failed_reasons = []
        self._global_density = None
        self._prev_active_object = None
        if context is not None:
            try:
                self._prev_active_object = context.view_layer.objects.active
            except Exception:
                self._prev_active_object = None

        type(self)._busy = True

        settings = None
        if context is not None:
            settings = getattr(
                getattr(context, "scene", None), "intelligent_uv_settings", None
            )
        policy = str(
            getattr(settings, "linked_td_policy", "FIRST_INSTANCE") if settings is not None else "FIRST_INSTANCE"
        ).upper()

        if self._object_total > 1:
            names = ", ".join(o.name for o in queue[:8])
            more = "" if len(queue) <= 8 else f", +{len(queue) - 8} more"
            self._report(
                "INFO",
                f"Batch started for {self._object_total} objects "
                f"({self._mesh_total} unique meshes): {names}{more}."
            )

            for group in (getattr(self, "_linked_groups", None) or {}).values():
                if len(group) < 2:
                    continue
                scales = []
                areas = []
                for item in group:
                    try:
                        scales.append(tuple(abs(float(v)) for v in item.scale))
                    except Exception:
                        scales.append((1.0, 1.0, 1.0))
                    areas.append(texel_density.world_area(item))
                ref = scales[0]
                differ = any(
                    any(abs(a - b) > 1e-4 for a, b in zip(ref, sc))
                    for sc in scales[1:]
                )
                has_non_uniform = any(
                    (max(sc) - min(sc)) > 1e-4 for sc in scales
                )
                mesh_name = getattr(getattr(group[0], "data", None), "name", group[0].name)
                if differ and has_non_uniform:
                    self._report(
                        "WARNING",
                        f"Linked duplicates sharing mesh '{mesh_name}' have differing "
                        "non-uniform object scales; UVs live on the shared mesh datablock "
                        f"and were unwrapped once using '{group[0].name}' (policy: {policy})."
                    )
                elif differ:
                    pos_areas = [a for a in areas if a > 1e-12]
                    drift_ratio = (
                        (max(pos_areas) / min(pos_areas)) ** 0.5
                        if len(pos_areas) >= 2 else 1.0
                    )
                    self._report(
                        "WARNING",
                        f"Linked duplicates sharing mesh '{mesh_name}' have differing "
                        f"scales (up to {drift_ratio:.2f}x residual TD drift across instances); "
                        f"UVs live on the shared mesh datablock (policy: {policy})."
                    )

        # One density for the whole batch: without it every object is
        # normalized against its own area and the batch comes out uneven.
        if context is not None and self._queue_total > 1:
            td_mode = str(
                getattr(settings, "td_mode", "RELATIVE") if settings is not None else "RELATIVE"
            ).upper()
            if (
                settings is not None
                and td_mode != 'TARGET_PX_M'
                and bool(getattr(settings, "normalize_texel_density", True))
            ):
                all_objs = [
                    o
                    for grp in (getattr(self, "_linked_groups", None) or {}).values()
                    for o in grp
                ] or list(queue)
                for obj in all_objs:
                    if getattr(obj, "mode", 'OBJECT') == 'EDIT' and hasattr(obj, "update_from_editmode"):
                        try:
                            obj.update_from_editmode()
                        except Exception:
                            pass
                result = texel_density.global_target_density(
                    all_objs,
                    policy=policy,
                    active_object=self._prev_active_object,
                )
                if result.get("ok"):
                    self._global_density = result["target_density"]
                    self._report(
                        "INFO",
                        "Global texel density target: "
                        f"{self._global_density:.4f} UV units^2 per world unit^2 "
                        f"across {result.get('meshes', result.get('objects', 0))} unique meshes "
                        f"(policy: {policy})."
                    )

    def _queue_is_finished(self):
        return self._queue_index >= self._queue_total

    def _current_object(self):
        if self._queue_is_finished() or not self._queue:
            return None
        return self._queue[self._queue_index]

    def _mark_ok(self, name):
        if name and name not in self._ok_names and name not in self._failed_names:
            self._ok_names.append(name)

    def _mark_failed(self, name, reason):
        # Remove from the success list: an object counted twice makes the final
        # summary lie about how many actually completed.
        if name in self._ok_names:
            self._ok_names.remove(name)
        if name not in self._failed_names:
            self._failed_names.append(name)
        self._failed_reasons.append(f"{name}: {reason}")

    def _advance_queue(self):
        self._queue_index += 1
        self._update_progress(0 if not self._queue_is_finished() else 100)

    def _update_progress(self, percent):
        """Maps per-object progress onto the whole batch."""
        if self._queue_total <= 0:
            return

        base = 100.0 * self._queue_index / self._queue_total
        span = 100.0 / self._queue_total
        overall = base + span * (max(0.0, min(100.0, float(percent))) / 100.0)

        try:
            bpy.context.window_manager.progress_update(
                int(round(max(0.0, min(100.0, overall))))
            )
        except Exception:
            # A: the progress bar is decoration. Blender has no progress
            # context in every situation the operator can run from, and a
            # missing one must never stop the work.
            pass

    def _batch_summary(self, aborted):
        ok = len(self._ok_names or [])
        failed = len(self._failed_names or [])
        remaining = max(0, self._queue_total - self._queue_index)
        obj_total = getattr(self, "_object_total", 0) or self._queue_total
        mesh_total = getattr(self, "_mesh_total", 0) or self._queue_total

        if aborted:
            text = (
                f"Batch aborted ({obj_total} objects, {mesh_total} meshes) — "
                f"{ok} completed, {failed} failed, {remaining} not started."
            )
        else:
            text = (
                f"Batch finished ({obj_total} objects, {mesh_total} meshes) — "
                f"{ok} completed, {failed} failed."
            )

        if failed:
            names = ", ".join(self._failed_names[:10])
            more = "" if failed <= 10 else f", +{failed - 10} more"
            text += f" Failed: {names}{more}."

        return text

    def _finish_batch(self, context, aborted=False):
        """Releases all batch state and reports the summary."""
        type(self)._busy = False
        self._release_timer(context)

        self._cleanup_bridge(failed=True)

        self._state = None
        self._end_progress(context)

        prev_active = getattr(self, "_prev_active_object", None)
        if prev_active is not None and context is not None:
            try:
                if prev_active.name in context.view_layer.objects:
                    context.view_layer.objects.active = prev_active
            except Exception:
                pass
        self._prev_active_object = None

        summary = self._batch_summary(aborted)
        self._report(
            "WARNING" if (aborted or self._failed_names) else "INFO", summary
        )

        # FINISHED even on abort: CANCELLED would make Blender discard the UVs
        # and seams already written to the objects that did complete.
        return {'FINISHED'}

    def _abort_batch(self, context, reason):
        self._report("WARNING", reason)
        return self._finish_batch(context, aborted=True)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _end_progress(self, context=None):
        try:
            wm = getattr(context, "window_manager", None) if context else None
            if wm is None:
                wm = bpy.context.window_manager
            wm.progress_end()
        except Exception:
            # A: the progress bar is decoration. Blender has no progress
            # context in every situation the operator can run from, and a
            # missing one must never stop the work.
            pass

    def _release_timer(self, context):
        if self._timer is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                # A: the timer may already be gone, which is the normal case when
                # the operator is torn down twice. Removing it again is harmless.
                pass
            self._timer = None

    def _release_busy(self, context):
        """Unlocks the operator and tears down any modal state."""
        type(self)._busy = False
        try:
            self._release_timer(context)
        except Exception:
            # Runs while tearing down after a failure. Anything raised here
            # would replace the error being reported with a less useful one.
            pass
        try:
            self._cleanup_bridge(failed=True)
        except Exception:
            # Runs while tearing down after a failure. Anything raised here
            # would replace the error being reported with a less useful one.
            pass
        self._state = None
        self._end_progress(context)

        prev_active = getattr(self, "_prev_active_object", None)
        if prev_active is not None and context is not None:
            try:
                if prev_active.name in context.view_layer.objects:
                    context.view_layer.objects.active = prev_active
            except Exception:
                pass
        self._prev_active_object = None

    # ------------------------------------------------------------------
    # Single object
    # ------------------------------------------------------------------

    def _process_current(self, context, already_modal=False):
        """
        Handles one queue item.

        Returns a modal status when an external process was started, or None
        when the object finished synchronously and the queue can advance.
        """
        obj = self._current_object()

        # obj.name raises ReferenceError when the object was deleted after the
        # queue was built (e.g. while a previous object was being processed).
        try:
            name = obj.name if obj is not None else "unknown"
            exists = obj is not None and name in bpy.data.objects
        except ReferenceError:
            name, exists = "deleted", False

        self._update_progress(0)

        if not exists:
            self._mark_failed(name, "object no longer exists")
            self._advance_queue()
            return None

        if obj.type != 'MESH':
            self._mark_failed(name, "not a mesh object")
            self._advance_queue()
            return None

        # The shared pipeline in base.py resolves the object through
        # ContextGuard, which reads the active object, so the queued object has
        # to become active first.
        try:
            context.view_layer.objects.active = obj
        except Exception as exc:
            self._mark_failed(name, f"could not be made active: {exc}")
            self._advance_queue()
            return None

        state = self._run_analysis(context)
        if state is None:
            self._mark_failed(name, "analysis failed")
            self._advance_queue()
            return None

        self._update_progress(40)

        if not self._prepare_write(context, state):
            if state.get("write_aborted"):
                self._mark_failed(
                    name, state.get("write_abort_reason") or "write aborted"
                )
            else:
                # Dry run: nothing was written, and nothing should be.
                self._mark_ok(name)
            self._advance_queue()
            return None

        status = self._start_external(context, state, already_modal=already_modal)
        if status is not None:
            return status

        if self._run_native(context, state):
            self._mark_ok(name)
        self._advance_queue()
        return None

    # ------------------------------------------------------------------
    # Write preparation
    # ------------------------------------------------------------------
