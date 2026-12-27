# pylint: disable=invalid-name
"""
Intelligent UV Mapping — PRESET SYSTEM

Named setting bundles, stored as JSON in:
    bpy.utils.user_resource('SCRIPTS', path="presets/intelligent_uv")

Why JSON and not Blender's AddPresetBase:
AddPresetBase writes presets as executable Python and is designed to be mixed
into an Operator, not a Menu. Reading a preset then means running arbitrary
code from disk. JSON keeps the same user-visible behaviour (named presets in a
menu, saved to the user scripts folder) while staying inert data that can be
validated before it touches the settings.

Unknown keys and out-of-range values in a preset file are skipped with a
warning rather than raising, so a preset written by an older version of the
add-on still applies as far as it can. A preset is a complete state: the keys
of PRESET_KEYS it does not carry are reset to their RNA default, so applying
one preset never inherits a setting from the preset used before it.
"""

import json
import os

import bpy

PRESET_SUBDIR = os.path.join("presets", "intelligent_uv")

# Every setting a preset is allowed to carry. Anything outside this list is
# ignored on load: presets should not be able to set the RizomUV executable
# path or the temp-file debug flags.
#
# The list is also the definition of "complete state": apply_values() puts back
# the RNA default of every key here that the preset does not carry, so a preset
# cannot inherit a leftover from the one applied before it. A key that changes
# the result but is missing from this list is therefore both silently dropped on
# save and never reset on load, which is why the list covers every setting the
# unwrap reads (texture_sets, use_udim, orient_islands, symmetrize_seams,
# distortion_relief_cuts, ...) and not just the seam planner's own knobs.
PRESET_KEYS = (
    # Method and clustering
    "seam_method",
    # Unwrap solver (module 1 v1.2.0): the executor resolves 'AUTO' from the
    # mesh shading, and MINIMUM_STRETCH falls back to ANGLE_BASED on Blender
    # 4.2, so every preset stays loadable on any supported version.
    "unwrap_method",
    "unwrap_no_flip",
    "slim_iterations",
    "use_subsurf_data",
    # Off by default in the presets: auto_parameters re-derives the clustering
    # numbers from the mesh at run time (operators/base.py), which would
    # overwrite the values the preset just set.
    "auto_parameters",
    "vsa_max_angle_deviation",
    "vsa_target_clusters",
    "vsa_iterations",
    "vsa_smooth_passes",
    "vsa_crease_weight",
    "vsa_min_cluster_faces",
    "vsa_area_weighted",
    "vsa_resolve_topology",
    "vsa_merge_clusters",
    # Shared seam behaviour
    "separate_by_material",
    "preserve_existing_seams",
    "prune_dangling_seams",
    "symmetrize_seams",
    "symmetry_min_coverage",
    # Threshold engine, kept so a preset can still drive it
    "auto_curvature_threshold",
    "curvature_threshold",
    "concave_seam_bias",
    "split_non_developable",
    "split_max_cone_angle",
    "merge_islands",
    "merge_max_cone_angle",
    "absorb_micro_islands",
    "minimum_island_face_count",
    "auto_seam_margin",
    "min_seam_edge_length",
    # Result handling
    "recover_failed_islands",
    "recovery_rounds",
    "recovery_tolerance",
    "minimize_stretch",
    "minimize_stretch_iterations",
    # The two post-passes that rewrite the UVs after unwrapping
    # (operators/native.py): a preset that leaves them out cannot switch them
    # off, and they are not free to run.
    "distortion_relief_cuts",
    "straighten_quad_strips",
    "run_preflight",
    "stop_on_blockers",
    # Texture and layout
    "texture_sets",
    "use_udim",
    "udim_max_tiles",
    "orient_islands",
    # Module 4 v1.2.0: orientation mode and packing rotation discipline.
    # Defaults keep the v1.1 behaviour (min-area orient, free pack rotation).
    "orient_mode",
    "pack_rotation_mode",
    "respect_pinned_uvs",
    "stack_duplicates",
    "texture_resolution_mode",
    "custom_texture_resolution",
    "auto_island_margin",
    "island_margin",
    "target_coverage",
    "normalize_texel_density",
    # UV layer ownership
    "uv_layer_name",
    "uv_layer_mode",
    "backup_uv_layer",
    # v1.3.0 Hard-Surface, Physical TD, Bitmask Pack, Strip & UDIM rules
    "hard_surface_tubular",
    "respect_sharp_edges",
    "td_mode",
    "td_unit",
    "td_target_px_m",
    "linked_td_policy",
    "allow_udim_overflow",
    "pack_engine",
    "pack_grid_size",
    "straighten_mode",
    "udim_auto_spill",
    "udim_material_rules",
)

