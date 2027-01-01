"""Reads an SVG logo: its filled shapes as outlines to build with."""
import math
import re
from xml.etree import ElementTree as _ET

from plategeom import (
    ICON_FLAT_TOL, circle_hole_contour, classify_contours, classify_contours_by_depth, clean_polygon, fit_groups_unit,
    flatten_quad, merge_groups, oval_contour, rounded_rect_contour, shift_contour, signed_area,
)

_MAX_SVG_CHARS = 60_000
_MAX_SVG_CONTOURS = 80
_MAX_SVG_POINTS = 3000
_MAX_SVG_RAW_POINTS = 50_000     # of all curves as they are drawn, before they are tidied
_MAX_SVG_REACH = 1e9
_SVG_TOO_MANY_ERROR = "This SVG has too many shapes to build. Save it as a simpler logo and try again."
_SVG_INVALID_ERROR = "This SVG is not valid, so it cannot be read."
_SVG_SHAPE_ERROR = (
    "This SVG has no closed shapes to build. A logo needs filled paths, rectangles, circles, "
    "ellipses or polygons."
)
_SVG_UNSUPPORTED_ERROR = (
    "This SVG uses shapes we cannot build. Keep it to filled paths, rectangles, circles and polygons."
)
_SVG_TOKEN_RE = re.compile(r"([A-Za-z])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
_SVG_FUNC_RE = re.compile(r"\b([A-Za-z]+)\s*\(([^()]*)\)")
_SVG_UNSUPPORTED_TRANSFORM = "This SVG uses a transform we cannot apply."


def _svg_numbers(text: str):
    return [float(m[1]) for m in _SVG_TOKEN_RE.findall(text) if m[1]]


def _svg_attr(elem, *names):
    for name in names:
        value = elem.get(name)
        if value is None:
            continue
        if value.strip() == "":
            continue
        return value
    return None


def _svg_style(elem, name):
    """A drawing property, from style="..." (as Inkscape writes it) or from an attribute of its own."""
    found = None
    for rule in (elem.get("style") or "").split(";"):
        key, _, value = rule.partition(":")
        if key.strip().lower() == name:
            found = value.split("!")[0]
    return (found or _svg_attr(elem, name) or "").strip().lower()


def _svg_apply_classes(root):
    """What a <style> sheet says about fill and display, written onto the shapes it names (.a, path, path.a, #id).
    What a shape's own style says still wins."""
    rules = {}
    order = 0
    for sheet in root.iter():
        if _svg_local_name(sheet.tag) != "style":
            continue
        css = re.sub(r"/\*.*?(\*/|$)", " ", "".join(sheet.itertext()), flags=re.S)
        for block in css.split("}"):
            selectors, _, body = block.partition("{")
            said = {}
            for part in body.split(";"):
                key, _, value = part.partition(":")
                if key.strip().lower() in ("fill", "fill-rule", "display") and value.strip():
                    said[key.strip().lower()] = value.strip()
            if not said:
                continue
            for selector in selectors.split(","):
                order += 1
                rank = 2 if "#" in selector else 1 if "." in selector else 0
                have = rules.setdefault(selector.strip(), {})
                for name, value in said.items():
                    have[name] = ((rank, order), value)
    if not rules:
        return
    for elem in root.iter():
        tag = str(elem.tag).rsplit("}", 1)[-1]
        names = [tag, "#" + (elem.get("id") or "")]
        for cls in (elem.get("class") or "").split():
            names += ["." + cls, f"{tag}.{cls}"]
        said = {}
        for selector in names:
            for name, ranked in rules.get(selector, {}).items():
                said[name] = max(said.get(name, ranked), ranked)
        if said:
            css = "".join(f"{name}:{value};" for name, (_, value) in said.items())
            elem.set("style", css + (elem.get("style") or ""))


def _svg_len(value, default: float = 0.0) -> float:
    """A user-unit length, with the few units SVG lets a logo author write."""
    s = str(value).strip().lower()
    if s.endswith("px") or s.endswith("pt"):
        s = s[:-2]
    elif s.endswith("em"):
        return 16.0 * _svg_len(s[:-2], default)
    try:
        return float(s)
    except ValueError:
        return default


def _mat_apply(m, x: float, y: float):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _mat_mul(m1, m2):
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1,
    )


