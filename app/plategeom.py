"""Flat outlines as lists of (x, y): area, winding, which holes belong to which shape, basic shapes, and joining
shapes that overlap. An icon or letter is a list of groups: (outer, [holes])."""
import math

ICON_FLAT_TOL = 0.004


def signed_area(pts) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    a = 0.0
    x0, y0 = pts[-1]
    for x1, y1 in pts:
        a += x0 * y1 - x1 * y0
        x0, y0 = x1, y1
    return 0.5 * a


def clean_polygon(pts, eps: float = 1e-5):
    """Remove duplicate consecutive vertices and collinear vertices."""
    if not pts:
        return []
    # Deduplicate consecutive points
    dedup = [pts[0]]
    eps2 = eps * eps
    for p in pts[1:]:
        dx, dy = p[0] - dedup[-1][0], p[1] - dedup[-1][1]
        if dx * dx + dy * dy > eps2:
            dedup.append(p)
    while len(dedup) > 1:
        dx, dy = dedup[-1][0] - dedup[0][0], dedup[-1][1] - dedup[0][1]
        if dx * dx + dy * dy <= eps2:
            dedup.pop()
        else:
            break
    if len(dedup) < 3:
        return dedup

    # Remove strictly collinear vertices (iterative pass)
    changed = True
    cur = dedup
    while changed and len(cur) >= 3:
        changed = False
        nxt = []
        n = len(cur)
        for i in range(n):
            a = cur[(i - 1) % n]
            b = cur[i]
            c = cur[(i + 1) % n]
            abx, aby = b[0] - a[0], b[1] - a[1]
            bcx, bcy = c[0] - b[0], c[1] - b[1]
            cross = abx * bcy - aby * bcx
            dot = abx * bcx + aby * bcy
            # Drop collinear point if it lies on segment a-c (dot >= 0) or is a zero-width spike
            l2 = (abx * abx + aby * aby) * (bcx * bcx + bcy * bcy)
            if l2 == 0.0 or (cross * cross <= 1e-14 * l2 and dot >= 0.0):
                changed = True
            else:
                nxt.append(b)
        cur = nxt
    return cur


def _point_in_polygon(px: float, py: float, poly) -> bool:
    """Ray-casting point-in-polygon test."""
    inside = False
    x1, y1 = poly[-1]
    for x2, y2 in poly:
        if (y1 > py) != (y2 > py):
            x_int = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_int:
                inside = not inside
        x1, y1 = x2, y2
    return inside


def orient_group(outer, holes):
    """One solid as (outer_ccw, [hole_cw, ...]), whatever winding the input used."""
    o = clean_polygon(list(outer))
    if signed_area(o) < 0.0:
        o.reverse()
    out_holes = []
    for h in holes:
        c = clean_polygon(list(h))
        if signed_area(c) > 0.0:
            c.reverse()
        out_holes.append(c)
    return (o, out_holes)


def classify_contours(contours):
    """Group TrueType contours into [(outer_ccw, [hole_cw, ...]), ...].

    Outer vs. hole is decided from the font's contour winding (in TrueType glyf,
    outers wind CW / negative signed area and holes wind CCW / positive signed
    area) rather than nesting depth alone, so overlapping outers (e.g. the ring
    of Å overlapping the top of A) remain separate outer islands instead of
    being misclassified as holes. Each hole is attached to the smallest outer
    that contains it.
    """
    n = len(contours)
    if n == 0:
        return []
    signed_areas = [signed_area(c) for c in contours]
    areas = [abs(a) for a in signed_areas]

    # Largest contour is always an outer; use its winding sign (CW in TrueType).
    largest_idx = max(range(n), key=lambda i: areas[i])
    outer_is_cw = signed_areas[largest_idx] < 0

    outer_indices = [i for i in range(n) if (signed_areas[i] < 0) == outer_is_cw]
    hole_indices = [i for i in range(n) if (signed_areas[i] < 0) != outer_is_cw]

    groups = {}
    for i in outer_indices:
        c = list(contours[i])
        if signed_areas[i] < 0:
            c.reverse()
        groups[i] = (c, [])

    for i in hole_indices:
        hole = contours[i]
        best_parent = -1
        best_area = float("inf")
        for j in outer_indices:
            if areas[j] <= areas[i]:
                continue
            # Check first vertex; fall back to any vertex in case first lies on an edge
            if _point_in_polygon(hole[0][0], hole[0][1], contours[j]) or any(
                _point_in_polygon(px, py, contours[j]) for px, py in hole[1:]
            ):
                if areas[j] < best_area:
                    best_area = areas[j]
                    best_parent = j
        if best_parent in groups:
            c = list(hole)
            if signed_areas[i] > 0:
                c.reverse()
            groups[best_parent][1].append(c)

    return list(groups.values())


