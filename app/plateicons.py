"""Icons for pet tags: bone, fish, cat, dog, crown, bow, moon and lightning."""
import math
from functools import lru_cache

import nameplate as npl
import plateletters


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


SHAPES = {"bone": _bone, "fish": _fish, "cat": _cat, "dog": _dog, "crown": _crown, "bow": _bow,
          "moon": _moon, "lightning": _lightning}


@lru_cache(maxsize=len(SHAPES))
def groups(name: str):
    """One icon as clean solids, its overlapping parts made one."""
    solids, holes = SHAPES[name]()
    wound = [c if (npl._signed_area(c) > 0) == solid else c[::-1]
             for contours, solid in ((solids, True), (holes, False)) for c in contours]
    return npl._fit_groups_unit(plateletters.merge([[(3 * x, 3 * y) for x, y in c] for c in wound]))