def _parse_svg_transform(value: str):
    """The whole transform list as one matrix, or None if it uses something we do not apply."""
    mat = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for name, arg_text in _SVG_FUNC_RE.findall(value):
        args = _svg_numbers(arg_text)
        kind = name.lower()
        if kind == "translate":
            tx = args[0] if args else 0.0
            ty = args[1] if len(args) > 1 else 0.0
            part = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif kind == "scale":
            sx = args[0] if args else 1.0
            sy = args[1] if len(args) > 1 else sx
            part = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif kind == "rotate":
            angle = math.radians(args[0]) if args else 0.0
            if not math.isfinite(angle):
                raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
            cx = args[1] if len(args) > 2 else 0.0
            cy = args[2] if len(args) > 2 else 0.0
            ca, sa = math.cos(angle), math.sin(angle)
            part = (ca, sa, -sa, ca, cx - ca * cx + sa * cy, cy - sa * cx - ca * cy)
        elif kind in ("skewx", "skewy") and not (args and math.isfinite(args[0])):
            raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
        elif kind == "skewx":
            part = (1.0, 0.0, math.tan(math.radians(args[0])), 1.0, 0.0, 0.0)
        elif kind == "skewy":
            part = (1.0, math.tan(math.radians(args[0])), 0.0, 1.0, 0.0, 0.0)
        elif kind == "matrix" and len(args) == 6:
            part = tuple(args)
        else:
            raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
        if not all(math.isfinite(v) for v in part):
            raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
        mat = _mat_mul(mat, part)   # SVG lists apply right to left, so each part goes on the right
    return mat


def _cubic_is_flat(p0, p1, p2, p3, tol) -> bool:
    """True when both control points sit on the chord p0-p3 within tol."""
    dx, dy = p3[0] - p0[0], p3[1] - p0[1]
    span = dx * dx + dy * dy
    if span <= 1e-12:
        return max(
            math.hypot(p1[0] - p0[0], p1[1] - p0[1]),
            math.hypot(p2[0] - p0[0], p2[1] - p0[1]),
        ) <= tol
    for p in (p1, p2):
        t = ((p[0] - p0[0]) * dx + (p[1] - p0[1]) * dy) / span
        if t < -0.05 or t > 1.05:
            return False
        if math.hypot(p[0] - (p0[0] + t * dx), p[1] - (p0[1] + t * dy)) > tol:
            return False
    return True


def _flatten_cubic(p0, p1, p2, p3, tol, out, depth: int = 0):
    """Flatten a cubic Bezier into `out` (excluding p0, including p3)."""
    if depth >= 12 or _cubic_is_flat(p0, p1, p2, p3, tol):
        out.append(p3)
        return
    m01 = tuple(0.5 * (a + b) for a, b in zip(p0, p1))
    m12 = tuple(0.5 * (a + b) for a, b in zip(p1, p2))
    m23 = tuple(0.5 * (a + b) for a, b in zip(p2, p3))
    m012 = tuple(0.5 * (a + b) for a, b in zip(m01, m12))
    m123 = tuple(0.5 * (a + b) for a, b in zip(m12, m23))
    mid = tuple(0.5 * (a + b) for a, b in zip(m012, m123))
    _flatten_cubic(p0, m01, m012, mid, tol, out, depth + 1)
    _flatten_cubic(mid, m123, m23, p3, tol, out, depth + 1)