# ---------------------------------------------------------------------------
# Built-in presets
#
# minimum_island_face_count is the value to be careful with: with
# absorb_micro_islands enabled it is the size below which an island is folded
# into a neighbour. Measured on a 384-face sphere, raising it past ~5 starts
# absorbing islands that were not fragments, so none of the presets goes above
# that.
# ---------------------------------------------------------------------------

BUILTIN_PRESETS = {
    "Hard Surface": {
        # Panels meeting at crisp edges. A tight tolerance keeps each panel its
        # own cluster, and a strong crease pull is worth it here because hard
        # surface models have real folds for a seam to disappear into.
        "seam_method": 'VSA',
        # Panels are hard surface: the classic angle-based solver matches the
        # flat, crease-cut islands the clustering produces.
        "unwrap_method": 'ANGLE_BASED',
        # The numbers below are the tuning: deriving them again from the mesh
        # on the first run would replace them (20.0/1.5/4/6/4 became
        # 23.031/2.0/2/10/5 before this key was in the preset).
        "auto_parameters": False,
        "vsa_max_angle_deviation": 20.0,
        "vsa_iterations": 6,
        "vsa_smooth_passes": 4,
        "vsa_crease_weight": 1.5,
        "vsa_min_cluster_faces": 4,
        "vsa_area_weighted": True,
        "vsa_resolve_topology": True,
        "separate_by_material": True,
        "preserve_existing_seams": True,
        "prune_dangling_seams": True,
        "recover_failed_islands": True,
        "recovery_rounds": 2,
        "recovery_tolerance": 12.0,
        "minimize_stretch": True,
        "minimize_stretch_iterations": 32,
        "run_preflight": True,
        "texture_resolution_mode": '2K',
        "auto_island_margin": True,
        "target_coverage": 0.95,
        "normalize_texel_density": True,
    },
    "Organic": {
        # Nothing on a character is flat, so a tight tolerance would shatter it.
        # A looser cluster with more refinement passes finds the broad regions,
        # and the crease pull is lowered because there are few folds to hide in.
        "seam_method": 'VSA',
        # Organic shells benefit from the iterative SLIM solver: it evens out
        # stretch inside the islands instead of stopping at a conformal
        # solution. On Blender 4.2 the executor falls back to Angle Based.
        "unwrap_method": 'MINIMUM_STRETCH',
        "unwrap_no_flip": True,
        "slim_iterations": 15,
        "auto_parameters": False,
        "vsa_max_angle_deviation": 38.0,
        "vsa_iterations": 10,
        "vsa_smooth_passes": 5,
        "vsa_crease_weight": 0.5,
        "vsa_min_cluster_faces": 3,
        "vsa_area_weighted": True,
        "vsa_resolve_topology": True,
        "separate_by_material": True,
        "preserve_existing_seams": True,
        "prune_dangling_seams": True,
        "recover_failed_islands": True,
        "recovery_rounds": 3,
        "recovery_tolerance": 18.0,
        "minimize_stretch": True,
        "minimize_stretch_iterations": 64,
        "run_preflight": True,
        "texture_resolution_mode": '2K',
        "auto_island_margin": True,
        "target_coverage": 0.90,
        "normalize_texel_density": True,
    },
    "Game Asset 1K": {
        # At 1K the island count matters more than perfect flatness: every
        # island border costs padding, and padding is most of the texture at
        # this size. The target drives the count directly.
        "seam_method": 'VSA',
        # Same reasoning as Hard Surface: quick conformal-ish solve, the SLIM
        # iterations buy nothing on crease-cut panels.
        "unwrap_method": 'ANGLE_BASED',
        "auto_parameters": False,
        "vsa_target_clusters": 40,
        "vsa_max_angle_deviation": 32.0,
        "vsa_iterations": 8,
        "vsa_smooth_passes": 4,
        "vsa_crease_weight": 1.0,
        "vsa_min_cluster_faces": 6,
        "vsa_area_weighted": True,
        "vsa_resolve_topology": True,
        "separate_by_material": True,
        "preserve_existing_seams": True,
        "prune_dangling_seams": True,
        "recover_failed_islands": True,
        "recovery_rounds": 2,
        "recovery_tolerance": 15.0,
        "minimize_stretch": True,
        "minimize_stretch_iterations": 32,
        "run_preflight": True,
        "texture_resolution_mode": '1K',
        "auto_island_margin": False,
        "island_margin": 0.008,
        "target_coverage": 0.97,
        "normalize_texel_density": True,
    },
}



# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def get_preset_dir(create=True):
    """Absolute path of the preset folder, or None when unavailable."""
    try:
        base = bpy.utils.user_resource('SCRIPTS', path=PRESET_SUBDIR, create=create)
    except (AttributeError, TypeError):
        # A: user_resource signature differs between Blender versions.
        try:
            base = os.path.join(
                bpy.utils.user_resource('SCRIPTS'), PRESET_SUBDIR
            )
            if create:
                os.makedirs(base, exist_ok=True)
        except Exception as exc:
            print(f"[IUV_PRESET] Unable to resolve the preset folder: {exc}")
            return None

    return base or None


