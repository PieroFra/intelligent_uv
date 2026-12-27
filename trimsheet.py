# pylint: disable=invalid-name
"""
Intelligent UV Mapping — TRIMSHEET ENGINE

TrimBand data model, Blender PropertyGroup item, JSON & SVG I/O (stdlib
xml.etree.ElementTree), and TrimMatcher fitting (`FIT`, `TILE_U`, `TILE_V`,
`RADIAL`, `PACK_INSIDE_TRIM` via `packer.bitmask_pack_islands`).
"""

from dataclasses import asdict, dataclass
import json
import math
import re
import xml.etree.ElementTree as ET

try:
    import bpy
except Exception:  # pragma: no cover - bpy ships with Blender
    bpy = None

from .orientation import min_area_angle
from .packer import bitmask_pack_islands
from .utils import (
    bulk_loop_ranges,
    loop_uv,
    polygon_loop_range,
    read_all_uvs,
    set_loop_uv,
    write_all_uvs,
)


_ORIENTATIONS = ("AUTO", "HORIZONTAL", "VERTICAL")
_MODES = ("FIT", "TILE_U", "TILE_V", "RADIAL", "PACK_INSIDE_TRIM")
_TAGS = ("GENERIC", "BEVEL", "PANEL", "BOLT", "PIPE")


if bpy is not None:
    class IntelligentUV_TrimBandItem(bpy.types.PropertyGroup):
        """User-editable trimsheet band item stored on scene settings."""

        name: bpy.props.StringProperty(
            name="Band Name",
            description="Identifier for this trimsheet band",
            default="Band",
        )
        u0: bpy.props.FloatProperty(
            name="U Min",
            description="Left U coordinate of the trim band",
            default=0.0,
            min=0.0,
            max=1.0,
            subtype='FACTOR',
        )
        v0: bpy.props.FloatProperty(
            name="V Min",
            description="Bottom V coordinate of the trim band",
            default=0.0,
            min=0.0,
            max=1.0,
            subtype='FACTOR',
        )
        u1: bpy.props.FloatProperty(
            name="U Max",
            description="Right U coordinate of the trim band",
            default=1.0,
            min=0.0,
            max=1.0,
            subtype='FACTOR',
        )
        v1: bpy.props.FloatProperty(
            name="V Max",
            description="Top V coordinate of the trim band",
            default=0.25,
            min=0.0,
            max=1.0,
            subtype='FACTOR',
        )
        orientation: bpy.props.EnumProperty(
            name="Orientation",
            description="Preferred island alignment inside this band",
            items=[
                ('AUTO', "Auto", "Match island long axis to the band long axis"),
                ('HORIZONTAL', "Horizontal", "Align island long axis horizontally along U"),
                ('VERTICAL', "Vertical", "Align island long axis vertically along V"),
            ],
            default='AUTO',
        )
        mode: bpy.props.EnumProperty(
            name="Fit Mode",
            description="How matched islands are fitted inside this trim band",
            items=[
                ('FIT', "Fit", "Scale uniformly and fit inside the trim band"),
                ('TILE_U', "Tile U", "Fit band height and tile along U beyond [0, 1]"),
                ('TILE_V', "Tile V", "Fit band width and tile along V beyond [0, 1]"),
                ('RADIAL', "Radial", "Center-fit round/radial decals inside the band"),
                ('PACK_INSIDE_TRIM', "Pack Inside", "Pack multiple islands inside the band"),
            ],
            default='FIT',
        )
        padding_px: bpy.props.IntProperty(
            name="Padding (px)",
            description="Inner pixel padding inside the trim band",
            default=4,
            min=0,
            max=128,
        )
        tag: bpy.props.EnumProperty(
            name="Tag",
            description="Semantic tag used for hotspot matching",
            items=[
                ('GENERIC', "Generic", "General trim band"),
                ('BEVEL', "Bevel", "Bevel / chamfer strip"),
                ('PANEL', "Panel", "Flat panel region"),
                ('BOLT', "Bolt", "Decal / fastener"),
                ('PIPE', "Pipe", "Tubular / cable trim"),
            ],
            default='GENERIC',
        )
