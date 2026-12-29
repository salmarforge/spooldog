"""Shaped plates and pet tags: outlines, the ring hole, the raised border and the soft outer edge.

The plain rounded and oval nameplates stay in nameplate.build(); it hands over to build() here when a spec
asks for another shape, a fixed size, a placed ring hole, a border or a rounded edge.
"""
import functools
import itertools
import math

import numpy as np

import nameplate as npl
import plateback
import plateletters

SHAPES = ("rounded", "oval", "pill", "circle", "rect", "bone", "paw", "heart", "fish", "cat", "letters")
RING_POSITIONS = ("none", "left", "top", "corners", "sides")
_EDGES = ("square", "round", "bevel")
_MIN_WALL_MM = 3.0
_MIN_LETTER_MM = 4.0
_SOFT_R_MM = 1.2          # no corner of a drawn shape is sharper than this
_HOLE_TEXT_GAP_MM = 1.5
_GRID = 140               # field cells along the longer side

# Width over height to try when the plate fits itself to the text or to one fixed side.
_ASPECTS = {
    "rounded": (1.0, 1.4, 1.9, 2.5, 3.2, 4.0, 5.0, 6.5),
    "oval": (1.2, 1.6, 2.1, 2.7, 3.4, 4.2, 5.5),
    "pill": (1.6, 2.1, 2.7, 3.4, 4.2, 5.2, 6.5),
    "rect": (1.0, 1.4, 1.9, 2.5, 3.2, 4.0, 5.0, 6.5),
    "circle": (1.0,),
    "bone": (1.8, 2.2, 2.7, 3.3, 4.0),
    "paw": (1.0, 1.15, 1.3),
    "heart": (1.05, 1.2, 1.35),
    "fish": (1.5, 1.8, 2.2, 2.7, 3.2),
    "cat": (1.1, 1.3, 1.5),
}
# Where the name sits best, as a share of the height above the middle.
_ANCHOR_Y = {"paw": -0.2, "heart": 0.08, "cat": -0.1}


# ---------------------------------------------------------------- Spec

def wanted(spec: dict) -> bool:
    shape = str(spec.get("shape") or "rounded").strip().lower()
    return shape not in ("rounded", "oval") or any(spec.get(k) for k in ("size", "border")) \
        or str(spec.get("edge") or "square") != "square" or not _plain_ring(spec)


def _plain_ring(spec: dict) -> bool:
    """A ring hole the plain keyring layout already makes: on the left, as `hole` says, with a safe wall."""
    ring, hole = spec.get("ring"), spec.get("hole")
    if not ring:
        return True
    return isinstance(ring, dict) and isinstance(hole, dict) and ring.get("pos", "left") == "left" \
        and ring.get("d_mm") == hole.get("d_mm") and ring.get("edge_mm") == hole.get("wall_mm") \
        and isinstance(hole.get("wall_mm"), (int, float)) and hole["wall_mm"] >= _MIN_WALL_MM


def _num(obj, key, default, lo, hi, label):
    raw = obj.get(key)
    if raw in (None, ""):
        return default, None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default, f"{label} must be a number."
    if not math.isfinite(val) or val < lo or val > hi:
        return default, f"{label} must be between {lo:g} and {hi:g} mm."
    return val, None


def normalize(spec: dict):
    """The new spec fields, validated: ({only the ones that are set}, error)."""
    out = {}
    size = spec.get("size")
    if size:
        if not isinstance(size, dict):
            return None, "Size must be an object."
        clean = {}
        for key, label in (("w_mm", "Plate width"), ("h_mm", "Plate height")):
            val, err = _num(size, key, None, 8.0, 300.0, label)
            if err:
                return None, err
            if val is not None:
                clean[key] = val
        if clean:
            out["size"] = clean
    ring = spec.get("ring")
    if ring:
        if not isinstance(ring, dict):
            return None, "Ring hole must be an object."
        pos = str(ring.get("pos") or "left")
        if pos not in RING_POSITIONS:
            return None, "Unknown ring hole position."
        d, err = _num(ring, "d_mm", 5.0, 2.0, 15.0, "Ring hole diameter")
        if err:
            return None, err
        edge, err = _num(ring, "edge_mm", _MIN_WALL_MM, 1.0, 20.0, "Material round the ring hole")
        if err:
            return None, err
        out["ring"] = {"pos": pos, "d_mm": d, "edge_mm": edge}
    border = spec.get("border")
    if border:
        if not isinstance(border, dict):
            return None, "Border must be an object."
        w, err = _num(border, "w_mm", 1.2, 0.8, 5.0, "Border width")
        if err:
            return None, err
        h, err = _num(border, "h_mm", 1.0, 0.4, 3.0, "Border height")
        if err:
            return None, err
        colour = str(border.get("colour") or "text")
        if colour not in ("plate", "text"):
            return None, "Border colour is the plate's or the letters'."
        out["border"] = {"w_mm": w, "h_mm": h, "colour": colour}
    edge = str(spec.get("edge") or "square")
    if edge not in _EDGES:
        return None, "Unknown outer edge; use square, round or bevel."
    if edge != "square":
        out["edge"] = edge
    return out, None


# ---------------------------------------------------------------- Fields and contours

def _segments(contours):
    a = np.concatenate([np.asarray(c, dtype=np.float64) for c in contours])
    b = np.concatenate([np.roll(np.asarray(c, dtype=np.float64), -1, axis=0) for c in contours])
    return a, b


