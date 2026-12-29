"""Letter choices: font, spacing, first letter, curve, joined script, the outline behind, and cut-in letters."""
import math
import re

import numpy as np

import nameplate as npl
import platefonts
import plateshape

_JOIN_MM = 0.15          # how far script letters are swelled, so ones that only touch become one
_TOUCH_MM = 0.2
_FLOOR_MM = 0.4          # the coloured layer at the bottom of cut-in letters
_BASE_MM = 0.8           # the least plate left under that layer
_CURVE_ANGLE = 2.4       # the widest arc a curved name takes, in radians
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _number(raw, default, lo, hi, label):
    if raw in (None, ""):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number.")
    if not lo <= value <= hi:
        raise ValueError(f"{label} must be between {lo:g} and {hi:g}.")
    return round(value, 3)


def normalize(spec: dict):
    """The letter fields that are set, validated: ({...}, error)."""
    out = {}
    try:
        font = str(spec.get("font") or platefonts.DEFAULT)
        if not platefonts.known(font):
            return None, "Unknown font."
        if font != platefonts.DEFAULT:
            out["font"] = font
        spacing = _number(spec.get("spacing_mm"), 0.0, -1.0, 5.0, "Letter spacing")
        if spacing:
            out["spacing_mm"] = spacing
        first = _number(spec.get("first_scale"), 1.0, 1.0, 2.0, "First letter size")
        if first != 1.0:
            out["first_scale"] = first
        if spec.get("curve") and str(spec.get("shape") or "") == "circle":
            out["curve"] = True
        outline = spec.get("outline")
        if outline:
            if not isinstance(outline, dict):
                return None, "Outline must be an object."
            colour = str(outline.get("colour") or "#E0A030")
            if not _HEX.match(colour):
                return None, "Invalid outline colour; use #RRGGBB."
            out["outline"] = {"w_mm": _number(outline.get("w_mm"), 1.2, 0.5, 3.0, "Outline width"),
                              "colour": colour.upper()}
        if spec.get("cut_in"):
            out["cut_in"] = True
    except ValueError as exc:
        return None, str(exc)
    if spec.get("face_down") and (out.get("outline") or out.get("cut_in")):
        return None, "Flush letters cannot also be cut in or have an outline."
    if out.get("cut_in") and out.get("outline"):
        return None, "Cut-in letters cannot have an outline."
    if out.get("cut_in") and spec.get("border"):
        return None, "Cut-in letters and a raised border cannot be combined."
    return out, None


# ---------------------------------------------------------------- Union and swelling of outlines

def merge(contours, grow: float = 0.0):
    """The contours (nonzero filled) as clean groups without overlaps, swelled by `grow` mm."""
    a = np.concatenate([np.asarray(c, dtype=np.float64) for c in contours])
    b = np.concatenate([np.roll(np.asarray(c, dtype=np.float64), -1, axis=0) for c in contours])
    lo, hi = a.min(axis=0) - grow - 1.0, a.max(axis=0) + grow + 1.0
    step = max(0.07, float(math.sqrt(np.prod(hi - lo) / 3_000_000)))
    xs = np.arange(lo[0], hi[0] + step, step) + step * 0.013
    ys = np.arange(lo[1], hi[1] + step, step) + step * 0.017
    band = grow + 3 * step
    dist = np.full((len(ys), len(xs)), band)
    wind = np.zeros((len(ys), len(xs) + 1), dtype=np.int32)
    for (ax, ay), (bx, by) in zip(a.tolist(), b.tolist()):
        i0, i1 = np.searchsorted(xs, (min(ax, bx) - band, max(ax, bx) + band))
        j0, j1 = np.searchsorted(ys, (min(ay, by) - band, max(ay, by) + band))
        dx, dy = bx - ax, by - ay
        rx, ry = xs[i0:i1] - ax, ys[j0:j1, None] - ay
        t = np.clip((rx * dx + ry * dy) / max(dx * dx + dy * dy, 1e-18), 0.0, 1.0)
        part = dist[j0:j1, i0:i1]
        np.minimum(part, np.hypot(rx - t * dx, ry - t * dy), out=part)
        if dy:
            r0, r1 = np.searchsorted(ys, (min(ay, by), max(ay, by)))
            cross = ax + (ys[r0:r1] - ay) * dx / dy
            np.add.at(wind, (np.arange(r0, r1), np.searchsorted(xs, cross)), 1 if dy > 0 else -1)
    inside = np.cumsum(wind[:, :-1], axis=1) != 0
    field = np.where(inside, -dist, dist)
    loops = plateshape._level_contours(field, xs, ys, grow, least_area=0.1)
    return npl._classify_contours_by_depth(loops)