def _flatten_arc(p0, rx, ry, turn, large, sweep, p1, tol, out):
    """An SVG arc as cubics of a quarter turn at most, into `out` (excluding p0, including p1)."""
    rx, ry = abs(rx), abs(ry)
    if not all(math.isfinite(v) for v in (*p0, *p1, rx, ry, turn)):
        raise ValueError(_SVG_UNSUPPORTED_ERROR)
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    hx, hy = 0.5 * (p0[0] - p1[0]), 0.5 * (p0[1] - p1[1])
    x, y = cos * hx + sin * hy, cos * hy - sin * hx
    reach = math.hypot(x / rx, y / ry) if rx and ry else 0.0
    if not 0.0 < reach < _MAX_SVG_REACH:      # no radius or nowhere to go: a straight line
        out.append(p1)
        return
    if reach > 1.0:                            # radii too small to get there are grown until they do
        rx, ry = rx * reach, ry * reach
    ux, uy = x / rx, y / ry
    off = math.sqrt(max(0.0, 1.0 / (ux * ux + uy * uy) - 1.0)) * (-1.0 if large == sweep else 1.0)
    cu, cv = off * uy, -off * ux               # the centre, on the circle the ellipse is stretched from
    a0 = math.atan2(uy - cv, ux - cu)
    delta = math.atan2(-uy - cv, -ux - cu) - a0
    if sweep and delta < 0.0:
        delta += 2.0 * math.pi
    elif not sweep and delta > 0.0:
        delta -= 2.0 * math.pi
    mx, my = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])

    def place(u, v):
        return (mx + cos * rx * (u + cu) - sin * ry * (v + cv), my + sin * rx * (u + cu) + cos * ry * (v + cv))

    steps = max(1, math.ceil(abs(delta) / (0.5 * math.pi) - 1e-9))
    step = delta / steps
    k = 4.0 / 3.0 * math.tan(step / 4.0)
    start = p0
    for n in range(steps):
        a, b = a0 + n * step, a0 + (n + 1) * step
        end = p1 if n == steps - 1 else place(math.cos(b), math.sin(b))
        _flatten_cubic(start, place(math.cos(a) - k * math.sin(a), math.sin(a) + k * math.cos(a)),
                       place(math.cos(b) + k * math.sin(b), math.sin(b) - k * math.cos(b)), end, tol, out)
        start = end


def _svg_path_contours(d: str, tol: float):
    """Closed contours from an SVG path."""
    tokens = _SVG_TOKEN_RE.findall(d)
    contours = []
    poly = []
    cur = [0.0, 0.0]
    start = [0.0, 0.0]
    ctrl = None
    drawn = ""          # the command before this one: S and T mirror its control point
    cmd = None
    i = 0

    def take() -> float:
        nonlocal i
        if i >= len(tokens) or tokens[i][1] == "":
            raise ValueError(_SVG_SHAPE_ERROR)
        value = float(tokens[i][1])
        i += 1
        return value

    def flag() -> bool:
        """An arc's 0 or 1, which may be written against what follows: "011 5" is 0, 1, 1, 5."""
        nonlocal i
        number = tokens[i][1] if i < len(tokens) else ""
        if number[:1] not in ("0", "1"):
            raise ValueError(_SVG_INVALID_ERROR)
        if len(number) > 1:
            tokens[i] = ("", number[1:])
        else:
            i += 1
        return number[0] == "1"

    def move_to(x: float, y: float):
        cur[0], cur[1] = x, y

    while i < len(tokens):
        if len(poly) > _MAX_SVG_RAW_POINTS:
            raise ValueError(_SVG_TOO_MANY_ERROR)
        letter, number = tokens[i]
        if number != "":
            if cmd in ("Z", "z"):       # nothing to read it as, and it would be looked at for ever
                raise ValueError(_SVG_INVALID_ERROR)
            if cmd is None:
                raise ValueError(_SVG_SHAPE_ERROR)
            if cmd in "Mm":
                cmd = "l" if cmd == "m" else "L"
        else:
            cmd = letter
            i += 1
        upper = cmd.upper()
        rel = cmd.islower()
        if upper == "Z":
            if len(poly) >= 3:
                poly.append((start[0], start[1]))
                contours.append(poly)
            poly = [(start[0], start[1])]       # a line right after this starts here
            move_to(start[0], start[1])
            drawn = upper
            continue
        if upper not in "MLHVQCSTA":
            raise ValueError(_SVG_UNSUPPORTED_ERROR)
        if upper == "M":
            if len(poly) >= 3:
                contours.append(poly)
            x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            move_to(x, y)
            start = [cur[0], cur[1]]
            poly = [(cur[0], cur[1])]
        elif upper in "LVH":
            if upper == "H":
                x, y = take(), cur[1]
            elif upper == "V":
                x, y = cur[0], take()
            else:
                x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            move_to(x, y)
            poly.append((x, y))
        elif upper == "A":
            rx, ry, turn = take(), take(), take()
            large, sweep = flag(), flag()
            x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            _flatten_arc((cur[0], cur[1]), rx, ry, turn, large, sweep, (x, y), tol, poly)
            move_to(x, y)
        elif upper in "QT":
            if upper == "Q":
                x1, y1 = take(), take()
                if rel:
                    x1 += cur[0]
                    y1 += cur[1]
            elif drawn in ("Q", "T"):
                x1, y1 = 2.0 * cur[0] - ctrl[0], 2.0 * cur[1] - ctrl[1]
            else:
                x1, y1 = cur[0], cur[1]
            x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            flatten_quad((cur[0], cur[1]), (x1, y1), (x, y), tol, poly)
            move_to(x, y)
            ctrl = (x1, y1)
        else:
            if upper == "C":
                x1, y1 = take(), take()
                if rel:
                    x1 += cur[0]
                    y1 += cur[1]
            elif drawn in ("C", "S"):
                x1, y1 = 2.0 * cur[0] - ctrl[0], 2.0 * cur[1] - ctrl[1]
            else:
                x1, y1 = cur[0], cur[1]
            x2, y2, x, y = take(), take(), take(), take()
            if rel:
                x2 += cur[0]
                y2 += cur[1]
                x += cur[0]
                y += cur[1]
            _flatten_cubic((cur[0], cur[1]), (x1, y1), (x2, y2), (x, y), tol, poly)
            move_to(x, y)
            ctrl = (x2, y2)
        drawn = upper

    if len(poly) >= 3:
        contours.append(poly)
    return contours


