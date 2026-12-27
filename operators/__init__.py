# pylint: disable=invalid-name
"""
Intelligent UV Mapping — operators package.
"""

from .base import IntelligentUVBaseOperator
from .check import (
    IntelligentUV_OT_Check,
    IntelligentUV_OT_ToggleChecker,
    IntelligentUV_OT_ToggleStretchMap,
)
from .preview_ops import (
    PREVIEW_CLASSES,
    IntelligentUV_OT_ApplyPreview,
    IntelligentUV_OT_DiscardPreview,
    IntelligentUV_OT_Preview,
)
from .diagnose import IntelligentUV_OT_Diagnose
from .run import IntelligentUV_OT_ResetState, IntelligentUV_OT_Run
from .seams import IntelligentUV_OT_MarkSeams
from .texel import (
    TEXEL_CLASSES,
    IntelligentUV_OT_GetTexelDensity,
    IntelligentUV_OT_SetTexelDensity,
)
from .trim import (
    INTELLIGENT_UV_UL_trim_bands,
    TRIM_CLASSES,
    IntelligentUV_OT_AddTrimBand,
    IntelligentUV_OT_FitToTrimsheet,
    IntelligentUV_OT_LoadTrimsheetSVG,
    IntelligentUV_OT_RemoveTrimBand,
    draw_active_trim_band,
)

# IntelligentUVBaseOperator is abstract: it has no bl_idname and must never be
# passed to bpy.utils.register_class. It is exported for typing/subclassing only.
__all__ = [
    "IntelligentUVBaseOperator",
    "IntelligentUV_OT_Run",
    "IntelligentUV_OT_ResetState",
    "IntelligentUV_OT_MarkSeams",
    "IntelligentUV_OT_Check",
    "IntelligentUV_OT_ToggleChecker",
    "IntelligentUV_OT_ToggleStretchMap",
    "PREVIEW_CLASSES",
    "IntelligentUV_OT_Preview",
    "IntelligentUV_OT_ApplyPreview",
    "IntelligentUV_OT_DiscardPreview",
    "IntelligentUV_OT_Diagnose",
    "TEXEL_CLASSES",
    "IntelligentUV_OT_GetTexelDensity",
    "IntelligentUV_OT_SetTexelDensity",
    "TRIM_CLASSES",
    "INTELLIGENT_UV_UL_trim_bands",
    "IntelligentUV_OT_AddTrimBand",
    "IntelligentUV_OT_RemoveTrimBand",
    "IntelligentUV_OT_LoadTrimsheetSVG",
    "IntelligentUV_OT_FitToTrimsheet",
    "draw_active_trim_band",
]