def sanitize_name(name):
    """Filesystem-safe preset name."""
    cleaned = "".join(
        c if (c.isalnum() or c in (" ", "-", "_")) else "_"
        for c in str(name)
    ).strip()

    return cleaned or "Preset"


def list_presets():
    """Names of every preset on disk, built-ins included, sorted."""
    names = set(BUILTIN_PRESETS)

    preset_dir = get_preset_dir(create=False)
    if preset_dir and os.path.isdir(preset_dir):
        try:
            for filename in os.listdir(preset_dir):
                if filename.endswith(".json"):
                    names.add(filename[:-5])
        except OSError as exc:
            print(f"[IUV_PRESET] Unable to list presets: {exc}")

    return sorted(names)


def load_preset_values(name):
    """
    Values for a preset. A user file overrides a built-in of the same name.

    Returns a dict, or None when the preset cannot be found or parsed.
    """
    preset_dir = get_preset_dir(create=False)

    if preset_dir:
        path = os.path.join(preset_dir, f"{sanitize_name(name)}.json")
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    return data
                print(f"[IUV_PRESET] '{name}' is not a JSON object; ignoring it.")
            except (OSError, ValueError) as exc:
                # B: a corrupt user preset must not be silently swallowed.
                print(f"[IUV_PRESET] Unable to read preset '{name}': {exc}")

    return dict(BUILTIN_PRESETS[name]) if name in BUILTIN_PRESETS else None


def save_preset_values(name, values):
    """Writes a preset to disk. Returns (ok: bool, message: str)."""
    preset_dir = get_preset_dir(create=True)
    if not preset_dir:
        return False, "Preset folder unavailable."

    safe = sanitize_name(name)
    path = os.path.join(preset_dir, f"{safe}.json")

    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(values, handle, indent=2, sort_keys=True)
    except OSError as exc:
        return False, f"Unable to write preset '{safe}': {exc}"

    return True, f"Preset '{safe}' saved."


def collect_current_values(settings):
    """Reads the preset-relevant settings into a plain dict."""
    values = {}

    for key in PRESET_KEYS:
        if not hasattr(settings, key):
            continue
        try:
            values[key] = getattr(settings, key)
        except (AttributeError, TypeError) as exc:
            # A: a property may not exist on an older settings version.
            print(f"[IUV_PRESET] Unable to read '{key}': {exc}")

    return values


def reset_absent_keys(settings, values):
    """
    Puts the keys of PRESET_KEYS that `values` does not carry back to default.

    A preset is a complete state, not a patch on top of the previous one: with
    'Game Asset 1K' applied first, its vsa_target_clusters of 40 survived into
    'Hard Surface', and with target > 0 vsa.plan_seams then ignored the
    tolerance the preset had just set (220 clusters / 1483 seam edges on clean
    settings against 40 / 632). The default comes from the RNA declaration, so
    properties.py stays the single source of truth for it.

    Returns the list of keys actually reset.
    """
    reset = []

    for key in PRESET_KEYS:
        if key in values:
            continue

        if not hasattr(settings, key):
            continue

        try:
            rna_property = settings.bl_rna.properties.get(key)
            default = getattr(rna_property, 'default', None)
            if rna_property is None or default is None:
                continue
            setattr(settings, key, default)
            reset.append(key)
        except (AttributeError, TypeError, ValueError) as exc:
            # Same rule as below: one unreadable key must not stop the rest.
            print(f"[IUV_PRESET] Unable to reset '{key}': {exc}")

    return reset