# Not drawn, nor is anything inside them: the clip of a Figma logo is a square as big as the logo.
_SVG_SKIP_TAGS = {"title", "desc", "metadata", "defs", "style", "clippath", "mask", "pattern", "text", "tspan", "image",
                  "symbol", "marker"}
_SVG_REJECT_TAGS = {"use", "line", "polyline", "textpath", "filter", "foreignobject"}


def _svg_shape_contours(elem, tol: float):
    """Raw (unflipped, user-unit) contours of one shape element; empty for anything not solid."""
    tag = _svg_local_name(elem.tag)
    if tag in _SVG_REJECT_TAGS:
        raise ValueError(_SVG_UNSUPPORTED_ERROR)
    if tag not in ("path", "rect", "circle", "ellipse", "polygon"):
        return []
    if tag == "path":
        d = _svg_attr(elem, "d")
        if not d:
            return []
        return _svg_path_contours(d, tol)
    if tag == "rect":
        x = _svg_len(_svg_attr(elem, "x") or "0")
        y = _svg_len(_svg_attr(elem, "y") or "0")
        w = _svg_len(_svg_attr(elem, "width") or "0")
        h = _svg_len(_svg_attr(elem, "height") or "0")
        if w <= 0.0 or h <= 0.0:
            return []
        rx = _svg_len(_svg_attr(elem, "rx") or "0")
        if rx <= 0.0:
            ry = _svg_len(_svg_attr(elem, "ry") or "0")
            rx = ry
        rx = min(rx, w * 0.5, h * 0.5)
        contour = rounded_rect_contour(w, h, rx, tol)   # centred; plain corners when rx is 0
        return [shift_contour(contour, x + 0.5 * w, y + 0.5 * h)]
    if tag == "circle":
        cx = _svg_len(_svg_attr(elem, "cx") or "0")
        cy = _svg_len(_svg_attr(elem, "cy") or "0")
        r = _svg_len(_svg_attr(elem, "r") or "0")
        if r <= 0.0:
            return []
        return [circle_hole_contour(cx, cy, r, tol)]
    if tag == "ellipse":
        cx = _svg_len(_svg_attr(elem, "cx") or "0")
        cy = _svg_len(_svg_attr(elem, "cy") or "0")
        rx = _svg_len(_svg_attr(elem, "rx") or "0")
        ry = _svg_len(_svg_attr(elem, "ry") or "0")
        if rx <= 0.0 or ry <= 0.0:
            return []
        return [shift_contour(oval_contour(2.0 * rx, 2.0 * ry, tol), cx, cy)]
    points = _svg_numbers(_svg_attr(elem, "points") or "")
    if len(points) < 6:
        return []
    return [[(points[k], points[k + 1]) for k in range(0, len(points) - 1, 2)]]


def _svg_local_name(tag) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


