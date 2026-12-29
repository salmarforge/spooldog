"""Icons for pet tags: bone, fish, cat, dog, crown, bow, moon and lightning."""
import math
from functools import lru_cache

import numpy as np

import nameplate as npl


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
        loop = _tidy(_simplify(npl._clean_polygon(loop), 0.03))
        if len(loop) >= 3 and abs(npl._signed_area(loop)) > least_area:
            loops.append(loop)
    return sorted(loops, key=lambda c: -abs(npl._signed_area(c)))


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
    return npl._classify_contours_by_depth(loops)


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
    wound = [c if (npl._signed_area(c) > 0) == solid else c[::-1]
             for contours, solid in ((solids, True), (holes, False)) for c in contours]
    return npl._fit_groups_unit(_merge([[(3 * x, 3 * y) for x, y in c] for c in wound]))
