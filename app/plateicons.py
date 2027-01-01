"""The built-in icons of the tag maker: drawn outlines in ICONS, and in SHAPES the ones whose parts overlap, which
`groups` joins when first asked for."""
import math
from functools import lru_cache

import numpy as np

from plategeom import (
    ICON_FLAT_TOL, circle_hole_contour, classify_contours_by_depth, clean_polygon, fit_groups_unit, merge_groups,
    orient_group, oval_contour, shift_contour, signed_area,
)


# ---------------------------------------------------------------- Parts that overlap, joined

def _simplify(pts, tol: float):
    """Douglas-Peucker on a closed contour."""
    if len(pts) < 8:
        return pts
    p = np.asarray(pts + [pts[0]], dtype=np.float64)
    keep = np.zeros(len(p), dtype=bool)
    mid = int(np.argmax(np.sum((p - p[0]) ** 2, axis=1)))
    keep[[0, mid, len(p) - 1]] = True
    stack = [(0, mid), (mid, len(p) - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        d = p[j] - p[i]
        seg = p[i + 1:j] - p[i]
        length = math.hypot(*d) or 1.0
        dist = np.abs(seg[:, 0] * d[1] - seg[:, 1] * d[0]) / length
        k = int(np.argmax(dist))
        if dist[k] > tol:
            keep[i + 1 + k] = True
            stack += [(i, i + 1 + k), (i + 1 + k, j)]
    return [(float(x), float(y)) for x, y in p[:-1][keep[:-1]]]


def _tidy(contour, least: float = 0.15):
    """Without points closer together than `least`: an inset would fold such a short edge over."""
    out = [contour[0]]
    for pt in contour[1:]:
        if math.dist(pt, out[-1]) >= least:
            out.append(pt)
    if math.dist(out[0], out[-1]) < least:
        out.pop()
    return out


def _level_contours(v, xs, ys, level: float, least_area: float = 1.0):
    """Marching squares: the closed contours of v == level, counter-clockwise round the part below it."""
    f = v - level
    f[f == 0.0] = 1e-9
    f[0, :] = f[-1, :] = f[:, 0] = f[:, -1] = 1.0
    inside = f < 0
    nxt, where = {}, {}
    code = inside[:-1, :-1] * 1 + inside[:-1, 1:] * 2 + inside[1:, 1:] * 4 + inside[1:, :-1] * 8
    for j, i in zip(*np.nonzero((code > 0) & (code < 15))):
        corners = ((j, i), (j, i + 1), (j + 1, i + 1), (j + 1, i))
        exits, entries = [], []
        for k in range(4):   # walking the cell counter-clockwise
            p, q = corners[k], corners[(k + 1) % 4]
            if inside[p] == inside[q]:
                continue
            key = (min(p, q), max(p, q))
            if key not in where:
                t = f[p] / (f[p] - f[q])
                where[key] = (float(xs[p[1]] + t * (xs[q[1]] - xs[p[1]])), float(ys[p[0]] + t * (ys[q[0]] - ys[p[0]])))
            (exits if inside[p] else entries).append((k, key))
        for k, key in exits:
            # the contour runs from where the walk leaves the inside to where it next comes back
            nxt[key] = min(entries, key=lambda e: (e[0] - k) % 4)[1]
    loops = []
    while nxt:
        start, key = nxt.popitem()
        loop = [where[start]]
        while key != start:
            loop.append(where[key])
            key = nxt.pop(key)
        loop = _tidy(_simplify(clean_polygon(loop), 0.03))
        if len(loop) >= 3 and abs(signed_area(loop)) > least_area:
            loops.append(loop)
    return sorted(loops, key=lambda c: -abs(signed_area(c)))


def _merge(contours, grow: float = 0.0):
    """The contours (nonzero filled) as clean groups without overlaps, swelled by `grow`."""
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
    loops = _level_contours(field, xs, ys, grow, least_area=0.1)
    return classify_contours_by_depth(loops)


# ---------------------------------------------------------------- The pictures

def _oval(cx, cy, rx, ry, n=32):
    return [(cx + rx * math.cos(2 * math.pi * k / n), cy + ry * math.sin(2 * math.pi * k / n)) for k in range(n)]


def _poly(*pts):
    return [(float(x), float(y)) for x, y in pts]


def _bone():
    knob = [(x * 3.2, y * 1.7) for x in (-1, 1) for y in (-1, 1)]
    shaft = _poly((-3.4, -1.3), (3.4, -1.3), (3.4, 1.3), (-3.4, 1.3))
    return [shaft] + [_oval(x, y, 2.0, 2.0) for x, y in knob], []


def _fish():
    body = _oval(1.0, 0.0, 4.2, 2.6)
    tail = _poly((-2.6, 0.0), (-5.6, 2.6), (-5.0, 0.0), (-5.6, -2.6))
    return [body, tail], [_oval(3.0, 0.6, 0.6, 0.6)]


def _cat():
    head = _oval(0.0, -0.6, 4.6, 3.8)
    ears = [_poly((s * 4.4, 0.0), (s * 4.2, 5.0), (s * 1.0, 2.6)) for s in (-1, 1)]
    return [head] + ears, [_oval(-1.7, -0.2, 0.7, 0.9), _oval(1.7, -0.2, 0.7, 0.9),
                           _poly((-0.7, -1.6), (0.7, -1.6), (0.0, -2.4))]


def _dog():
    head = _oval(0.0, 0.0, 3.4, 3.8)
    ears = [_oval(s * 3.7, 0.6, 1.5, 3.0) for s in (-1, 1)]
    return [head] + ears, [_oval(-1.3, 0.8, 0.6, 0.7), _oval(1.3, 0.8, 0.6, 0.7), _oval(0.0, -1.3, 1.0, 0.7)]


def _crown():
    return [_poly((-5, -3), (5, -3), (5.4, 3), (2.6, 0.4), (0, 3.8), (-2.6, 0.4), (-5.4, 3))], []


def _bow():
    sides = [_poly((0, 0.4), (s * 5, 3.0), (s * 5, -3.0), (0, -0.4)) for s in (-1, 1)]
    return sides + [_oval(0.0, 0.0, 1.4, 1.4)], []


def _moon():
    outer = [(4.5 * math.cos(a), 4.5 * math.sin(a)) for a in (math.radians(60 + 240 * k / 40) for k in range(41))]
    (x0, y0), (x1, y1) = outer[0], outer[-1]
    mid = 0.5 * (x0 + x1) - 2.4     # the inner edge bulges left of the line between the two tips
    inner = [((1 - t) ** 2 * x1 + 2 * t * (1 - t) * (2 * mid - 0.5 * (x0 + x1)) + t * t * x0,
              (1 - t) * y1 + t * y0) for t in (k / 24 for k in range(1, 24))]
    return [outer + inner], []


def _lightning():
    return [_poly((0.6, 5), (-3, -0.6), (-0.4, -0.6), (-1.4, -5), (3, 1.0), (0.4, 1.0), (2.2, 5))], []


def _waves():
    """What an NFC tag sends: a dot and two arcs."""
    def arc(r, thick=1.4):
        angles = [math.radians(-50 + 100 * k / 20) for k in range(21)]
        return ([((r + thick) * math.cos(a), (r + thick) * math.sin(a)) for a in angles]
                + [(r * math.cos(a), r * math.sin(a)) for a in reversed(angles)])
    return [_oval(0.8, 0.0, 1.1, 1.1), arc(2.9), arc(5.6)], []


SHAPES = {"waves": _waves, "bone": _bone, "fish": _fish, "cat": _cat, "dog": _dog, "crown": _crown, "bow": _bow,
          "moon": _moon, "lightning": _lightning}


@lru_cache(maxsize=len(SHAPES))
def groups(name: str):
    """One icon as clean solids, its overlapping parts made one."""
    solids, holes = SHAPES[name]()
    wound = [c if (signed_area(c) > 0) == solid else c[::-1]
             for contours, solid in ((solids, True), (holes, False)) for c in contours]
    return fit_groups_unit(_merge([[(3 * x, 3 * y) for x, y in c] for c in wound]))


# ---------------------------------------------------------------- The drawn icons, and the picker's names and pictures

ICON_LABELS = {
    "waves": "NFC waves",
    "star": "Star",
    "heart": "Heart",
    "paw": "Paw print",
    "wrench": "Wrench",
    "gear": "Gear",
    "home": "House",
    "smile": "Smiley",
    "trophy": "Trophy",
}


def _icon_star():
    pts = []
    for k in range(5):
        a_out = math.pi / 2.0 + k * (2.0 * math.pi / 5.0)
        a_in = a_out + math.pi / 5.0
        pts.append((0.5 * math.cos(a_out), 0.5 * math.sin(a_out)))
        pts.append((0.21 * math.cos(a_in), 0.21 * math.sin(a_in)))
    return [orient_group(pts, [])]


def _icon_heart():
    pts = []
    steps = 96
    for i in range(steps):
        t = 2.0 * math.pi * i / steps
        pts.append((
            16.0 * math.sin(t) ** 3,
            13.0 * math.cos(t) - 5.0 * math.cos(2.0 * t) - 2.0 * math.cos(3.0 * t) - math.cos(4.0 * t),
        ))
    return [orient_group(pts, [])]


def _icon_paw():
    pad = shift_contour(oval_contour(0.64, 0.50, ICON_FLAT_TOL), 0.0, -0.22)
    toes = [
        shift_contour(circle_hole_contour(0.0, 0.0, 0.130, ICON_FLAT_TOL), -0.38, 0.19),
        shift_contour(circle_hole_contour(0.0, 0.0, 0.135, ICON_FLAT_TOL), -0.16, 0.37),
        shift_contour(circle_hole_contour(0.0, 0.0, 0.135, ICON_FLAT_TOL), 0.16, 0.37),
        shift_contour(circle_hole_contour(0.0, 0.0, 0.130, ICON_FLAT_TOL), 0.38, 0.19),
    ]
    return [orient_group(c, []) for c in [pad] + toes]


def _icon_wrench():
    outer = [
        (-0.09, -0.50), (0.09, -0.50), (0.09, 0.052), (0.12, 0.052), (0.24, 0.26),
        (0.12, 0.468), (-0.12, 0.468), (-0.24, 0.26), (-0.12, 0.052), (-0.09, 0.052),
    ]
    hole = circle_hole_contour(0.0, 0.26, 0.115, ICON_FLAT_TOL)
    return [orient_group(outer, [hole])]


def _icon_gear():
    pts = []
    for k in range(8):
        base = k * (math.pi / 4.0)
        for r, a in ((0.36, base - 0.24), (0.50, base - 0.145), (0.50, base + 0.145), (0.36, base + 0.24)):
            pts.append((r * math.cos(a), r * math.sin(a)))
    hole = circle_hole_contour(0.0, 0.0, 0.17, ICON_FLAT_TOL)
    return [orient_group(pts, [hole])]


def _icon_home():
    outer = [
        (-0.34, -0.50), (-0.34, 0.02), (-0.50, 0.02), (0.0, 0.50),
        (0.50, 0.02), (0.34, 0.02), (0.34, -0.50),
    ]
    return [orient_group(outer, [])]


def _icon_smile():
    mouth = []
    for i in range(13):
        a = math.pi + (math.pi * i / 12.0)
        mouth.append((0.36 * math.cos(a), 0.10 + 0.36 * math.sin(a)))
    for i in range(13):
        a = 2.0 * math.pi - (math.pi * i / 12.0)
        mouth.append((0.24 * math.cos(a), 0.10 + 0.24 * math.sin(a)))
    eyes = [
        circle_hole_contour(-0.19, 0.16, 0.085, ICON_FLAT_TOL),
        circle_hole_contour(0.19, 0.16, 0.085, ICON_FLAT_TOL),
    ]
    return [orient_group(circle_hole_contour(0.0, 0.0, 0.50, ICON_FLAT_TOL), [mouth] + eyes)]


def _icon_trophy():
    outer = [
        (-0.40, 0.50), (0.40, 0.50), (0.30, 0.05), (0.10, -0.10), (0.05, -0.13), (0.07, -0.32),
        (0.30, -0.35), (0.30, -0.50), (-0.30, -0.50), (-0.30, -0.35), (-0.07, -0.32),
        (-0.05, -0.13), (-0.10, -0.10), (-0.30, 0.05),
    ]
    return [orient_group(outer, [])]


ICONS = {
    name: fit_groups_unit(merge_groups(builder()))
    for name, builder in (
        ("star", _icon_star),
        ("heart", _icon_heart),
        ("paw", _icon_paw),
        ("wrench", _icon_wrench),
        ("gear", _icon_gear),
        ("home", _icon_home),
        ("smile", _icon_smile),
        ("trophy", _icon_trophy),
    )
}


def icon_preview_svg(groups) -> str:
    """Small 24×24 SVG preview for an icon group list (holes stay holes under even-odd fill)."""
    contours = [c for outer, holes in groups for c in [outer] + list(holes)]
    pts = [(x, y) for c in contours for (x, y) in c]
    if not pts:
        return ""
    xs = [x for x, _ in pts]
    ys = [y for _, y in pts]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    w = max_x - min_x
    h = max_y - min_y
    if w <= 0.0 or h <= 0.0:
        return ""
    scale = 20.0 / max(w, h)
    cx = 12.0 - 0.5 * (min_x + max_x) * scale
    cy = 12.0 + 0.5 * (min_y + max_y) * scale
    parts = []
    for c in contours:
        points = [f"{x * scale + cx:.2f},{-y * scale + cy:.2f}" for (x, y) in c]
        parts.append("M" + "L".join(points) + "Z")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" aria-hidden="true">'
        f'<path fill-rule="evenodd" d="{"".join(parts)}" /></svg>'
    )