def _svg_walk(elem, mat, tol, even_odd, out, fill_none: bool = False):
    """Collect every solid shape in the tree, applying each element's transform."""
    if _svg_local_name(elem.tag) in _SVG_SKIP_TAGS or _svg_style(elem, "display") == "none":
        return even_odd
    local_mat = mat
    transform = _svg_attr(elem, "transform")
    if transform:
        local_mat = _mat_mul(mat, _parse_svg_transform(transform))
    fill = _svg_style(elem, "fill")
    if fill and fill != "inherit":
        fill_none = fill in ("none", "transparent")
    if _svg_style(elem, "fill-rule") == "evenodd":
        even_odd = True
    if not fill_none:
        a, b, c, d, _e, _f = local_mat
        drawn_at = math.sqrt(abs(a * d - b * c)) or 1.0      # a shape drawn small and scaled up needs finer curves
        for contour in _svg_shape_contours(elem, tol / drawn_at):
            out.append([_mat_apply(local_mat, x, y) for (x, y) in contour])
        if sum(map(len, out)) > _MAX_SVG_RAW_POINTS:
            raise ValueError(_SVG_TOO_MANY_ERROR)
    for child in elem:
        even_odd = _svg_walk(child, local_mat, tol, even_odd, out, fill_none)
    return even_odd


def _svg_contours(text: str):
    """Closed contours of every solid shape in an SVG string, in user units, plus its fill rule."""
    head = text.upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in head:
        raise ValueError("This SVG uses features we cannot read. Save it as a plain SVG and try again.")
    try:
        root = _ET.fromstring(text)
    except (_ET.ParseError, UnicodeEncodeError):
        raise ValueError(_SVG_INVALID_ERROR) from None
    if _svg_local_name(root.tag) != "svg":
        raise ValueError("This does not look like an SVG logo.")
    _svg_apply_classes(root)
    view = _svg_attr(root, "viewBox")
    numbers = _svg_numbers(view) if view else []
    vb_w = abs(numbers[2]) if len(numbers) == 4 else _svg_len(_svg_attr(root, "width") or "0")
    vb_h = abs(numbers[3]) if len(numbers) == 4 else _svg_len(_svg_attr(root, "height") or "0")
    size = max(vb_w, vb_h)
    if not 0.0 < size < _MAX_SVG_REACH:      # no size written: go by what is drawn, roughly
        rough = []
        try:
            _svg_walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), math.inf, False, rough)
        except RecursionError:
            pass                              # drawing it says so
        xs, ys = [x for c in rough for x, _ in c], [y for c in rough for _, y in c]
        size = max(max(xs) - min(xs), max(ys) - min(ys)) if xs else 0.0
    tol = 0.5 * ICON_FLAT_TOL * (size if 0.0 < size < _MAX_SVG_REACH else 100.0)
    try:
        return _svg_drawn(root, tol)
    except ValueError as exc:
        if str(exc) != _SVG_TOO_MANY_ERROR:
            raise
        return _svg_drawn(root, 4.0 * tol)      # a busy logo may still fit with its curves a little coarser


def _svg_drawn(root, tol):
    contours = []
    try:
        even_odd = _svg_walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), tol, False, contours)
    except RecursionError:
        raise ValueError("This SVG has too many groups inside each other. Ungroup the logo and try again.") from None
    kept = []
    total_points = 0
    for contour in contours:
        if not all(abs(v) <= _MAX_SVG_REACH for p in contour for v in p):
            raise ValueError(_SVG_UNSUPPORTED_ERROR)
        contour = clean_polygon(contour)
        if len(contour) < 3 or abs(signed_area(contour)) < 1e-9:
            continue
        total_points += len(contour)
        kept.append(contour)
    if len(kept) > _MAX_SVG_CONTOURS or total_points > _MAX_SVG_POINTS:
        raise ValueError(_SVG_TOO_MANY_ERROR)
    return kept, even_odd


def svg_groups(raw):
    """The logo's solids in unit space (outer CCW, holes CW), ready to scale into place. Raises ValueError."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("The SVG logo is empty. Upload an SVG file with filled shapes.")
    if len(raw) > _MAX_SVG_CHARS:
        raise ValueError("This SVG logo is too large. Save it as a simpler SVG and try again.")

    contours, even_odd = _svg_contours(raw)
    if not contours:
        raise ValueError(_SVG_SHAPE_ERROR)
    # An SVG draws with y pointing down, so a screen-clockwise outline has to be flipped to stand upright.
    largest = max(contours, key=lambda c: abs(signed_area(c)))
    if signed_area(largest) > 0.0:
        contours = [[(x, -y) for (x, y) in c] for c in contours]
    groups = classify_contours_by_depth(contours) if even_odd else classify_contours(contours)
    groups = [g for g in groups if len(g[0]) >= 3]
    if not groups:
        raise ValueError(_SVG_SHAPE_ERROR)
    return fit_groups_unit(merge_groups(groups))