def _signed_field(contours, xs, ys):
    """Distance from each grid point to the contours, negative inside (even-odd)."""
    a, b = _segments(contours)
    gx, gy = np.meshgrid(xs, ys)
    px, py = gx.ravel(), gy.ravel()
    best = np.full(px.size, np.inf)
    inside = np.zeros(px.size, dtype=bool)
    step = max(1, min(128, 2_000_000 // px.size))     # bounds the memory a large grid takes
    for i in range(0, len(a), step):
        ax, ay = a[i:i + step, 0], a[i:i + step, 1]
        bx, by = b[i:i + step, 0], b[i:i + step, 1]
        dx, dy = bx - ax, by - ay
        rx, ry = px[:, None] - ax, py[:, None] - ay
        t = np.clip((rx * dx + ry * dy) / np.maximum(dx * dx + dy * dy, 1e-18), 0.0, 1.0)
        best = np.minimum(best, np.min((rx - t * dx) ** 2 + (ry - t * dy) ** 2, axis=1))
        crosses = (ay > py[:, None]) != (by > py[:, None])
        at = ax + ry * dx / np.where(dy == 0.0, 1.0, dy)
        inside ^= (np.sum(crosses & (px[:, None] < at), axis=1) % 2).astype(bool)
    dist = np.sqrt(best)
    return np.where(inside, -dist, dist).reshape(len(ys), len(xs))


class _Field:
    def __init__(self, contours, pad: float = 1.0, fine: float = math.inf):
        pts = np.concatenate([np.asarray(c, dtype=np.float64) for c in contours])
        lo, hi = pts.min(axis=0) - pad, pts.max(axis=0) + pad
        longest = float(max(hi - lo))
        self.step = min(longest / _GRID, max(fine, longest / 600))
        self.xs = np.arange(lo[0], hi[0] + self.step, self.step) + self.step * 0.013
        self.ys = np.arange(lo[1], hi[1] + self.step, self.step) + self.step * 0.017
        self.v = _signed_field(contours, self.xs, self.ys)

    def at(self, x, y):
        """Bilinear lookup; anything off the grid counts as far outside."""
        fx = (np.asarray(x) - self.xs[0]) / self.step
        fy = (np.asarray(y) - self.ys[0]) / self.step
        off = (fx < 0) | (fy < 0) | (fx > len(self.xs) - 1) | (fy > len(self.ys) - 1)
        ix = np.clip(fx.astype(int), 0, len(self.xs) - 2)
        iy = np.clip(fy.astype(int), 0, len(self.ys) - 2)
        tx, ty = np.clip(fx - ix, 0, 1), np.clip(fy - iy, 0, 1)
        low = self.v[iy, ix] * (1 - tx) + self.v[iy, ix + 1] * tx
        high = self.v[iy + 1, ix] * (1 - tx) + self.v[iy + 1, ix + 1] * tx
        return np.where(off, 1e9, low * (1 - ty) + high * ty)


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


def _soften(contour, r: float = _SOFT_R_MM, whole: bool = False):
    """Round every outward corner to at least radius r, so nothing sharp sits against a neck.

    Necks thinner than 2r break; with `whole`, that returns None instead of keeping the biggest piece."""
    fine = 0.5 if whole else math.inf   # a long name needs more than _GRID cells to keep its necks
    field = _Field([contour], pad=r + 1.0, fine=fine)
    core = _level_contours(field.v.copy(), field.xs, field.ys, -r)
    if not core:
        return None if whole else contour
    if whole and sum(npl._signed_area(c) > 0 for c in core) > 1:
        return None
    grown = _Field(core[:1], pad=r + 1.0, fine=fine)
    out = _level_contours(grown.v, grown.xs, grown.ys, r)
    return out[0] if out else contour


# ---------------------------------------------------------------- Shapes

def _ellipse(cx, cy, rx, ry, n=64):
    return [(cx + rx * math.cos(2 * math.pi * k / n), cy + ry * math.sin(2 * math.pi * k / n)) for k in range(n)]


@functools.lru_cache(maxsize=None)
def _unit_shape(name: str):
    """A drawn shape as one contour filling the square -0.5..0.5, stretched to size afterwards."""
    if name == "heart":
        parts = [[(16 * math.sin(t) ** 3, 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
                  for t in (-2 * math.pi * k / 160 for k in range(160))]]
    elif name == "bone":
        parts = [[(-70, -33), (70, -33), (70, 33), (-70, 33)]]
        parts += [_ellipse(x, y, 30, 30) for x in (-72, 72) for y in (-25, 25)]
    elif name == "paw":
        parts = [_ellipse(0, -16, 48, 38)]
        parts += [_ellipse(x, y, 17, 21) for x, y in ((-44, 17), (-16, 33), (16, 33), (44, 17))]
    elif name == "fish":
        parts = [_ellipse(14, 0, 66, 40), [(-30, 0), (-80, 36), (-72, 0), (-80, -36)]]
    elif name == "cat":
        parts = [_ellipse(0, -6, 60, 44), [(-58, 0), (-50, 58), (-12, 34)], [(58, 0), (12, 34), (50, 58)]]
    else:
        raise ValueError(name)
    pts = np.concatenate([np.asarray(p, dtype=np.float64) for p in parts])
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    xs = np.linspace(lo[0] - 4.0, hi[0] + 4.0, 260)
    ys = np.linspace(lo[1] - 4.0, hi[1] + 4.0, 260)
    union = np.minimum.reduce([_signed_field([p], xs, ys) for p in parts])
    loop = np.asarray(_level_contours(union, xs, ys, 0.0)[0])
    lo, hi = loop.min(axis=0), loop.max(axis=0)
    return [(float(x), float(y)) for x, y in (loop - 0.5 * (lo + hi)) / (hi - lo)]


def _tidy(contour, least: float = 0.15):
    """Without points closer together than `least`: an inset would fold such a short edge over."""
    out = [contour[0]]
    for pt in contour[1:]:
        if math.dist(pt, out[-1]) >= least:
            out.append(pt)
    if math.dist(out[0], out[-1]) < least:
        out.pop()
    return out


def outline(shape: str, w: float, h: float, corner_mm: float = 3.0, edge_mm: float = 0.0, soft: bool = True):
    """The plate's outer contour, centred on the origin."""
    if shape == "oval":
        return npl._oval_contour(w, h)
    if shape == "circle":
        return npl._oval_contour(min(w, h), min(w, h))
    if shape in ("rounded", "rect", "pill"):
        r = 0.5 * min(w, h) if shape == "pill" else corner_mm if shape == "rounded" else 0.0
        if 0.0 < r < edge_mm + 0.3:
            r = edge_mm + 0.3
        return _tidy(npl._rounded_rect_contour(w, h, r))
    pts = [(x * w, y * h) for x, y in _unit_shape(shape)]
    return _soften(pts) if soft else pts


# ---------------------------------------------------------------- Ring hole

def _ring_centres(field, pos: str, w: float, h: float, clear: float):
    """Where the hole centres go: the first point in from the edge that has `clear` mm all round, or None."""
    rays = {
        "left": [((-w / 2, 0.0), (1.0, 0.0), w / 2)],
        "top": [((0.0, h / 2), (0.0, -1.0), h / 2)],
        "sides": [((-w / 2, 0.0), (1.0, 0.0), w / 2), ((w / 2, 0.0), (-1.0, 0.0), w / 2)],
        "corners": [((-w / 2, h / 2), (0.7071, -0.7071), 0.7 * min(w, h)),
                    ((w / 2, h / 2), (-0.7071, -0.7071), 0.7 * min(w, h))],
        "none": [],
    }[pos]
    centres = []
    for (x, y), (dx, dy), length in rays:
        t = np.arange(0.0, length + 0.1, 0.1)
        ok = np.nonzero(field.at(x + dx * t, y + dy * t) <= -clear)[0]
        if not len(ok):
            return None
        centres.append((float(x + dx * t[ok[0]]), float(y + dy * t[ok[0]])))
    return centres


# ---------------------------------------------------------------- Solid with a soft edge

def _profile(edge: str, e: float, z0: float, z1: float, bottom: bool, top: bool):
    """[(z, inset)] up the outer wall."""
    if edge == "square" or e <= 0.0:
        return [(z0, 0.0), (z1, 0.0)]
    if edge == "bevel":
        steps = [(0.0, e), (e, 0.0)]
    else:
        steps = [(e * (1 - math.cos(a)), e * (1 - math.sin(a))) for a in (math.pi / 2 * k / 4 for k in range(5))]
    rings = [(z0 + dz, inset) for dz, inset in steps] if bottom else [(z0, 0.0)]
    rings += [(z1 - dz, inset) for dz, inset in reversed(steps)] if top else [(z1, 0.0)]
    return rings


def _clip(rings, a: float, b: float):
    zs, insets = [z for z, _ in rings], [i for _, i in rings]
    mid = [(z, i) for z, i in rings if a + 1e-6 < z < b - 1e-6]
    return [(a, float(np.interp(a, zs, insets)))] + mid + [(b, float(np.interp(b, zs, insets)))]


def _inset(contour, d: float):
    """_offset_contour without dropping points, so rings at different insets pair up vertex for vertex."""
    if d <= 0.0:
        return contour
    p = np.asarray(contour, dtype=np.float64)
    e1 = p - np.roll(p, 1, axis=0)
    e2 = np.roll(p, -1, axis=0) - p
    n1 = np.stack([e1[:, 1], -e1[:, 0]], axis=1) / np.linalg.norm(e1, axis=1)[:, None]
    n2 = np.stack([e2[:, 1], -e2[:, 0]], axis=1) / np.linalg.norm(e2, axis=1)[:, None]
    bis = n1 + n2
    m2 = np.maximum(np.sum(bis * bis, axis=1), 1.0)     # no miter longer than twice the inset
    return [(float(x), float(y)) for x, y in p - bis * (2.0 * d / m2)[:, None]]


def _cross(o, a, b):
    """Turn of o->a->b, for arrays of points or single ones."""
    return (a[..., 0] - o[..., 0]) * (b[..., 1] - o[..., 1]) - (a[..., 1] - o[..., 1]) * (b[..., 0] - o[..., 0])


def _sees(pts, poly, i, to) -> bool:
    """True when the segment from poly[i] to the point leaves into the inside of the face."""
    before, here, after = pts[poly[i - 1]], pts[poly[i]], pts[poly[(i + 1) % len(poly)]]
    left_in, left_out = _cross(before, here, to) > 0, _cross(here, after, to) > 0
    return bool(left_in and left_out) if _cross(before, here, after) >= 0 else bool(left_in or left_out)


def _cap(level, holes):
    """_triangles(), trying other bridges when the shortest ones leave a face that will not clip."""
    for skip in (0, 4, 15, 40, 90):
        found = _triangles(level, holes, skip)
        if found is not None:
            return found
    raise ValueError("This plate could not be drawn. Change the size or the shape a little.")


def _triangles(level, holes, skip: int):
    """Triangles of a flat face with holes: (triangles, [vertex indices of each contour]).

    Each hole is joined to the outline by its shortest clear bridge, then ears are clipped.
    nameplate's own triangulator trips on some of the drawn outlines, which this one is checked against.
    """
    loops = [level, *holes]
    pts = np.asarray([p for loop in loops for p in loop], dtype=np.float64)
    starts = np.cumsum([0] + [len(loop) for loop in loops])
    contours = [list(range(starts[k], starts[k + 1])) for k in range(len(loops))]
    poly = list(contours[0])
    waiting = sorted(contours[1:], key=lambda c: -pts[c, 0].max())
    while waiting:
        hole = waiting.pop(0)
        edges = [(c[i], c[(i + 1) % len(c)]) for c in [poly, hole, *waiting] for i in range(len(c))]
        a, b = pts[[e[0] for e in edges]], pts[[e[1] for e in edges]]
        gap = np.sum((pts[poly][:, None, :] - pts[hole][None, :, :]) ** 2, axis=2)
        passed = 0
        for flat in np.argsort(gap, axis=None):
            i, j = divmod(int(flat), len(hole))
            p, q = pts[poly[i]], pts[hole[j]]
            crossing = (_cross(a, b, p) * _cross(a, b, q) < 0) & (_cross(p, q, a) * _cross(p, q, b) < 0)
            if not crossing.any() and _sees(pts, poly, i, q) and _sees(pts, hole, j, p):
                passed += 1
                if passed <= skip:
                    continue
                poly = poly[:i + 1] + hole[j:] + hole[:j + 1] + poly[i:]
                break
        else:
            return None

    tris = []
    while len(poly) > 3:
        ring = pts[poly]
        prev, nxt = np.roll(ring, 1, axis=0), np.roll(ring, -1, axis=0)
        turn = _cross(prev, ring, nxt)
        for i in np.argsort(-turn / (np.sum((nxt - prev) ** 2, axis=1) + 1e-12)):
            if turn[i] <= 1e-10:
                continue
            u, v, w = prev[i], ring[i], nxt[i]
            inside = (_cross(u, v, ring) >= -1e-10) & (_cross(v, w, ring) >= -1e-10) & (_cross(w, u, ring) >= -1e-10)
            for corner in (u, v, w):
                inside &= np.any(ring != corner, axis=1)
            if not inside.any():
                break
        else:
            i = int(np.argmin(np.abs(turn)))    # only flat corners are left to take
        n = len(poly)
        tris.append((poly[i - 1], poly[i], poly[(i + 1) % n]))
        poly.pop(int(i))
    tris.append(tuple(poly))

    want = abs(npl._signed_area(level)) - sum(abs(npl._signed_area(h)) for h in holes)
    corners = pts[np.asarray(tris)]
    if abs(float(np.abs(_cross(corners[:, 0], corners[:, 1], corners[:, 2])).sum()) / 2 - want) > 0.002 * want + 0.05:
        return None
    return tris, contours


def _loft(outer, rings, holes):
    """A closed body: outer wall following rings [(z, inset)], vertical holes, flat bottom and top."""
    levels = [_inset(outer, inset) for _, inset in rings]
    n = len(outer)
    verts, tris = [], []

    def add(pts, z):
        start = len(verts)
        verts.extend((x, y, z) for x, y in pts)
        return start

    def wall(low, high, m):
        for i in range(m):
            j = (i + 1) % m
            tris.append((high + i, low + i, low + j))
            tris.append((high + i, low + j, high + j))

    ring_at = [add(levels[k], z) for k, (z, _) in enumerate(rings)]
    for low, high in zip(ring_at, ring_at[1:]):
        wall(low, high, n)
    hole_at = []
    for hole in holes:
        low, high = add(hole, rings[0][0]), add(hole, rings[-1][0])
        wall(low, high, len(hole))
        hole_at.append((low, high))

    for end, level, z_flip in ((0, levels[0], True), (1, levels[-1], False)):
        cap, contours = _cap(level, holes)
        ids = []
        for c, contour in enumerate(contours):
            base = (ring_at[-end] if c == 0 else hole_at[c - 1][end])
            ids.extend(range(base, base + len(contour)))
        for a, b, c in cap:
            tris.append((ids[a], ids[c], ids[b]) if z_flip else (ids[a], ids[b], ids[c]))
    return np.array(verts, dtype=np.float32), np.array(tris, dtype=np.int32)


def _body(outer, holes, recesses, rings, back_at_top: bool):
    """The plate with recesses opened on its back, built in bands between their depths."""
    z0, z1 = rings[0][0], rings[-1][0]
    span = z1 - z0
    depths = sorted({0.0, span} | {min(float(d), span) for _, d in recesses})
    body = None
    for a, b in zip(depths, depths[1:]):
        here = list(holes) + [c for c, d in recesses if min(float(d), span) >= b - 1e-9]
        lo, hi = (z1 - b, z1 - a) if back_at_top else (z0 + a, z0 + b)
        slab = _loft(outer, _clip(rings, lo, hi), here)
        body = slab if body is None else npl._join_meshes(body, slab)
    return body


# ---------------------------------------------------------------- Fitting

def _sample(groups, step: float = 0.7):
    """Points along the outside of every letter, close enough that no edge slips past a notch."""
    out = []
    for outer, _ in groups:
        for (ax, ay), (bx, by) in zip(outer, outer[1:] + outer[:1]):
            n = max(1, int(math.ceil(math.hypot(bx - ax, by - ay) / step)))
            out.extend((ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(n))
    return np.asarray(out, dtype=np.float64)


def _offsets(shape: str, w: float, h: float):
    ay = _ANCHOR_Y.get(shape, 0.0) * h
    grid = [(dx * w, dy * h) for dx in np.linspace(-0.2, 0.2, 17) for dy in np.linspace(-0.32, 0.32, 27)]
    grid.append((0.0, ay))
    return sorted(grid, key=lambda o: abs(o[0]) + 1.5 * abs(o[1] - ay))


class _Job:
    """What has to go on the plate, and the test whether an outline of a given size takes it."""

    def __init__(self, shape, points, pad, corner_mm, edge_mm, ring, hole_wall, qr_dim, pocket_blocks):
        self.shape, self.points, self.pad = shape, points, pad
        self.corner_mm, self.edge_mm = corner_mm, edge_mm
        self.ring, self.hole_wall = ring, hole_wall
        self.qr_dim, self.pocket_blocks = qr_dim, pocket_blocks
        self.face_down = False

    def place(self, outer, w, h, k):
        """{text offset, holes, code square, pockets} for letters scaled by k, or None."""
        field = _Field([outer])
        r = self.ring["d_mm"] / 2 if self.ring else 0.0
        centres = []
        if self.ring and self.ring["pos"] != "none":
            centres = _ring_centres(field, self.ring["pos"], w, h, r + self.hole_wall)
            if centres is None:
                return None
        pts = self.points * k
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        if np.any(hi - lo > (w, h)):
            return None
        # a few letter points against every offset at once: most offsets fail on those
        offs = np.asarray(_offsets(self.shape, w, h))
        few = pts[::max(1, len(pts) // 48)]
        near = field.at(few[None, :, 0] + offs[:, None, 0], few[None, :, 1] + offs[:, None, 1])
        for dx, dy in offs[np.all(near <= -self.pad, axis=1)].tolist():
            x, y = pts[:, 0] + dx, pts[:, 1] + dy
            if np.any(field.at(x, y) > -self.pad):
                continue
            if any(np.min(np.hypot(x - cx, y - cy)) < r + _HOLE_TEXT_GAP_MM for cx, cy in centres):
                continue
            found = self._back(outer, field, w, h, centres, r, (x, y))
            if found is not None:
                return {"offset": (dx, dy), "centres": centres, "field": field, **found}
        return None

    def _back(self, outer, field, w, h, centres, r, text):
        """The QR code and the pockets, in the coordinates the plate is built in."""
        sign = -1.0 if self.face_down else 1.0
        built = npl._mirror_contour_x(outer) if self.face_down else outer
        holes = [(sign * cx - r, cy - r, sign * cx + r, cy + r) for cx, cy in centres]
        tx = sign * text[0]
        box = (float(tx.min()), float(text[1].min()), float(tx.max()), float(text[1].max()))
        square = None
        if self.qr_dim:
            half = (self.qr_dim + 2 * npl._QR_QUIET_MODULES) * npl._QR_MIN_MODULE_MM / 2
            edge = np.linspace(-half, half, 12)
            flat = np.full(12, half)
            ox, oy = np.concatenate([edge, edge, -flat, flat]), np.concatenate([-flat, flat, edge, edge])
            clear = npl._QR_HOLE_CLEAR_MM
            for cx, cy in _offsets(self.shape, w, h):
                if any(cx - half < x1 + clear and cx + half > x0 - clear and cy - half < y1 + clear
                       and cy + half > y0 - clear for x0, y0, x1, y1 in holes):
                    continue
                if np.all(field.at(sign * (cx + ox), cy + oy) <= -npl._QR_EDGE_CLEAR_MM):
                    square = (cx, cy, half)
                    break
            if square is None:
                return None
        pockets = []
        if self.pocket_blocks:
            forbidden = [npl._rect_grown(b, npl._POCKET_HOLE_CLEAR_MM) for b in holes]
            forbidden.append(npl._rect_grown(box, npl._POCKET_TEXT_CLEAR_MM))
            if square:
                cx, cy, half = square
                forbidden.append(npl._rect_grown((cx - half, cy - half, cx + half, cy + half), npl._POCKET_QR_CLEAR_MM))
            pockets = npl._pocket_places(built, forbidden, self.pocket_blocks, 0.5 * (box[0] + box[2]),
                                         0.5 * (box[1] + box[3]), 0.5 * (box[2] - box[0]), 0.5 * (box[3] - box[1]))
            if pockets is None:
                return None
        return {"square": square, "pockets": pockets}

    def attempt(self, w, h, k, soft=False):
        """Rounding the corners is slow, so the search runs without it and only the winner is rounded."""
        if self.shape == "circle":
            w = h = min(w, h)
        outer = outline(self.shape, w, h, self.corner_mm, self.edge_mm, soft)
        placed = self.place(outer, w, h, k)
        return None if placed is None else {"outer": outer, "w": w, "h": h, "k": k, **placed}

    def rounded(self, found, grow: bool):
        """The winner with its corners rounded; a hair bigger, or with smaller letters, if that costs the room."""
        if found is None or self.shape not in _ASPECTS or self.shape in ("rounded", "oval", "pill", "circle", "rect"):
            return found
        w, h, k = found["w"], found["h"], found["k"]
        for _ in range(8):
            res = self.attempt(w, h, k, True)
            if res is not None:
                return res
            if grow:
                w, h = w * 1.02, h * 1.02
            else:
                k *= 0.97
        return None

    def fit_text(self):
        """The smallest plate that takes the letters at the size asked for."""
        best = None
        for aspect in _ASPECTS[self.shape]:
            lo, hi = 6.0, 400.0
            if best is not None:    # only a smaller plate than the best one is worth finding
                hi = math.sqrt(best["w"] * best["h"] * 0.98 / aspect)
            found = self.attempt(hi * aspect, hi, 1.0)
            if found is None:
                continue
            for _ in range(13):
                mid = math.sqrt(lo * hi)
                res = self.attempt(mid * aspect, mid, 1.0)
                if res is None:
                    lo = mid
                else:
                    hi, found = mid, res
                if hi / lo < 1.012:
                    break
            if best is None or found["w"] * found["h"] < best["w"] * best["h"] * 0.98:
                best = found
        return self.rounded(best, True)

    def fit_size(self, w, h):
        """The biggest letters (never bigger than asked) on a plate of this width and/or height."""
        if w and h:
            sizes = [(w, h)]
        else:
            sizes = [(a * h, h) if h else (w, w / a) for a in _ASPECTS[self.shape]]
        best = None
        for pw, ph in sizes:
            full = self.attempt(pw, ph, 1.0)
            if full is None:
                lo, hi = 0.08, 1.0
                full = self.attempt(pw, ph, lo)
                if full is None:
                    continue
                for _ in range(8):
                    mid = 0.5 * (lo + hi)
                    res = self.attempt(pw, ph, mid)
                    if res is None:
                        hi = mid
                    else:
                        lo, full = mid, res
            # bigger letters win; between equals the shorter plate
            if best is None or full["k"] > best["k"] * 1.02 or (
                    full["k"] >= best["k"] * 0.98 and full["w"] * full["h"] < best["w"] * best["h"]):
                best = full
        return self.rounded(best, False)


# ---------------------------------------------------------------- The outline that follows the letters

def _lug(a, b, radius: float, n: int = 24):
    """A round-ended bar from a to b: the ring tab with its stem to the letters."""
    at = math.atan2(b[1] - a[1], b[0] - a[0])
    return [(c[0] + radius * math.cos(at + turn + math.pi * k / n), c[1] + radius * math.sin(at + turn + math.pi * k / n))
            for c, turn in ((b, -math.pi / 2), (a, math.pi / 2)) for k in range(n + 1)]


def _letters_outline(groups, pad: float, tabs, tab_r: float):
    """One contour pad mm round the letters, with a round tab for each ring hole."""
    letters = _sample(groups)
    least = max(pad - 0.4, 0.05)   # what rounding may shave off the padding
    # each tab reaches to its nearest letter, so a tab over a space or a low letter still hangs on firmly
    lugs = [_lug((cx, cy), letters[np.argmin(np.hypot(*(letters - (cx, cy)).T))], tab_r) for cx, cy in tabs]
    contours = [o for o, _ in groups] + lugs
    pts = np.concatenate([np.asarray(c) for c in contours])
    for _ in range(12):
        lo, hi = pts.min(axis=0) - pad - 2.0, pts.max(axis=0) + pad + 2.0
        step = max(0.25, float(max(hi - lo)) / 400)
        xs, ys = np.arange(lo[0], hi[0] + step, step), np.arange(lo[1], hi[1] + step, step)
        parts = [_signed_field([o], xs, ys) - pad for o, _ in groups]
        parts += [_signed_field([c], xs, ys) for c in contours[len(groups):]]
        loops = _level_contours(np.minimum.reduce(parts), xs, ys, 0.0)
        outers = [c for c in loops if npl._signed_area(c) > 0]
        if len(outers) == 1:
            soft = _soften(outers[0], whole=True)
            if soft is not None:
                field = _Field([soft])
                if (np.all(field.at(letters[:, 0], letters[:, 1]) <= -least)
                        and all(field.at(cx, cy) < 0 and npl._min_dist_to_contour(cx, cy, soft) >= tab_r - 0.4
                                for cx, cy in tabs)):
                    return soft
        pad += 0.6       # words or lines apart, or joined by too thin a neck: widen
    return None


def _letters_job(job, groups, size):
    """(placed, pad) for the letters outline; holes sit in tabs beside, above or at the corners of the name."""
    ring = job.ring if job.ring and job.ring["pos"] != "none" else None
    r = ring["d_mm"] / 2 if ring else 0.0
    tab_r = r + job.hole_wall + 0.3 if ring else 0.0   # 0.3: rounding and the grid eat a little

    def make(k):
        scaled = [([(x * k, y * k) for x, y in o], []) for o, _ in groups]
        pts = np.concatenate([np.asarray(o) for o, _ in scaled])
        (x0, y0), (x1, y1) = pts.min(axis=0), pts.max(axis=0)
        gap = r + _HOLE_TEXT_GAP_MM
        centres = [] if not ring else {
            "left": [(x0 - gap, 0.0)],
            "top": [(0.0, y1 + gap)],
            "sides": [(x0 - gap, 0.0), (x1 + gap, 0.0)],
            "corners": [(x0 - gap * 0.7, y1 + gap * 0.7), (x1 + gap * 0.7, y1 + gap * 0.7)],
        }[ring["pos"]]
        outer = _letters_outline(scaled, job.pad, centres, tab_r)
        if outer is None:
            return None
        arr = np.asarray(outer)
        mid = 0.5 * (arr.min(axis=0) + arr.max(axis=0))
        w, h = arr.max(axis=0) - arr.min(axis=0)
        outer = [(float(x - mid[0]), float(y - mid[1])) for x, y in arr]
        return {"outer": outer, "w": float(w), "h": float(h), "k": k, "offset": (-float(mid[0]), -float(mid[1])),
                "centres": [(float(cx - mid[0]), float(cy - mid[1])) for cx, cy in centres]}

    def fitted(k):
        made = make(k)
        if made is None or not size:
            return made
        over = max(made["w"] / size["w_mm"] if "w_mm" in size else 0.0,
                   made["h"] / size["h_mm"] if "h_mm" in size else 0.0)
        return made if over <= 1.002 else None

    base = job.pad
    for extra in ((0.0, 3.0, 6.0, 10.0, 15.0) if job.qr_dim or job.pocket_blocks else (0.0,)):
        job.pad = base + extra
        made = fitted(1.0)
        if made is None and size:
            lo, hi = 0.08, 1.0
            made = fitted(lo)
            for _ in range(7 if made else 0):
                mid = 0.5 * (lo + hi)
                res = fitted(mid)
                if res is None:
                    hi = mid
                else:
                    lo, made = mid, res
        if made is None:
            continue
        field = _Field([made["outer"]])
        text = job.points * made["k"] + np.asarray(made["offset"])
        back = job._back(made["outer"], field, made["w"], made["h"], made["centres"], r, (text[:, 0], text[:, 1]))
        if back is not None:
            return {**made, "field": field, **back}
    return None


# ---------------------------------------------------------------- Build

def _fail(message, warnings=()):
    return {"ok": False, "error": message, "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": list(warnings)}


def build(spec: dict, *args) -> dict:
    try:
        return _build(spec, *args)
    except ValueError as exc:
        return _fail(str(exc))


def _build(spec: dict, font_path: str, plate_mm, text_mm, margin_mm, corner_mm, nozzle_mm, qr_text, pocket_ids) -> dict:
    """The shaped-plate half of nameplate.build(); the plain numbers are already validated there."""
    shape = str(spec.get("shape") or "rounded").strip().lower()
    extra, err = normalize(spec)
    if err:
        return _fail(err)
    border, edge = extra.get("border"), extra.get("edge", "square")
    face_down = bool(spec.get("face_down"))
    if border and face_down:
        return _fail("A raised border needs the letters on top. Untick Flush letters or the border.")

    fixing = str(spec.get("fixing") or "").strip().lower()
    hole = spec.get("hole") if isinstance(spec.get("hole"), dict) else None
    fixing = fixing or ("keyring" if hole else "none")
    ring = extra.get("ring")
    if fixing == "slot":
        return _fail("A lanyard slot needs the plain rounded or oval plate, without a fixed size, border or soft edge.")
    if fixing == "screws":
        ring = {"pos": "sides", "d_mm": npl._SCREW_HOLE_D_MM, "edge_mm": npl._SCREW_WALL_MM}
    elif fixing == "keyring" and ring is None:
        ring = {"pos": "left", "d_mm": float((hole or {}).get("d_mm") or npl._KEYRING_HOLE_D_MM),
                "edge_mm": float((hole or {}).get("wall_mm") or npl._KEYRING_HOLE_WALL_MM)}
    elif fixing == "none":
        ring = None

    text_groups, content_groups, icon_info, warnings, error = npl._layout_content(spec, font_path, margin_mm)
    if error:
        return _fail(error, warnings)

    edge_mm = 0.0 if edge == "square" else min(1.0, plate_mm * 0.45)
    pad = max(margin_mm, edge_mm + 0.5, border["w_mm"] + 0.8 if border else 0.0)
    hole_wall = 0.0
    if ring and ring["pos"] != "none":
        hole_wall = max(ring["edge_mm"], edge_mm + 0.5, border["w_mm"] + 0.3 if border else 0.0)

    qr_grid = qr_version = None
    if qr_text is not None:
        if plate_mm <= npl._QR_DEPTH_MM:
            return _fail(npl._QR_THIN_ERROR, warnings)
        try:
            qr_grid, qr_version = npl._qr_encode(qr_text)
        except ValueError as exc:
            return _fail(str(exc), warnings)
    blocks = [npl._pocket_block(pid) for pid in pocket_ids]

    points = np.vstack([_sample(content_groups), *plateletters.anchor(spec, content_groups)])
    job = _Job(shape, points, pad, corner_mm, edge_mm, ring, hole_wall,
               len(qr_grid) if qr_grid is not None else 0, blocks)
    job.face_down = face_down
    size = extra.get("size")
    if size and shape == "circle":
        side = min(size.values())
        size = {"w_mm": side, "h_mm": side}
    if shape == "letters":
        placed = _letters_job(job, content_groups, size)
    elif size:
        placed = job.fit_size(size.get("w_mm"), size.get("h_mm"))
    else:
        placed = job.fit_text()
    if placed is None:
        more = " and the back features" if qr_grid is not None or blocks else ""
        return _fail(f"The name{more} does not fit on a plate this size. Make it bigger, or use less padding."
                     if size else f"This shape cannot take that name{more}. Try another shape.", warnings)

    k, (dx, dy), outer = placed["k"], placed["offset"], placed["outer"]

    def move(groups):
        return [([(x * k + dx, y * k + dy) for x, y in o], [[(x * k + dx, y * k + dy) for x, y in h] for h in hs])
                for o, hs in groups]

    content_groups, text_groups = move(content_groups), move(text_groups)

    sizes = [float(ln.get("size_mm") or 12.0) * k for ln in spec["lines"] if str(ln.get("text") or "").strip()]
    if sizes and min(sizes) < _MIN_LETTER_MM - 0.05:
        warnings.append(f"The letters are only {min(sizes):.1f} mm tall, too small to print clearly. "
                        "Use a bigger tag, a shorter name or less padding.")
    elif k < 0.98 and sizes:
        warnings.append(f"The letters are {min(sizes):.1f} mm tall so the name fits.")

    r = ring["d_mm"] / 2 if ring else 0.0
    plate_holes = [npl._circle_hole_contour(cx, cy, r) for cx, cy in placed["centres"]]
    if placed["centres"]:
        wall = min(npl._min_dist_to_contour(cx, cy, outer) for cx, cy in placed["centres"]) - r
        if wall < _MIN_WALL_MM - 0.15:
            warnings.append(f"Only {wall:.1f} mm of material round the ring hole; a ring can tear it out. "
                            f"Use {_MIN_WALL_MM:.0f} mm or more.")

    stroke = npl._stroke_fields(text_groups, nozzle_mm)
    if stroke["thin_strokes"]:
        warnings.append(npl._thin_stroke_warning(stroke["stroke_mm"], nozzle_mm))

    built_outer = npl._mirror_contour_x(outer) if face_down else outer
    built_holes = [npl._mirror_contour_x(h) for h in plate_holes] if face_down else plate_holes

    pocket_info, cuts = None, []
    if blocks:
        deepest = max(block["depth_mm"] for block, _, _ in placed["pockets"])
        floor = npl._pocket_min_floor_mm(nozzle_mm)
        if plate_mm < deepest + floor:
            plate_mm = math.ceil((deepest + floor) * 10.0) / 10.0
            warnings.append(f"The plate is {plate_mm:.1f} mm thick so the pockets keep their "
                            f"{plate_mm - deepest:.1f} mm floor.")
        pocket_info = []
        for block, zone, centres in placed["pockets"]:
            ow, oh = block["open_mm"]
            cuts += [(npl._pocket_contour(cx, cy, ow, oh, block["shape"]), block["depth_mm"]) for cx, cy in centres]
            pocket_info.append({"preset": block["preset"], "label": block["label"], "item_mm": block["item_mm"],
                                "open_mm": [round(ow, 4), round(oh, 4)], "depth_mm": block["depth_mm"],
                                "count": len(centres), "where": zone,
                                "centers_mm": [[round(x, 4), round(y, 4)] for x, y in centres]})

    qr_info = light = None
    if qr_grid is not None:
        cx, cy, half = placed["square"]
        module = 2 * half / (len(qr_grid) + 2 * npl._QR_QUIET_MODULES)
        cuts.append((npl._qr_rect_contour(cx - half, cy - half, cx + half, cy + half, True), npl._QR_DEPTH_MM))
        light = npl._qr_light_groups(qr_grid, cx, cy, half, not face_down)
        qr_info = {"version": qr_version, "chars": len(qr_text), "side_mm": round(2 * half, 4),
                   "module_mm": round(module, 4), "depth_mm": npl._QR_DEPTH_MM,
                   "center_mm": [round(cx, 4), round(cy, 4)]}

    back, back_groups = plateback.normalize(spec)[0].get("back"), []
    if back:
        taken = built_holes + [c for c, _ in cuts]
        back_groups = plateback.place(back, npl.DEFAULT_FONT, built_outer, taken, plate_mm, face_down, warnings)
        cuts += plateback.cuts(back_groups)

    rim_h = border["h_mm"] if border else 0.0
    total = plate_mm + max(text_mm, rim_h)
    if face_down:
        total = plate_mm + text_mm
        raised = npl._mirror_groups_x(content_groups)
        text_mesh = npl._extrude_groups(raised, 0.0, text_mm)
        first = npl._extrude_groups(npl._inlay_groups(outer, plate_holes, raised), 0.0, text_mm)
        rings = _profile(edge, edge_mm, text_mm, total, False, True)
        plate_mesh = npl._join_meshes(first, _body(built_outer, built_holes, cuts, rings, True))
        light_z = (total - npl._QR_DEPTH_MM, total)
    else:
        rings = _profile(edge, edge_mm, 0.0, plate_mm, True, not border)
        plate_mesh = _body(outer, plate_holes, cuts, rings, False)
        text_mesh = npl._extrude_groups(content_groups, plate_mm, plate_mm + text_mm)
        light_z = (0.0, npl._QR_DEPTH_MM)
    if light is not None:
        plate_mesh = npl._join_meshes(plate_mesh, npl._extrude_groups(light, *light_z))
    if back_groups:
        z = (total - plateback.DEPTH_MM, total) if face_down else (0.0, plateback.DEPTH_MM)
        plate_mesh, text_mesh = plateback.meshes(plate_mesh, text_mesh, back_groups, back["style"], *z)

    if border:
        rim_rings = _profile(edge, min(edge_mm, rim_h * 0.9, border["w_mm"] * 0.6), plate_mm, plate_mm + rim_h,
                             False, True)
        rim = None
        for nudge in (0.0, 0.05, -0.05, 0.11, -0.11):
            inner = _level_contours(placed["field"].v.copy(), placed["field"].xs, placed["field"].ys,
                                    -border["w_mm"] - nudge)
            if not inner:
                return _fail("The border is too wide for this plate.", warnings)
            try:
                rim = _loft(outer, rim_rings, [list(reversed(c)) for c in inner])
                break
            except ValueError:
                if nudge == -0.11:
                    raise
        if border["colour"] == "text":
            text_mesh = npl._join_meshes(text_mesh, rim)
        else:
            plate_mesh = npl._join_meshes(plate_mesh, rim)
            if spec.get("colour_change") is not False:
                warnings.append("With one filament swap the border prints in the letter colour. "
                                "Print with two heads to keep it in the plate colour.")

    overlay = None
    if qr_info is not None:
        colours = spec.get("colours") if isinstance(spec.get("colours"), dict) else {}
        paint, rects = npl._qr_preview_rects(
            qr_grid, *placed["square"], not face_down, total + 0.02 if face_down else -0.02,
            npl._normalize_colour(colours.get("plate"), npl._DEFAULT_COLOURS["plate"]))
        overlay = {"colour": paint, "rects": rects, "up": face_down}

    if back_groups and back["style"] == "cut":
        colours = spec.get("colours") if isinstance(spec.get("colours"), dict) else {}
        overlay = plateback.preview(overlay, back_groups,
                                    npl._normalize_colour(colours.get("plate"), npl._DEFAULT_COLOURS["plate"]),
                                    total + 0.02 if face_down else -0.02, face_down)

    xs, ys = zip(*itertools.chain(outer))
    return {
        "ok": True,
        "overlay": overlay,
        "size_mm": [round(max(xs) - min(xs), 4), round(max(ys) - min(ys), 4), round(float(total), 4)],
        "plate_mm": round(float(plate_mm), 4),
        "bodies": {"plate": plate_mesh, "text": text_mesh},
        "layout": (outer, plate_holes, content_groups),
        "backside": (cuts,
                     ([(g, npl._QR_DEPTH_MM) for g in light] if light is not None else [])
                     + [((list(reversed(h)), []), None) for _, hs in back_groups for h in hs],
                     back_groups if back_groups and back["style"] == "flush" else []),
        "warnings": warnings,
        "stroke_mm": stroke["stroke_mm"],
        "nozzle_mm": stroke["nozzle_mm"],
        "thin_strokes": stroke["thin_strokes"],
        "bolden_mm": round(npl._bolden_mm_from_spec(spec.get("bolden_mm")), 4),
        "face_down": face_down,
        "icon": icon_info,
        "qr": qr_info,
        "pockets": pocket_info,
        "letter_scale": round(k, 4),
        "holes_mm": [[round(x, 3), round(y, 3)] for x, y in placed["centres"]],
    }