def apply_values(settings, values):
    """
    Writes preset values onto the settings.

    Returns (applied_count, skipped_keys). Unknown or invalid keys are skipped
    rather than aborting, so a preset from another version still applies.

    Keys of PRESET_KEYS that the preset does not carry are reset to their RNA
    default, so nothing leaks from the preset applied before. The reset only
    happens when the dict carries at least one preset key: a dict of unknown
    keys is not a preset and must leave the settings untouched. The reset keys
    are not counted in `applied`, which keeps reporting what the preset itself
    said.
    """
    applied = 0
    skipped = []

    known = [key for key in values
             if key in PRESET_KEYS and hasattr(settings, key)]
    if known:
        reset_absent_keys(settings, values)

    for key, value in values.items():
        if key not in PRESET_KEYS:
            skipped.append(key)
            continue

        if not hasattr(settings, key):
            skipped.append(key)
            continue

        try:
            setattr(settings, key, value)
            applied += 1
        except (AttributeError, TypeError, ValueError) as exc:
            # B: an out-of-range or wrongly typed value should not stop the
            # rest of the preset from applying, but must be traceable.
            print(f"[IUV_PRESET] Skipped '{key}' = {value!r}: {exc}")
            skipped.append(key)

    return applied, skipped


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class IntelligentUV_OT_ApplyPreset(bpy.types.Operator):
    """Applies a named preset to the current settings."""

    bl_idname = "intelligent_uv.apply_preset"
    bl_label = "Apply Preset"
    bl_description = "Apply the saved settings of this preset"
    bl_options = {'REGISTER', 'UNDO'}

    preset_name: bpy.props.StringProperty(
        name="Preset Name",
        description="Preset to apply",
        default="",
    )

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        return bool(scene) and hasattr(scene, "intelligent_uv_settings")

    def execute(self, context):
        values = load_preset_values(self.preset_name)

        if values is None:
            self.report({'ERROR'}, f"Preset '{self.preset_name}' not found.")
            return {'CANCELLED'}

        settings = context.scene.intelligent_uv_settings
        applied, skipped = apply_values(settings, values)

        try:
            settings.active_preset_name = self.preset_name
        except (AttributeError, TypeError):
            # A: the display-only property may be absent on an older build.
            pass

        if skipped:
            self.report(
                {'WARNING'},
                f"Preset '{self.preset_name}': {applied} settings applied, "
                f"{len(skipped)} skipped ({', '.join(skipped[:4])})."
            )
        else:
            self.report(
                {'INFO'},
                f"Preset '{self.preset_name}' applied ({applied} settings)."
            )

        return {'FINISHED'}


class IntelligentUV_OT_SavePreset(bpy.types.Operator):
    """Saves the current settings as a named preset."""

    bl_idname = "intelligent_uv.save_preset"
    bl_label = "Save Preset"
    bl_description = "Save the current settings as a reusable preset"
    bl_options = {'REGISTER'}

    preset_name: bpy.props.StringProperty(
        name="Name",
        description="Name for the preset",
        default="My Preset",
    )

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        return bool(scene) and hasattr(scene, "intelligent_uv_settings")

    def invoke(self, context, event):
        settings = context.scene.intelligent_uv_settings
        self.preset_name = getattr(settings, "active_preset_name", "") or "My Preset"
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        self.layout.prop(self, "preset_name")

    def execute(self, context):
        settings = context.scene.intelligent_uv_settings
        values = collect_current_values(settings)

        ok, message = save_preset_values(self.preset_name, values)
        self.report({'INFO'} if ok else {'ERROR'}, message)

        if not ok:
            return {'CANCELLED'}

        try:
            settings.active_preset_name = sanitize_name(self.preset_name)
        except (AttributeError, TypeError):
            # A: the display-only property may be absent on an older build.
            pass

        return {'FINISHED'}


class IntelligentUV_OT_DeletePreset(bpy.types.Operator):
    """Deletes a user preset. Built-in presets cannot be removed."""

    bl_idname = "intelligent_uv.delete_preset"
    bl_label = "Delete Preset"
    bl_description = "Delete this user preset from disk"
    bl_options = {'REGISTER'}

    preset_name: bpy.props.StringProperty(name="Preset Name", default="")

    def execute(self, context):
        name = sanitize_name(self.preset_name)

        preset_dir = get_preset_dir(create=False)
        path = os.path.join(preset_dir, f"{name}.json") if preset_dir else None

        if not path or not os.path.isfile(path):
            if self.preset_name in BUILTIN_PRESETS:
                self.report({'WARNING'}, "Built-in presets cannot be deleted.")
            else:
                self.report({'ERROR'}, f"Preset '{name}' not found.")
            return {'CANCELLED'}

        try:
            os.remove(path)
        except OSError as exc:
            self.report({'ERROR'}, f"Unable to delete '{name}': {exc}")
            return {'CANCELLED'}

        self.report({'INFO'}, f"Preset '{name}' deleted.")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

class IntelligentUV_MT_Presets(bpy.types.Menu):
    """Lists the available presets."""

    bl_idname = "INTELLIGENTUV_MT_presets"
    bl_label = "Presets"

    def draw(self, context):
        layout = self.layout
        names = list_presets()

        if not names:
            layout.label(text="No presets available")
            return

        for name in names:
            icon = 'PRESET' if name in BUILTIN_PRESETS else 'FILE'
            layout.operator(
                IntelligentUV_OT_ApplyPreset.bl_idname,
                text=name,
                icon=icon,
            ).preset_name = name


PRESET_CLASSES = (
    IntelligentUV_OT_ApplyPreset,
    IntelligentUV_OT_SavePreset,
    IntelligentUV_OT_DeletePreset,
    IntelligentUV_MT_Presets,
)
