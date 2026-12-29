"""Up to four lines of text on the back of a plate, cut in or flush, readable when the plate is turned over."""
import numpy as np

import nameplate as npl
import platefonts
import plateshape

DEPTH_MM = 0.6
_MIN_MM = 3.0
_EDGE_MM = 1.2
_CLEAR_MM = 1.2
_MAX_LINES = 4
_MAX_CHARS = 40


def normalize(spec: dict):
    """({"back": {...}} or {}, error)."""
    back = spec.get("back")
    if not back:
        return {}, None
    if not isinstance(back, dict) or not isinstance(back.get("lines"), list):
        return None, "Text on the back must be a list of lines."
    lines = [str(t).strip() for t in back["lines"] if str(t).strip()]
    if not lines:
        return {}, None
    if len(lines) > _MAX_LINES or any(len(t) > _MAX_CHARS for t in lines):
        return None, f"The back takes up to {_MAX_LINES} lines of {_MAX_CHARS} letters."
    try:
        size = float(back.get("size_mm") or 4.0)
    except (TypeError, ValueError):
        return None, "Letter height on the back must be a number."
    if not _MIN_MM <= size <= 10.0:
        return None, f"Letters on the back are {_MIN_MM:g} to 10 mm tall."
    style = str(back.get("style") or "cut")
    if style not in ("cut", "flush"):
        return None, "Text on the back is cut in or flush."
    return {"back": {"lines": lines, "size_mm": size, "style": style}}, None


def per_name(spec: dict, rows: list):
    """({"backs": [a back or None per row]} or {}, error), for "Many names" with each name's own back."""
    backs = spec.get("backs")
    if not backs:
        return {}, None
    if not isinstance(backs, list) or len(backs) != len(rows):
        return None, "Give one back for each name."
    out = []
    for row, back in zip(rows, backs):
        got, err = normalize({"back": back})
        if err:
            return None, f"{next((c for c in row if c), 'A name')}: {err}"
        out.append(got.get("back"))
    return {"backs": out}, None


def rect_of(contour):
    pts = np.asarray(contour)
    (x0, y0), (x1, y1) = pts.min(axis=0), pts.max(axis=0)
    return float(x0), float(y0), float(x1), float(y1)


def _spot(field, outline, taken, w, h):
    """The centre nearest the middle where a w × h block stays inside the outline and off everything else."""
    ox0, oy0, ox1, oy1 = rect_of(outline)
    mx, my = 0.5 * (ox0 + ox1), 0.5 * (oy0 + oy1)
    gx, gy = np.meshgrid(np.append(np.arange(ox0 + w / 2, ox1 - w / 2 + 0.01, 0.8), mx),
                         np.append(np.arange(oy0 + h / 2, oy1 - h / 2 + 0.01, 0.8), my))
    x, y = gx.ravel(), gy.ravel()
    free = np.ones(x.size, dtype=bool)
    for a, b, c, d in taken:
        free &= ~((x - w / 2 < c) & (x + w / 2 > a) & (y - h / 2 < d) & (y + h / 2 > b))
    edge = [(dx, dy) for dx in np.linspace(-w / 2, w / 2, 17) for dy in (-h / 2, h / 2)]
    edge += [(dx, dy) for dy in np.linspace(-h / 2, h / 2, 9) for dx in (-w / 2, w / 2)]
    for dx, dy in edge:
        free &= field.at(x + dx, y + dy) <= -_EDGE_MM
    if not free.any():
        return None
    far = np.where(free, (x - mx) ** 2 + (y - my) ** 2, np.inf)
    best = int(np.argmin(far))
    return float(x[best]), float(y[best])


def place(back: dict, font_path: str, outline, taken_contours, plate_mm: float, face_down: bool, warnings):
    """The letters, placed in the coordinates the plate is built in. Raises ValueError with a plain message."""
    if plate_mm < DEPTH_MM + 0.4 - 1e-6:
        raise ValueError("The plate is too thin for text on the back.")
    font = platefonts.load(font_path)
    missing = [c for t in back["lines"] for c in t if c != " " and not font.glyph_id(c)]
    if missing:
        raise ValueError(f"The lettering on the back has no {' '.join(dict.fromkeys(missing))}. Change that line.")
    taken = [npl._rect_grown(rect_of(c), _CLEAR_MM) for c in taken_contours]
    size = back["size_mm"]
    field = plateshape._Field([outline])
    while True:
        groups, bbox, _ = npl._layout_text([{"text": t, "size_mm": size} for t in back["lines"]], font)
        spot = _spot(field, outline, taken, bbox[1] - bbox[0], bbox[3] - bbox[2])
        if spot:
            break
        if size <= _MIN_MM:
            raise ValueError("The text on the back does not fit beside what else is there. Use fewer or shorter "
                             "lines, a bigger plate or more padding, or leave out the QR code or pocket.")
        size = max(_MIN_MM, size - 0.5)
    if size < back["size_mm"]:
        warnings.append(f"The letters on the back are {size:g} mm tall so they fit.")
    if not face_down:       # the back is the underside: mirrored here, it reads right when turned over
        groups = npl._mirror_groups_x(groups)
    # small letters need no finer curve than this, and every point costs the triangulation time
    groups = [(plateshape._simplify(o, 0.03), [plateshape._simplify(h, 0.03) for h in hs]) for o, hs in groups]
    return npl._shift_groups(groups, *spot)


def cuts(groups):
    return [(list(reversed(outer)), DEPTH_MM) for outer, _ in groups]


def preview(overlay, groups, plate_colour: str, z: float, up: bool):
    """Cut-in letters painted for the 3D preview, where a shallow cut seen straight on does not show."""
    rects = []
    for outer, holes in groups:
        edges = [(a, b) for c in [outer, *holes] for a, b in zip(c, c[1:] + c[:1])]
        y = min(p[1] for p in outer) + 0.075
        while y < max(p[1] for p in outer):
            xs = sorted(ax + (y - ay) * (bx - ax) / (by - ay) for (ax, ay), (bx, by) in edges if (ay > y) != (by > y))
            rects += [[round(x0, 3), round(y - 0.075, 3), round(x1, 3), round(y + 0.075, 3), round(z, 4)]
                      for x0, x1 in zip(xs[::2], xs[1::2])]
            y += 0.15
    if overlay:
        return {**overlay, "rects": overlay["rects"] + rects}
    light = sum(int(plate_colour[i:i + 2], 16) * w for i, w in ((1, 0.21), (3, 0.72), (5, 0.07))) >= 160
    return {"colour": "#101010" if light else "#F4F4F4", "rects": rects, "up": up}


def meshes(plate_mesh, text_mesh, groups, style: str, z0: float, z1: float):
    """Fill the middles of O and the like again and, for flush letters, lay the letter colour in the cuts."""
    islands = [(list(reversed(h)), []) for _, holes in groups for h in holes]
    if islands:
        plate_mesh = npl._join_meshes(plate_mesh, npl._extrude_groups(islands, z0, z1))
    if style == "flush":
        text_mesh = npl._join_meshes(text_mesh, npl._extrude_groups(groups, z0, z1))
    return plate_mesh, text_mesh