def classify_contours_by_depth(contours):
    """Outer/hole by nesting depth, which is how an even-odd filled SVG counts its shapes."""
    areas = [abs(signed_area(c)) for c in contours]
    order = sorted(range(len(contours)), key=lambda i: areas[i], reverse=True)
    parent = [-1] * len(contours)
    for pos, i in enumerate(order):
        px, py = contours[i][0]
        best, best_area = -1, float("inf")
        for j in order[:pos]:
            if areas[j] <= areas[i] or areas[j] >= best_area:
                continue
            if _point_in_polygon(px, py, contours[j]):
                best, best_area = j, areas[j]
        parent[i] = best
    groups = []
    outer_slot = {}
    for i in range(len(contours)):
        depth = 0
        p = parent[i]
        while p != -1:
            depth += 1
            p = parent[p]
        contour = list(contours[i])
        if depth % 2 == 0:
            outer_slot[i] = len(groups)
            groups.append([contour, []])
        else:
            p = parent[i]
            while p != -1 and p not in outer_slot:
                p = parent[p]
            if p in outer_slot:
                groups[outer_slot[p]][1].append(contour)
    return [orient_group(outer, holes) for outer, holes in groups]


def shift_contour(contour, dx: float, dy: float):
    return [(x + dx, y + dy) for (x, y) in contour]


def fit_groups_unit(groups):
    """Centred at the origin, with the longer side of the whole icon measuring 1.0."""
    contours = [c for outer, holes in groups for c in [outer] + list(holes)]
    xs = [x for c in contours for (x, _y) in c]
    ys = [y for c in contours for (_x, y) in c]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    span = max(xmax - xmin, ymax - ymin)
    if span <= 0.0:
        return groups
    scale = 1.0 / span
    cx = 0.5 * (xmin + xmax)
    cy = 0.5 * (ymin + ymax)
    return [
        orient_group(
            [((x - cx) * scale, (y - cy) * scale) for (x, y) in outer],
            [[((x - cx) * scale, (y - cy) * scale) for (x, y) in h] for h in holes],
        )
        for outer, holes in groups
    ]


# ---------------------------------------------------------------- Outlines