else:
    class IntelligentUV_TrimBandItem:
        """Fallback stub outside Blender."""


@dataclass
class TrimBand:
    """In-memory representation of a trimsheet rectangle."""

    name: str = "Band"
    u0: float = 0.0
    v0: float = 0.0
    u1: float = 1.0
    v1: float = 0.25
    orientation: str = "AUTO"
    mode: str = "FIT"
    padding_px: int = 4
    tag: str = "GENERIC"

    def __post_init__(self):
        self.name = str(self.name or "Band")
        u0 = max(0.0, min(1.0, float(self.u0)))
        u1 = max(0.0, min(1.0, float(self.u1)))
        v0 = max(0.0, min(1.0, float(self.v0)))
        v1 = max(0.0, min(1.0, float(self.v1)))
        self.u0, self.u1 = (u0, u1) if u0 <= u1 else (u1, u0)
        self.v0, self.v1 = (v0, v1) if v0 <= v1 else (v1, v0)

        orient = str(self.orientation or "AUTO").upper()
        self.orientation = orient if orient in _ORIENTATIONS else "AUTO"

        mode = str(self.mode or "FIT").upper()
        self.mode = mode if mode in _MODES else "FIT"

        self.padding_px = max(0, int(self.padding_px or 0))

        tag = str(self.tag or "GENERIC").upper()
        self.tag = tag if tag in _TAGS else "GENERIC"

    @property
    def width(self):
        return max(0.0, self.u1 - self.u0)

    @property
    def height(self):
        return max(0.0, self.v1 - self.v0)

    def padded_rect(self, resolution_px=2048):
        res = max(64, int(resolution_px or 2048))
        pad = float(self.padding_px) / float(res)
        max_pad_u = 0.45 * self.width
        max_pad_v = 0.45 * self.height
        pu = min(pad, max_pad_u)
        pv = min(pad, max_pad_v)
        return (self.u0 + pu, self.v0 + pv, self.u1 - pu, self.v1 - pv)

    @classmethod
    def from_obj(cls, obj):
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, dict):
            return cls(
                name=obj.get("name", "Band"),
                u0=obj.get("u0", 0.0),
                v0=obj.get("v0", 0.0),
                u1=obj.get("u1", 1.0),
                v1=obj.get("v1", 0.25),
                orientation=obj.get("orientation", "AUTO"),
                mode=obj.get("mode", "FIT"),
                padding_px=obj.get("padding_px", 4),
                tag=obj.get("tag", "GENERIC"),
            )
        return cls(
            name=getattr(obj, "name", "Band"),
            u0=getattr(obj, "u0", 0.0),
            v0=getattr(obj, "v0", 0.0),
            u1=getattr(obj, "u1", 1.0),
            v1=getattr(obj, "v1", 0.25),
            orientation=getattr(obj, "orientation", "AUTO"),
            mode=getattr(obj, "mode", "FIT"),
            padding_px=getattr(obj, "padding_px", 4),
            tag=getattr(obj, "tag", "GENERIC"),
        )


def _parse_svg_number(raw, default=0.0):
    if raw is None:
        return default
    match = re.match(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)", str(raw))
    if not match:
        return default
    try:
        val = float(match.group(1))
        return val if math.isfinite(val) else default
    except ValueError:
        return default