def _contours(groups):
    return [c for outer, holes in groups for c in [outer] + list(holes)]


# ---------------------------------------------------------------- Layout

def _dense(contour, step: float):
    out = []
    for (ax, ay), (bx, by) in zip(contour, contour[1:] + contour[:1]):
        n = max(1, int(math.ceil(math.hypot(bx - ax, by - ay) / step)))
        out.extend((ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(n))
    return out


def _closing_shift(prev, cur, most: float) -> float:
    """How far `cur` has to move left to touch `prev`."""
    a = np.asarray([p for c in prev for p in _dense(c, _TOUCH_MM)])
    b = np.asarray([p for c in cur for p in _dense(c, _TOUCH_MM)])
    shift = 0.0
    while shift < most:
        d = a[None, :, :] - (b[:, None, :] - (shift, 0.0))
        if np.min(np.sum(d * d, axis=2)) <= _TOUCH_MM ** 2:
            return shift
        shift += _TOUCH_MM
    return 0.0


def _line(text, font, size, spacing, first, script):
    """One line's contours, baseline at y = 0, and its x extent."""
    pen, prev_gid, before = 0.0, None, None
    contours = []
    for i, ch in enumerate(text):
        if ch in "\r\n":
            continue
        scale = size * (first if i == 0 else 1.0) / font.cap_height
        if ch == " ":
            gid = font.glyph_id(" ")
            pen += (font.advance(gid) * scale if gid else size * 0.4) + spacing
            prev_gid, before = None, None
            continue
        gid = font.glyph_id(ch)
        if not gid:
            continue
        if prev_gid is not None:
            pen += font.kerning(prev_gid, gid) * scale
        glyph = [[(x + pen, y) for x, y in c] for c in font.glyph_polygons(gid, scale)]
        if script and spacing <= 0 and before and glyph:
            shift = _closing_shift(before, glyph, size * 0.6)
            if shift:
                glyph = [[(x - shift, y) for x, y in c] for c in glyph]
                pen -= shift
        contours += glyph
        before = glyph or None
        pen += font.advance(gid) * scale + spacing
        prev_gid = gid
    return contours


def _arc(contours, size):
    """The line bent over the top of a circle."""
    xs = [x for c in contours for x, _ in c]
    mid, width = 0.5 * (min(xs) + max(xs)), max(xs) - min(xs)
    radius = max(width / _CURVE_ANGLE, 2.0 * size)

    def bend(x, y):
        at = (x - mid) / radius
        return ((radius + y) * math.sin(at), (radius + y) * math.cos(at) - radius)

    return [[bend(*p) for p in _dense(c, 0.6)] for c in contours], radius


def layout(spec: dict, font_path: str):
    """(groups, bbox, warnings, error) like nameplate's own layout, which still does a plain name."""
    try:
        return _layout(spec, font_path)
    except platefonts.LetterError as exc:
        return [], None, [], str(exc)


def _layout(spec: dict, font_path: str):
    lines = [ln for ln in spec["lines"] if isinstance(ln, dict) and str(ln.get("text") or "").strip()]
    font_id = str(spec.get("font") or platefonts.DEFAULT)
    font = platefonts.load(platefonts.path_of(font_id, font_path))
    missing = [c for ln in lines for c in str(ln["text"]) if not c.isspace() and not font.glyph_id(c)]
    if missing:
        return [], None, [], (f"{platefonts.name_of(font_id)} has no letter {' '.join(dict.fromkeys(missing))}. "
                              "Pick another font or change the text.")
    if not any(spec.get(k) for k in ("font", "spacing_mm", "first_scale", "curve")):
        groups, bbox, _ = npl._layout_text(spec["lines"], font)
        return groups, bbox, [], None
    script = font_id in platefonts.SCRIPTS
    spacing = float(spec.get("spacing_mm") or 0.0)
    groups, bottom = [], None
    for n, entry in enumerate(lines):
        size = float(entry.get("size_mm") or 12.0)
        first = float(spec.get("first_scale") or 1.0) if n == 0 else 1.0
        contours = _line(str(entry["text"]).strip(), font, size, spacing, first, script)
        if not contours:
            continue
        if n == 0 and spec.get("curve"):
            contours, _radius = _arc(contours, size)
        made = merge(contours, _JOIN_MM if script else 0.0)
        pts = np.concatenate([np.asarray(o) for o, _ in made])
        (x0, y0), (x1, y1) = pts.min(axis=0), pts.max(axis=0)
        dx = -0.5 * (x0 + x1)
        dy = -y1 if bottom is None else bottom - 0.35 * size - y1
        bottom = y0 + dy
        groups += npl._shift_groups(made, float(dx), float(dy))
    if not groups:
        return [], None, [], None
    groups, bbox = npl._recenter_groups(groups)
    return groups, bbox, [], None


def anchor(spec: dict, groups):
    """For a curved name: a point under it, so that a round plate keeps the name along its top."""
    if not spec.get("curve"):
        return []
    pts = [p for outer, _ in groups for p in outer]
    xs, top = [p[0] for p in pts], max(p[1] for p in pts)
    size = float(spec["lines"][0].get("size_mm") or 12.0)
    radius = max((max(xs) - min(xs)) / _CURVE_ANGLE, 2.0 * size)
    return [(0.5 * (min(xs) + max(xs)), top - 2.0 * (radius + 0.5 * size))]


# ---------------------------------------------------------------- After the plate is built

def cut_depth(plate_mm: float, text_mm: float) -> float:
    depth = min(text_mm, 0.6, plate_mm - _FLOOR_MM - _BASE_MM)
    if depth < 0.39:
        raise ValueError("The plate is too thin for cut-in letters. Make it at least 2 mm.")
    return depth


def under_cut(plate_mm: float, text_mm: float) -> float:
    """The thickness of the plate below cut-in letters and their coloured floor."""
    return plate_mm - cut_depth(plate_mm, text_mm) - _FLOOR_MM


def cut_in(res: dict, plate_mm: float, text_mm: float) -> dict:
    """Lay the coloured floor and the cut letters on a plate built without them."""
    outer, holes, content = res["layout"]
    depth = cut_depth(plate_mm, text_mm)
    low = float(res["plate_mm"])
    top = low + _FLOOR_MM + depth
    around = npl._inlay_groups(outer, holes, content)
    res["bodies"]["plate"] = npl._join_meshes(
        npl._join_meshes(res["bodies"]["plate"], npl._extrude_groups(around, low, low + _FLOOR_MM)),
        npl._extrude_groups(around, low + _FLOOR_MM, top))
    res["bodies"]["text"] = npl._extrude_groups(content, low, low + _FLOOR_MM)
    res["plate_mm"] = round(top, 4)
    res["size_mm"][2] = round(top, 4)
    res["warnings"].append("The floor of the cut letters is in the letter colour. That takes two heads; "
                           "with one, the letters show by their depth.")
    return res


def add_outline(res: dict, outline: dict, text_mm: float) -> dict:
    """A layer in its own colour behind the letters, with the letters standing on it."""
    content = res["layout"][2]
    base = float(res["plate_mm"])
    rise = max(0.4, round(0.6 * text_mm, 2))
    behind = merge(_contours(content), outline["w_mm"])
    res["bodies"]["outline"] = npl._extrude_groups(behind, base, base + rise)
    res["bodies"]["text"] = npl._extrude_groups(content, base + rise, base + rise + text_mm)
    res["outline_top_mm"] = round(base + rise, 4)
    res["size_mm"][2] = round(max(res["size_mm"][2], base + rise + text_mm), 4)
    return res