def flatten_quad(p0, p1, p2, tol, out, depth=0):
    """Recursively flatten quadratic Bezier (p0, p1, p2) into `out` (excluding p0, including p2)."""
    # Midpoint deviation from chord p0-p2 is 0.25 * |p0 - 2*p1 + p2|
    dx = p0[0] - 2.0 * p1[0] + p2[0]
    dy = p0[1] - 2.0 * p1[1] + p2[1]
    if depth >= 10 or (dx * dx + dy * dy) <= (4.0 * tol) ** 2:
        out.append(p2)
        return
    m01 = ((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5)
    m12 = ((p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5)
    mid = ((m01[0] + m12[0]) * 0.5, (m01[1] + m12[1]) * 0.5)
    flatten_quad(p0, m01, mid, tol, out, depth + 1)
    flatten_quad(mid, m12, p2, tol, out, depth + 1)


def rounded_rect_contour(w: float, h: float, corner_r: float, flat_tol: float = 0.05):
    """CCW contour of a rounded rectangle centered at (0, 0) with width w, height h."""
    hw, hh = w * 0.5, h * 0.5
    r = max(0.0, min(corner_r, hw - 0.01, hh - 0.01))
    if r <= 0.01:
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    # Segments per 90-degree corner for chord error <= flat_tol
    cos_arg = max(-1.0, min(1.0, 1.0 - flat_tol / r))
    dtheta = 2.0 * math.acos(cos_arg) if cos_arg < 1.0 else (math.pi * 0.5)
    n_seg = max(4, min(64, int(math.ceil((math.pi * 0.5) / max(dtheta, 1e-4)))))

    corners = [
        (hw - r, -hh + r, -math.pi * 0.5, 0.0),          # bottom-right
        (hw - r, hh - r, 0.0, math.pi * 0.5),             # top-right
        (-hw + r, hh - r, math.pi * 0.5, math.pi),        # top-left
        (-hw + r, -hh + r, math.pi, math.pi * 1.5),       # bottom-left
    ]
    pts = []
    for cx, cy, a0, a1 in corners:
        for k in range(n_seg + 1):
            ang = a0 + (a1 - a0) * (k / n_seg)
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return clean_polygon(pts)


def oval_contour(w: float, h: float, flat_tol: float = 0.05):
    """CCW contour of an ellipse centered at (0, 0) with width w, height h."""
    a, b = w * 0.5, h * 0.5
    r_max = max(a, b, 0.1)
    cos_arg = max(-1.0, min(1.0, 1.0 - min(0.5, flat_tol / r_max)))
    dtheta = 2.0 * math.acos(cos_arg) if cos_arg < 1.0 else 0.1
    n_seg = max(48, min(256, int(math.ceil((2.0 * math.pi) / max(dtheta, 1e-4)))))
    # Ensure divisible by 4 so exact extremes (+/-a, 0) and (0, +/-b) are vertices!
    n_seg = ((n_seg + 3) // 4) * 4
    pts = []
    for k in range(n_seg):
        ang = 2.0 * math.pi * k / n_seg
        pts.append((a * math.cos(ang), b * math.sin(ang)))
    return pts


def circle_hole_contour(cx: float, cy: float, r: float, flat_tol: float = 0.05):
    """CW contour of a circular hole centered at (cx, cy) with radius r."""
    cos_arg = max(-1.0, min(1.0, 1.0 - min(0.5, flat_tol / max(r, 0.1))))
    dtheta = 2.0 * math.acos(cos_arg) if cos_arg < 1.0 else 0.2
    n_seg = max(24, min(128, int(math.ceil((2.0 * math.pi) / max(dtheta, 1e-4)))))
    pts = []
    for k in range(n_seg):
        ang = -2.0 * math.pi * k / n_seg  # negative angle -> CW
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


# ---------------------------------------------------------------- Crossings

def _cross2(ax, ay, bx, by, cx, cy) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segments_intersect_proper(ax, ay, bx, by, cx, cy, dx, dy) -> bool:
    """True if open segments AB and CD intersect (or touch strictly inside)."""
    c1 = _cross2(ax, ay, bx, by, cx, cy)
    c2 = _cross2(ax, ay, bx, by, dx, dy)
    c3 = _cross2(cx, cy, dx, dy, ax, ay)
    c4 = _cross2(cx, cy, dx, dy, bx, by)
    if (c1 > 1e-12 and c2 < -1e-12) or (c1 < -1e-12 and c2 > 1e-12):
        if (c3 > 1e-12 and c4 < -1e-12) or (c3 < -1e-12 and c4 > 1e-12):
            return True
    return False


def _contour_is_simple(contour) -> bool:
    n = len(contour)
    for i in range(n):
        ax, ay = contour[i]
        bx, by = contour[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            cx, cy = contour[j]
            dx, dy = contour[(j + 1) % n]
            if _segments_intersect_proper(ax, ay, bx, by, cx, cy, dx, dy):
                return False
    return True


def _contours_cross(a, b) -> bool:
    x0, x1 = min(x for x, _ in b), max(x for x, _ in b)
    y0, y1 = min(y for _, y in b), max(y for _, y in b)
    for i in range(len(a)):
        ax, ay = a[i]
        bx, by = a[(i + 1) % len(a)]
        if (ax < x0 and bx < x0) or (ax > x1 and bx > x1) or (ay < y0 and by < y0) or (ay > y1 and by > y1):
            continue        # nowhere near the other shape
        for j in range(len(b)):
            cx, cy = b[j]
            dx, dy = b[(j + 1) % len(b)]
            if _segments_intersect_proper(ax, ay, bx, by, cx, cy, dx, dy):
                return True
    return False


def _edge_hit(ax, ay, bx, by, cx, cy, dx, dy):
    """Where segments AB and CD cross, as (x, y, t_on_AB, t_on_CD), or None if they do not."""
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    den = rx * sy - ry * sx
    if abs(den) <= 1e-15:
        return None
    t = ((cx - ax) * sy - (cy - ay) * sx) / den
    u = ((cx - ax) * ry - (cy - ay) * rx) / den
    if not (1e-9 < t < 1.0 - 1e-9 and 1e-9 < u < 1.0 - 1e-9):
        return None
    return (ax + t * rx, ay + t * ry, t, u)


def _side_probe(poly, edge, t, inside: bool):
    """Point just past parameter t on a polygon edge, nudged a hair to one side of it."""
    n = len(poly)
    ax, ay = poly[edge]
    bx, by = poly[(edge + 1) % n]
    rx, ry = bx - ax, by - ay
    span = math.hypot(rx, ry) or 1.0
    dt = min(1e-3, 0.25 * (1.0 - t))
    nx, ny = -ry / span, rx / span
    if not inside:
        nx, ny = -nx, -ny
    return (ax + (t + dt) * rx + 1e-3 * nx, ay + (t + dt) * ry + 1e-3 * ny)


def _arc_between(poly, edge_from, edge_to):
    """Vertices of poly strictly between a point on edge_from and a point on edge_to, walking forward."""
    n = len(poly)
    out = []
    k = (edge_from + 1) % n
    for _ in range(n):
        if k == (edge_to + 1) % n:
            break
        out.append(poly[k])
        k = (k + 1) % n
    return out


def _union_crossing_contours(a, b):
    """Outline of the union of two crossing CCW simple polygons, as CCW contours, or None.

    Letters such as Å and Ç draw their accents as separate contours that overlap the base glyph,
    so the plate has to be cut along the outline of the combined shape rather than along each
    contour on its own.
    """
    a = list(reversed(a)) if signed_area(a) < 0.0 else list(a)
    b = list(reversed(b)) if signed_area(b) < 0.0 else list(b)
    records = []
    na, nb = len(a), len(b)
    for i in range(na):
        ax, ay = a[i]
        bx, by = a[(i + 1) % na]
        for j in range(nb):
            cx, cy = b[j]
            dx, dy = b[(j + 1) % nb]
            hit = _edge_hit(ax, ay, bx, by, cx, cy, dx, dy)
            if hit is not None:
                records.append({"pt": hit[:2], "ae": i, "at": hit[2], "be": j, "bt": hit[3]})
    if not records:
        return None

    a_order = sorted(range(len(records)), key=lambda r: (records[r]["ae"], records[r]["at"]))
    b_order = sorted(range(len(records)), key=lambda r: (records[r]["be"], records[r]["bt"]))
    a_pos = {rec: k for k, rec in enumerate(a_order)}
    b_pos = {rec: k for k, rec in enumerate(b_order)}

    def keeps(poly, other, edge, t) -> bool:
        """True if the polygon edge just past (edge, t) lies outside the other polygon."""
        px, py = _side_probe(poly, edge, t, True)
        return not _point_in_polygon(px, py, other)

    def a_keeps(rec) -> bool:
        return keeps(a, b, records[rec]["ae"], records[rec]["at"])

    def b_keeps(rec) -> bool:
        return keeps(b, a, records[rec]["be"], records[rec]["bt"])

    used = set()
    contours = []
    for start in range(len(records)):
        if start in used:
            continue
        on_a = a_keeps(start)
        if not on_a and not b_keeps(start):
            continue
        loop = [records[start]["pt"]]
        rec = start
        steps = 0
        while True:
            steps += 1
            if steps > 2 * len(records) + 4:
                return None
            if on_a:
                nxt = a_order[(a_pos[rec] + 1) % len(records)]
                loop.extend(_arc_between(a, records[rec]["ae"], records[nxt]["ae"]))
                used.add(rec)
            else:
                nxt = b_order[(b_pos[rec] + 1) % len(records)]
                loop.extend(_arc_between(b, records[rec]["be"], records[nxt]["be"]))
                used.add(rec)
            if nxt == start:
                break
            rec = nxt
            crossing = records[rec]["pt"]
            if on_a:
                if a_keeps(rec):
                    continue
                on_a = False
            else:
                if b_keeps(rec):
                    continue
                on_a = True
            loop.append(crossing)
        contours.append(loop)

    total = 0.0
    for loop in contours:
        if len(loop) < 3 or not _contour_is_simple(loop):
            return None
        if signed_area(loop) < 0.0:
            loop.reverse()
        total += signed_area(loop)
    if total < max(abs(signed_area(a)), abs(signed_area(b))) - 1e-9:
        return None
    for poly in (a, b):
        n = len(poly)
        for i in range(n):
            px, py = _side_probe(poly, i, 0.5, True)
            if not any(_point_in_polygon(px, py, loop) for loop in contours):
                return None
            px, py = _side_probe(poly, i, 0.5, False)
            if _point_in_polygon(px, py, a) or _point_in_polygon(px, py, b):
                continue
            if any(_point_in_polygon(px, py, loop) for loop in contours):
                return None
    return contours


def merge_groups(groups):
    """Icon shapes that overlap become one solid, so the icon body cannot self-intersect."""
    merged = [[list(outer), [list(h) for h in holes]] for outer, holes in groups]
    while len(merged) > 1:
        pair = None
        for i in range(len(merged)):
            for j in range(i + 1, len(merged)):
                if _contours_cross(merged[i][0], merged[j][0]):
                    pair = (i, j)
                    break
            if pair:
                break
        if not pair:
            break
        i, j = pair
        union = _union_crossing_contours(merged[i][0], merged[j][0])
        if not union or len(union) != 1:
            break
        outer = union[0]
        holes = [
            h for h in merged[i][1] + merged[j][1]
            if _point_in_polygon(h[0][0], h[0][1], outer) and not _contours_cross(h, outer)
        ]
        merged = merged[:i] + [[outer, holes]] + merged[i + 1:j] + merged[j + 1:]
    return [(outer, holes) for outer, holes in merged if len(outer) >= 3]
