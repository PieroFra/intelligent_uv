# pylint: disable=invalid-name
"""
Intelligent UV Mapping — Blender add-on

Automated UV unwrapping with curvature-driven seam planning, island merging,
texel density normalization and an optional RizomUV bridge.

Install:
1. Zip the `intelligent_uv` folder.
2. Blender > Edit > Preferences > Add-ons > Install from Disk.
3. Enable "Intelligent UV Mapping".

Or, for development, drop the folder into your scripts/addons directory.

Module map
----------
utils.py              version-tolerant mesh API helpers, shared geometry maths
properties.py         the PropertyGroup holding every user setting
validation.py         context validation before any heavy operation
mesh_analysis.py      topology and geometry (bmesh first, fallbacks after)
material_analysis.py  material groups and material-boundary edges
margins.py            texture resolution -> pixel margin -> UV margin
curvature.py          automatic curvature threshold (Otsu)
seam_planning.py      seam candidates from curvature + material boundaries
region_merge.py       island merging via the normal-cone flatness test
distortion.py         texel density spread, angular error, overlap checks
seam_marking.py       writes edge.use_seam (and optional bevel weights)
uv_executor.py        native unwrap, packing, coverage, UV layer backup
island_extraction.py  final UV islands with area/centroid/bbox stats
texel_density.py      per-island scaling to a uniform density
rizomuv_bridge.py     phased, non-blocking external engine bridge
operators.py          the modal Run operator, seam marking, diagnostics
ui.py                 sidebar panel
"""

import os
import sys

import bpy

from .operators import (
    PREVIEW_CLASSES,
    TEXEL_CLASSES,
    TRIM_CLASSES,
    IntelligentUV_OT_Check,
    IntelligentUV_OT_Diagnose,
    IntelligentUV_OT_MarkSeams,
    IntelligentUV_OT_ResetState,
    IntelligentUV_OT_Run,
    IntelligentUV_OT_ToggleChecker,
    IntelligentUV_OT_ToggleStretchMap,
)
from .manual_io import MANUAL_IO_CLASSES
from .presets import PRESET_CLASSES
from .properties import IntelligentUVProperties
from .trimsheet import IntelligentUV_TrimBandItem
from .ui import IntelligentUV_OT_ShowInfo, VIEW3D_PT_IntelligentUV

bl_info = {
    "name": "Intelligent UV Mapping",
    "author": "Pierfrancesco Diodato",
    "version": (1, 3, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > Intelligent UV",
    "description": "Automatic workflow for intelligent UV mapping.",
    "category": "UV",
}

# PropertyGroup first: the Scene pointer depends on it being registered.
CLASSES = (
    IntelligentUV_TrimBandItem,
    IntelligentUVProperties,
) + PRESET_CLASSES + MANUAL_IO_CLASSES + PREVIEW_CLASSES + TEXEL_CLASSES + TRIM_CLASSES + (
    IntelligentUV_OT_Run,
    IntelligentUV_OT_ResetState,
    IntelligentUV_OT_MarkSeams,
    IntelligentUV_OT_Check,
    IntelligentUV_OT_ToggleChecker,
    IntelligentUV_OT_ToggleStretchMap,
    IntelligentUV_OT_Diagnose,
    IntelligentUV_OT_ShowInfo,
    VIEW3D_PT_IntelligentUV,
)


_ADDON_NAME = "Intelligent UV Mapping"


def _addon_display_name():
    info = globals().get("bl_info")
    if isinstance(info, dict) and info.get("name"):
        return str(info["name"])
    return _ADDON_NAME


def _find_other_loaded_copy():
    """Returns directory of another loaded copy of this add-on, or None."""
    here_file = os.path.realpath(__file__)
    here_dir = os.path.dirname(here_file)
    here_pkg = os.path.basename(here_dir)
    current_mod = sys.modules.get(__name__)
    addon_name = _addon_display_name()

    for _mod_name, mod in list(sys.modules.items()):
        if mod is None or mod is current_mod:
            continue
        mod_file = getattr(mod, "__file__", None)
        if not mod_file:
            continue
        other_file = os.path.realpath(mod_file)
        if other_file == here_file or os.path.basename(other_file) != "__init__.py":
            continue
        other_dir = os.path.dirname(other_file)
        other_bl = getattr(mod, "bl_info", None)
        same_pkg = os.path.basename(other_dir) == here_pkg
        same_addon = isinstance(other_bl, dict) and other_bl.get("name") == addon_name
        if same_pkg or same_addon:
            return other_dir
    return None


def register():
    """Registers all classes and attaches settings to the Scene."""
    other_dir = _find_other_loaded_copy()
    if other_dir:
        print(
            f"[intelligent_uv] WARNING: Another copy of {_addon_display_name()} is "
            f"already loaded from '{other_dir}'. Restart Blender after reinstalling "
            "to avoid mixed versions."
        )
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.intelligent_uv_settings = bpy.props.PointerProperty(
        type=IntelligentUVProperties
    )


def unregister():
    """Removes the Scene pointer and unregisters all classes."""
    if hasattr(bpy.types.Scene, "intelligent_uv_settings"):
        del bpy.types.Scene.intelligent_uv_settings
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
