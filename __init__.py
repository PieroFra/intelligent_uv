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

import bpy

from .operators import (
    PREVIEW_CLASSES,
    IntelligentUV_OT_Check,
    IntelligentUV_OT_Diagnose,
    IntelligentUV_OT_MarkSeams,
    IntelligentUV_OT_ResetState,
    IntelligentUV_OT_Run,
)
from .manual_io import MANUAL_IO_CLASSES
from .presets import PRESET_CLASSES
from .properties import IntelligentUVProperties
from .ui import IntelligentUV_OT_ShowInfo, VIEW3D_PT_IntelligentUV

bl_info = {
    "name": "Intelligent UV Mapping",
    "author": "Pierfrancesco Diodato",
    "version": (0, 40, 1),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > Intelligent UV",
    "description": "Automatic workflow for intelligent UV mapping.",
    "category": "UV",
}

# PropertyGroup first: the Scene pointer depends on it being registered.
CLASSES = (
    IntelligentUVProperties,
) + PRESET_CLASSES + MANUAL_IO_CLASSES + PREVIEW_CLASSES + (
    IntelligentUV_OT_Run,
    IntelligentUV_OT_ResetState,
    IntelligentUV_OT_MarkSeams,
    IntelligentUV_OT_Check,
    IntelligentUV_OT_Diagnose,
    IntelligentUV_OT_ShowInfo,
    VIEW3D_PT_IntelligentUV,
)


def register():
    """Registers all classes and attaches settings to the Scene."""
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