def _parse_svg_abs_length(raw):
    """Parses root SVG width/height, returning None for percentage or invalid lengths."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or "%" in text:
        return None
    match = re.match(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(px|pt|pc|mm|cm|in)?$", text, re.IGNORECASE)
    if not match:
        return None
    try:
        val = float(match.group(1))
    except ValueError:
        return None
    if not math.isfinite(val) or val <= 0.0:
        return None
    unit = (match.group(2) or "").lower()
    scale_map = {
        "": 1.0,
        "px": 1.0,
        "pt": 96.0 / 72.0,
        "pc": 16.0,
        "in": 96.0,
        "cm": 96.0 / 2.54,
        "mm": 96.0 / 25.4,
    }
    return val * scale_map.get(unit, 1.0)


def _mul_svg_mat(m1, m2):
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _parse_svg_transform(transform_str):
    """Parses SVG `transform` attribute into a 6-tuple 2D affine matrix."""
    cur = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not transform_str:
        return cur
    for fn_name, args_str in re.findall(r"([a-zA-Z]+)\s*\(([^)]*)\)", str(transform_str)):
        nums = [
            float(tok) for tok in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", args_str)
        ]
        name = fn_name.lower()
        mat = None
        if name == "translate" and len(nums) >= 1:
            tx = nums[0]
            ty = nums[1] if len(nums) >= 2 else 0.0
            mat = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif name == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            mat = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "matrix" and len(nums) >= 6:
            mat = tuple(nums[:6])
        elif name == "rotate" and len(nums) >= 1:
            rad = math.radians(nums[0])
            c = math.cos(rad)
            s = math.sin(rad)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                mat = _mul_svg_mat(
                    (1.0, 0.0, 0.0, 1.0, cx, cy),
                    _mul_svg_mat((c, s, -s, c, 0.0, 0.0), (1.0, 0.0, 0.0, 1.0, -cx, -cy)),
                )
            else:
                mat = (c, s, -s, c, 0.0, 0.0)
        if mat is not None:
            cur = _mul_svg_mat(cur, mat)
    return cur


def _apply_svg_mat(mat, x, y):
    a, b, c, d, e, f = mat
    return (a * x + c * y + e, b * x + d * y + f)


def load_trimsheet_svg(filepath):
    """
    Loads trim bands from `<rect>` elements inside an SVG file using stdlib
    `xml.etree.ElementTree`, recursively accumulating `<g transform="...">`
    matrices (`translate`, `scale`, `matrix`, `rotate`), normalizing against
    `viewBox` (or absolute `width`/`height`, deriving bounds cleanly if `%`
    dimensions appear without `viewBox`), and flipping SVG Y-down to UV V-up.
    """
    tree = ET.parse(str(filepath))
    root = tree.getroot()

    raw_rects = []

    def _walk(elem, parent_mat):
        local_mat = _parse_svg_transform(elem.attrib.get("transform"))
        cur_mat = _mul_svg_mat(parent_mat, local_mat)
        tag_name = elem.tag.rsplit("}", 1)[-1].lower()
        if tag_name == "rect":
            x = _parse_svg_number(elem.attrib.get("x"), 0.0)
            y = _parse_svg_number(elem.attrib.get("y"), 0.0)
            w = _parse_svg_number(elem.attrib.get("width"), 0.0)
            h = _parse_svg_number(elem.attrib.get("height"), 0.0)
            if w > 1e-9 and h > 1e-9:
                corners = (
                    _apply_svg_mat(cur_mat, x, y),
                    _apply_svg_mat(cur_mat, x + w, y),
                    _apply_svg_mat(cur_mat, x + w, y + h),
                    _apply_svg_mat(cur_mat, x, y + h),
                )
                rx0 = min(pt[0] for pt in corners)
                rx1 = max(pt[0] for pt in corners)
                ry0 = min(pt[1] for pt in corners)
                ry1 = max(pt[1] for pt in corners)
                if rx1 - rx0 > 1e-9 and ry1 - ry0 > 1e-9:
                    raw_rects.append((elem, rx0, ry0, rx1, ry1))
        for child in elem:
            _walk(child, cur_mat)

    _walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    if not raw_rects:
        return []

    vx, vy, vw, vh = 0.0, 0.0, 0.0, 0.0
    has_box = False
    viewbox = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if viewbox:
        parts = [p for p in re.split(r"[\s,]+", viewbox.strip()) if p]
        if len(parts) >= 4:
            vx = _parse_svg_number(parts[0], 0.0)
            vy = _parse_svg_number(parts[1], 0.0)
            vw = _parse_svg_number(parts[2], 0.0)
            vh = _parse_svg_number(parts[3], 0.0)
            has_box = vw > 1e-9 and vh > 1e-9

    if not has_box:
        w_attr = _parse_svg_abs_length(root.attrib.get("width"))
        h_attr = _parse_svg_abs_length(root.attrib.get("height"))
        if w_attr is not None and h_attr is not None:
            vx, vy, vw, vh = 0.0, 0.0, w_attr, h_attr
            has_box = True

    if not has_box:
        # Derive clean canvas bounds when viewBox is absent and root uses % or omits sizes.
        max_x = max(r[3] for r in raw_rects)
        max_y = max(r[4] for r in raw_rects)
        min_x = min(0.0, min(r[1] for r in raw_rects))
        min_y = min(0.0, min(r[2] for r in raw_rects))
        vx, vy = min_x, min_y
        if max_x <= 1.0 and max_y <= 1.0 and min_x >= 0.0 and min_y >= 0.0:
            vw, vh = 1.0, 1.0
        else:
            vw = max(1024.0, max_x - min_x)
            vh = max(1024.0, max_y - min_y)

    if vw <= 1e-9 or vh <= 1e-9:
        return []

    bands = []
    idx = 0
    for elem, rx0, ry0, rx1, ry1 in raw_rects:
        u0 = max(0.0, min(1.0, (rx0 - vx) / vw))
        u1 = max(0.0, min(1.0, (rx1 - vx) / vw))
        # Flip SVG Y-down to UV V-up
        v1 = max(0.0, min(1.0, 1.0 - (ry0 - vy) / vh))
        v0 = max(0.0, min(1.0, 1.0 - (ry1 - vy) / vh))
        if u1 - u0 <= 1e-6 or v1 - v0 <= 1e-6:
            continue

        idx += 1
        label = (
            elem.attrib.get("id")
            or elem.attrib.get("{http://www.inkscape.org/namespaces/inkscape}label")
            or elem.attrib.get("data-name")
            or f"Band_{idx}"
        )
        mode = elem.attrib.get("data-mode", "FIT")
        orient = elem.attrib.get("data-orientation", "AUTO")
        pad_px = int(_parse_svg_number(elem.attrib.get("data-padding"), 4))
        tag = elem.attrib.get("data-tag", "GENERIC")

        bands.append(TrimBand(
            name=label,
            u0=u0,
            v0=v0,
            u1=u1,
            v1=v1,
            orientation=orient,
            mode=mode,
            padding_px=pad_px,
            tag=tag,
        ))

    return bands


def load_trimsheet_json(filepath):
    """Loads a list of TrimBand objects from a JSON file."""
    with open(str(filepath), "r", encoding="utf-8") as fh:
        payload = json.load(fh)

    if isinstance(payload, list):
        raw_bands = payload
    elif isinstance(payload, dict):
        raw_bands = payload.get("bands", [])
    else:
        return []

    return [TrimBand.from_obj(item) for item in raw_bands if isinstance(item, dict)]


def save_trimsheet_json(filepath, bands):
    """Saves a sequence of TrimBand or PropertyGroup items to JSON."""
    try:
        serialized = [asdict(TrimBand.from_obj(b)) for b in (bands or ())]
        payload = {"version": 1, "bands": serialized}
        with open(str(filepath), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        return True, f"Saved {len(serialized)} trim band(s) to {filepath}."
    except Exception as exc:
        return False, f"Failed to save trimsheet JSON: {exc}"


def _island_loop_data(mesh, uv_layer, faces, uv_flat, ranges):
    polygons = getattr(mesh, "polygons", ())
    loop_count = len(getattr(mesh, "loops", ()))
    loops = []
    pts = []
    area_3d = 0.0
    area_uv = 0.0

    for fidx in faces:
        if not (0 <= fidx < len(polygons)):
            continue
        area_3d += float(getattr(polygons[fidx], "area", 0.0) or 0.0)
        if uv_flat is not None and ranges is not None:
            s = int(ranges[0][fidx])
            e = min(s + int(ranges[1][fidx]), loop_count)
            f_loops = list(range(s, e))
            f_pts = [(float(uv_flat[i * 2]), float(uv_flat[i * 2 + 1])) for i in f_loops]
        else:
            s, e = polygon_loop_range(polygons[fidx])
            f_loops = []
            f_pts = []
            for i in range(s, min(e, loop_count)):
                uv = loop_uv(uv_layer, i)
                if uv is not None:
                    f_loops.append(i)
                    f_pts.append(uv)

        if len(f_pts) < 3 or not all(math.isfinite(u) and math.isfinite(v) for u, v in f_pts):
            continue
        loops.extend(f_loops)
        pts.extend(f_pts)
        area2 = 0.0
        for k in range(len(f_pts)):
            x0, y0 = f_pts[k]
            x1, y1 = f_pts[(k + 1) % len(f_pts)]
            area2 += x0 * y1 - x1 * y0
        area_uv += abs(area2) * 0.5

    return loops, pts, area_uv, area_3d


def _rotate_pts(pts, angle):
    if not pts or abs(angle) <= 1e-12:
        return list(pts)
    cx = sum(p[0] for p in pts) / float(len(pts))
    cy = sum(p[1] for p in pts) / float(len(pts))
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    return [
        (
            cx + (u - cx) * cos_a - (v - cy) * sin_a,
            cy + (u - cx) * sin_a + (v - cy) * cos_a,
        )
        for u, v in pts
    ]


def _write_island_uvs(uv_layer, loops, pts, uv_flat=None):
    if uv_flat is not None:
        for li, (u, v) in zip(loops, pts):
            uv_flat[li * 2] = u
            uv_flat[li * 2 + 1] = v
    else:
        for li, (u, v) in zip(loops, pts):
            set_loop_uv(uv_layer, li, u, v)


def _match_island_to_band(island_info, norm_bands, resolution_px, target_td_px_m, unit_scale):
    """Hotspot scorer picking the best TrimBand for one island."""
    iso_aspect = island_info["aspect"]
    area_3d_m2 = max(1e-12, island_info["area_3d"] * (unit_scale * unit_scale))
    iso_tag = island_info["tag"]

    best_idx = 0
    best_cost = float("inf")

    for idx, band in enumerate(norm_bands):
        pu0, pv0, pu1, pv1 = band.padded_rect(resolution_px)
        bw = max(1e-6, pu1 - pu0)
        bh = max(1e-6, pv1 - pv0)

        if band.orientation == "HORIZONTAL":
            band_aspect = bw / bh
        elif band.orientation == "VERTICAL":
            band_aspect = bh / bw
        else:
            band_aspect = max(bw, bh) / max(1e-6, min(bw, bh))

        # Aspect cost
        if band.mode in ("TILE_U", "TILE_V"):
            # Tiling strips favor elongated islands; compare against strip ratio
            aspect_cost = 0.25 * abs(math.log(max(iso_aspect, 1.0) / max(band_aspect, 1.0)))
        elif band.mode == "PACK_INSIDE_TRIM":
            aspect_cost = 0.35 * abs(math.log(max(iso_aspect, 1e-6) / max(band_aspect, 1e-6)))
        elif band.mode == "RADIAL":
            aspect_cost = abs(math.log(max(iso_aspect, 1e-6)))
        else:
            aspect_cost = abs(math.log(max(iso_aspect, 1e-6) / max(band_aspect, 1e-6)))

        # Optional target texel density cost
        td_cost = 0.0
        if target_td_px_m and target_td_px_m > 0.0:
            est_uv_area = bw * bh * 0.75
            td_if_fit = float(resolution_px) * math.sqrt(est_uv_area / area_3d_m2)
            td_cost = 0.5 * abs(math.log(max(td_if_fit, 1e-6) / float(target_td_px_m)))

        tag_cost = 0.0 if (band.tag == "GENERIC" or band.tag == iso_tag) else 1.5

        total = aspect_cost + td_cost + tag_cost
        if total < best_cost:
            best_cost = total
            best_idx = idx

    return best_idx


def fit_islands_to_trimsheet(
    mesh,
    uv_layer,
    island_analysis,
    bands,
    resolution_px=2048,
    target_td_px_m=None,
    unit_scale=1.0,
    report=None,
):
    """
    Fits islands of `island_analysis` into matching `TrimBand` rectangles.

    Supports `FIT`, `TILE_U`, `TILE_V`, `RADIAL`, and `PACK_INSIDE_TRIM`
    (which delegates to `packer.bitmask_pack_islands`).
    Returns a summary dict: `{"ok", "fitted_islands", "band_assignments", "warnings", "info"}`.
    """
    warnings = []
    info = []
    assignments = {}

    if mesh is None or uv_layer is None or island_analysis is None:
        warnings.append("Trimsheet fit skipped: mesh, UV layer, or island analysis missing.")
        return {"ok": False, "fitted_islands": 0, "band_assignments": {}, "warnings": warnings, "info": info}

    norm_bands = [
        TrimBand.from_obj(b) for b in (bands or ())
        if b is not None
    ]
    norm_bands = [b for b in norm_bands if b.width > 1e-6 and b.height > 1e-6]
    if not norm_bands:
        warnings.append("Trimsheet fit skipped: no valid trim bands defined.")
        return {"ok": False, "fitted_islands": 0, "band_assignments": {}, "warnings": warnings, "info": info}

    islands = getattr(island_analysis, "islands", None) or []
    if not islands:
        info.append("No islands to fit into trimsheet.")
        return {"ok": True, "fitted_islands": 0, "band_assignments": {}, "warnings": warnings, "info": info}

    res = max(64, int(resolution_px or 2048))
    u_scale = float(unit_scale or 1.0)
    loop_count = len(getattr(mesh, "loops", ()))
    polygons = getattr(mesh, "polygons", ())
    uv_flat = read_all_uvs(uv_layer, loop_count)
    ranges = bulk_loop_ranges(mesh, len(polygons))

    # Extract per-island metrics and intrinsic min-area rotation
    island_infos = []
    for rec in islands:
        faces = rec.get("faces") or ()
        loops, pts, area_uv, area_3d = _island_loop_data(
            mesh, uv_layer, faces, uv_flat, ranges
        )
        if not loops or not pts:
            continue

        base_angle, _, _ = min_area_angle(pts)
        aligned_pts = _rotate_pts(pts, base_angle)
        min_u = min(p[0] for p in aligned_pts)
        max_u = max(p[0] for p in aligned_pts)
        min_v = min(p[1] for p in aligned_pts)
        max_v = max(p[1] for p in aligned_pts)
        w = max(1e-9, max_u - min_u)
        h = max(1e-9, max_v - min_v)
        # Ensure aligned_pts has long axis horizontal (w >= h)
        if h > w:
            aligned_pts = _rotate_pts(aligned_pts, 0.5 * math.pi)
            min_u = min(p[0] for p in aligned_pts)
            max_u = max(p[0] for p in aligned_pts)
            min_v = min(p[1] for p in aligned_pts)
            max_v = max(p[1] for p in aligned_pts)
            w = max(1e-9, max_u - min_u)
            h = max(1e-9, max_v - min_v)

        aspect = w / h
        iso_tag = str(rec.get("tag", "GENERIC") or "GENERIC").upper()
        island_infos.append({
            "record": rec,
            "id": rec.get("id", len(island_infos)),
            "loops": loops,
            "pts": pts,
            "horiz_pts": aligned_pts,
            "w": w,
            "h": h,
            "aspect": aspect,
            "area_uv": area_uv,
            "area_3d": area_3d,
            "tag": iso_tag,
        })

    # Assign each island to its best matching TrimBand
    by_band = {idx: [] for idx in range(len(norm_bands))}
    for iinfo in island_infos:
        bidx = _match_island_to_band(
            iinfo, norm_bands, res, target_td_px_m, u_scale
        )
        by_band[bidx].append(iinfo)
        assignments[iinfo["id"]] = norm_bands[bidx].name

    fitted_count = 0
    pack_groups = []

    for bidx, group in by_band.items():
        if not group:
            continue
        band = norm_bands[bidx]
        pu0, pv0, pu1, pv1 = band.padded_rect(res)
        bw = max(1e-6, pu1 - pu0)
        bh = max(1e-6, pv1 - pv0)
        bcx = 0.5 * (pu0 + pu1)
        bcy = 0.5 * (pv0 + pv1)

        if band.mode == "PACK_INSIDE_TRIM":
            pack_groups.append((band, group, (pu0, pv0, pu1, pv1)))
            continue

        for iinfo in group:
            pts_work = list(iinfo["horiz_pts"])

            # Determine orientation inside band
            if band.mode == "TILE_U":
                want_horizontal = True
            elif band.mode == "TILE_V":
                want_horizontal = False
            elif band.orientation == "HORIZONTAL":
                want_horizontal = True
            elif band.orientation == "VERTICAL":
                want_horizontal = False
            else:
                want_horizontal = bw >= bh

            if not want_horizontal:
                pts_work = _rotate_pts(pts_work, 0.5 * math.pi)

            mn_u = min(p[0] for p in pts_work)
            mx_u = max(p[0] for p in pts_work)
            mn_v = min(p[1] for p in pts_work)
            mx_v = max(p[1] for p in pts_work)
            iw = max(1e-9, mx_u - mn_u)
            ih = max(1e-9, mx_v - mn_v)
            icx = 0.5 * (mn_u + mx_u)
            icy = 0.5 * (mn_v + mx_v)

            if band.mode == "TILE_U":
                scale = bh / ih
                # Anchor left edge at pu0 and center vertically in [pv0, pv1]
                new_pts = [
                    (pu0 + (u - mn_u) * scale, bcy + (v - icy) * scale)
                    for u, v in pts_work
                ]
            elif band.mode == "TILE_V":
                scale = bw / iw
                # Anchor bottom edge at pv0 and center horizontally in [pu0, pu1]
                new_pts = [
                    (bcx + (u - icx) * scale, pv0 + (v - mn_v) * scale)
                    for u, v in pts_work
                ]
            elif band.mode == "RADIAL":
                scale = min(bw / iw, bh / ih)
                new_pts = [
                    (bcx + (u - icx) * scale, bcy + (v - icy) * scale)
                    for u, v in pts_work
                ]
            else:  # 'FIT'
                scale = min(bw / iw, bh / ih)
                new_pts = [
                    (bcx + (u - icx) * scale, bcy + (v - icy) * scale)
                    for u, v in pts_work
                ]

            _write_island_uvs(uv_layer, iinfo["loops"], new_pts, uv_flat=uv_flat)
            fitted_count += 1

    if uv_flat is not None:
        write_all_uvs(uv_layer, uv_flat)

    # Delegate PACK_INSIDE_TRIM bands to bitmask_pack_islands
    for band, group, box in pack_groups:
        pad_uv = float(band.padding_px) / float(res)
        records = [iinfo["record"] for iinfo in group]
        pack_res = bitmask_pack_islands(
            mesh=mesh,
            uv_layer=uv_layer,
            island_records=records,
            margin_uv=max(0.0, pad_uv),
            rotation_mode="NONE" if band.orientation != "AUTO" else "CARDINAL",
            respect_pinned_uvs=False,
            grid_size=512,
            box=box,
            time_budget_s=0.5,
            preserve_scale=False,
            target_fill=0.78,
        )
        if pack_res.ok:
            fitted_count += len(group)
            info.append(
                f"Band '{band.name}': packed {len(group)} island(s) "
                f"(fill {pack_res.coverage:.1%})."
            )
        else:
            warnings.extend(pack_res.warnings)

    if hasattr(mesh, "update"):
        try:
            mesh.update()
        except Exception:
            pass

    info.append(f"Trimsheet fit complete: {fitted_count} island(s) fitted across {len(norm_bands)} band(s).")
    if callable(report):
        for msg in info + warnings:
            report(msg)

    return {
        "ok": True,
        "fitted_islands": fitted_count,
        "band_assignments": assignments,
        "warnings": warnings,
        "info": info,
    }
