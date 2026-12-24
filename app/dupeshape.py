"""The duplicate finder's Likely tiers: the same triangles moved elsewhere, and the same shape turned,
rescaled or re-meshed. Nothing here is sure enough to delete by itself: these groups are shown to a person,
never touched by Keep recommended.

moved_key(tris)   the identical-mesh key (dupes._mesh_key) of the triangles after taking away their position:
                  every coordinate minus the bounding box's lowest corner. A slicer project that re-centred a
                  model on its bed gets the same key as the loose model it came from.

signature(tris)   a shape signature that ignores position, rotation and scale:
                  - the surface is sampled evenly, about SAMPLES points (at least one per triangle): a triangle
                    with an edge longer than the spacing that gives is cut into k x k equal pieces, each
                    sampled near its centre (jittered with a fixed seed, so rows of samples never line up with
                    the histogram's bins) and weighted by its area, so a model cut into more or fewer triangles
                    samples about the same surface (a box of 12 triangles and the same box cut into 768 score
                    0.99 against each other);
                  - from the area-weighted centre and spread (the principal axes, numpy's eigh on a 3x3 matrix)
                    come the size (the root mean square distance from the centre) and the proportions (the
                    second and third axis against the first), which rotation and scale do not change;
                  - the shape itself is the area-weighted histogram of the samples' distances from the centre,
                    divided by the size, in BINS bins (a sample counts towards its two nearest bins), kept
                    apart in TILTS rows by how squarely the surface there faces the centre (the cosine
                    between its normal and the line to the centre): a flat hexagon and a flat gear of the
                    same size spread their surface alike, but not their edges;
                  - around each principal axis that the shape sets (its spread unlike the other two), how
                    strongly the surface repeats 2..HARMONICS times: a hexagon 6 times, a gear with 8 teeth 8.
                  A few milliseconds of numpy per model; dupes.py remembers it between scans. A mirror image scores
                  the same; how() says "Mirrored" where the shape leans clearly enough to tell.

compare(a, b)     0..1, how alike two signatures are: one minus half the histograms' difference, less
                  penalties for different proportions and repeats. A pair from SHAPE_MIN up is the same shape. Pairs are only compared within cheap buckets - the
                  proportions rounded to a grid, with the neighbouring cells - so a big library never compares
                  everything with everything.

how(a, b)         what differs from a to b in plain words: "Turned 90°", "Scaled to 200%", "Fewer triangles".

only_moved(a, b)  the same triangles at another place, for when moved_key misses because a coordinate's
                  rounding tipped over (the group is then "moved", not "shape").

A large 3MF project (over FAST_FACES triangles) with the fast comparison on (the setting dupes_fast_shape,
default on) is signed from FAST_FACES of its triangles, picked at random with a fixed seed, instead of all.
"""
import math

import numpy as np

VERSION = 2                 # raise when a signature changes meaning, so remembered ones are made again
BINS = 16                   # histogram bins over 0 .. RADIUS_MAX x the size
TILTS = 4                   # ... times bins of how square the surface faces the centre
RADIUS_MAX = 3.0
HARMONICS = 8               # repeats around an axis looked at: 2..8 times
HARMONIC_WEIGHT = 2.0       # how much a different repeat costs the score
ISOLATED = 0.08             # an axis counts when its spread differs this much from both others
GRID = 0.05                 # proportions bucket size
SHAPE_MIN = 0.935           # a pair at least this alike is "the same shape"
PROPORTION_WEIGHT = 4.0     # how much a different proportion costs the score
FAST_FACES = 200_000        # a big 3MF is signed from this many of its triangles when the fast comparison is on
HAND_LEAN = 0.002           # how far the surface must lean to one side of an axis to tell a mirror image
SAMPLES = 8_000             # at most this many samples over the surface (at least one per triangle)
MAX_CUT = 48                # a triangle is cut into at most this x this pieces
# the four proper sign flips of a set of principal axes, used to read a turn off two of them
_FLIPS = [np.diag(s) for s in ((1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1))]


def moved_key(tris, mesh_key):
    """mesh_key (dupes._mesh_key) of the triangles moved so their lowest corner sits at 0,0,0, and that corner
    (None, None when the mesh key cannot be made)."""
    t = np.asarray(tris, dtype=np.float64)
    if t.ndim != 3 or not t.shape[0]:
        return None, None
    low = t.reshape(-1, 3).min(axis=0)
    key = mesh_key(t - low)
    return (key, low.tolist()) if key else (None, None)


def signature(tris, fast=False):
    """A dict that describes the shape, or None for a mesh with no surface. See the module docstring."""
    t = np.asarray(tris, dtype=np.float64)
    if t.ndim != 3 or t.shape[1:] != (3, 3) or not t.shape[0] or not np.isfinite(t).all():
        return None
    faces = int(t.shape[0])
    if fast and faces > FAST_FACES:
        # a fixed-seed random pick: an even stride can line up with how a program ordered its triangles
        t = t[np.sort(np.random.default_rng(0).choice(faces, FAST_FACES, replace=False))]
    cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    area = 0.5 * np.linalg.norm(cross, axis=1)
    total = area.sum()
    if not total > 0:
        return None
    normal = cross / np.where(area > 0, 2 * area, 1.0)[:, None]
    flat = t.reshape(-1, 3)
    pts, w, face = _samples(t, area / total, math.sqrt(2 * total / SAMPLES))
    # (sums by hand, not "@": numpy hands "@" to a threaded library that costs more than it saves here)
    centre = (pts * w[:, None]).sum(axis=0)
    d = pts - centre
    dw = d * w[:, None]
    cov = np.array([[(dw[:, i] * d[:, j]).sum() for j in range(3)] for i in range(3)])
    vals, vecs = np.linalg.eigh(cov)                                # ascending
    vals, vecs = vals[::-1].clip(min=0), vecs[:, ::-1]
    size = math.sqrt(vals.sum())
    if not size > 0:
        return None
    # each axis points towards the side that holds more of the surface, so two turned copies agree on it
    proj = np.einsum("nd,dk->nk", d, vecs)
    skew = (w[:, None] * proj ** 3).sum(axis=0)
    vecs = vecs * np.where(skew < 0, -1.0, 1.0)
    # left- or right-handed: only said when the surface leans clearly along all three axes, else a mirror
    # image is just the shape turned
    spread = np.sqrt(vals)
    clear = (np.abs(skew) > HAND_LEAN * size ** 3).all() and all(
        spread[i] - spread[i + 1] > ISOLATED * spread[i] for i in (0, 1))
    hand = (1 if np.linalg.det(vecs) > 0 else -1) if clear else 0
    if np.linalg.det(vecs) < 0:
        vecs[:, 2] = -vecs[:, 2]
    dist = np.linalg.norm(d, axis=1)
    tilt = np.abs(np.einsum("nd,nd->n", normal[face], d)) / np.where(dist > 0, dist, 1.0)
    row = (tilt * TILTS).astype(np.int64).clip(max=TILTS - 1) * (BINS + 2)
    r = dist / size * (BINS / RADIUS_MAX) - 0.5
    lo = np.floor(r).clip(-1, BINS)
    frac = (r - lo).clip(0, 1)
    lo = lo.astype(np.int64) + 1
    n = TILTS * (BINS + 2)
    hist = np.bincount(row + lo, w * (1 - frac), n) + np.bincount(row + lo + 1, w * frac, n)
    hist = hist.reshape(TILTS, BINS + 2)[:, 1:BINS + 1].reshape(-1)
    hist = hist / (hist.sum() or 1.0)
    span = flat.max(axis=0) - flat.min(axis=0)
    l1 = math.sqrt(vals[0]) or 1.0
    harm = []
    for i in range(3):
        others = [spread[j] for j in range(3) if j != i]
        if all(abs(spread[i] - o) > ISOLATED * max(spread[i], o) for o in others):
            harm.append(_harmonics(proj[:, [j for j in range(3) if j != i]], w).round(6).tolist())
        else:
            harm.append(None)       # this axis is not set by the shape: turning about it is not comparable
    return {"size": size, "shape": [math.sqrt(vals[1]) / l1, math.sqrt(vals[2]) / l1],
            "hist": hist.round(6).tolist(), "axes": vecs.round(6).tolist(),
            "hand": hand, "span": span.round(4).tolist(), "faces": faces, "harm": harm,
            "low": flat.min(axis=0).round(4).tolist()}


def _harmonics(xy, w):
    """How strongly the surface repeats around an axis, 2..HARMONICS times (a hexagon: 6), each 0..1 and
    the same however far the model is turned about that axis."""
    weight = w * (xy * xy).sum(axis=1)
    total = weight.sum() or 1.0
    rho = np.sqrt((xy * xy).sum(axis=1))
    rho[rho == 0] = 1.0
    c1, s1 = xy[:, 0] / rho, xy[:, 1] / rho
    c, s, out = c1, s1, []
    for _m in range(2, HARMONICS + 1):           # cos and sin of m times the angle, by adding the angle once more
        c, s = c * c1 - s * s1, s * c1 + c * s1
        out.append(math.hypot((c * weight).sum(), (s * weight).sum()) / total)
    return np.array(out)


_LATTICE = {}


def _lattice(k):
    """(u, v) of the centres of the k*k pieces a triangle is cut into, in its own corner coordinates."""
    if k not in _LATTICE:
        up = [((3 * i + 1) / (3 * k), (3 * j + 1) / (3 * k)) for i in range(k) for j in range(k - i)]
        down = [((3 * i + 2) / (3 * k), (3 * j + 2) / (3 * k)) for i in range(k) for j in range(k - 1 - i)]
        _LATTICE[k] = np.array(up + down)
    return _LATTICE[k]


def _samples(t, share, step):
    """Points evenly over the surface and their weights (summing to 1): see the module docstring."""
    edge = np.stack([np.linalg.norm(t[:, i] - t[:, (i + 1) % 3], axis=1) for i in range(3)]).max(axis=0)
    k = np.ceil(edge / (step or 1.0)).clip(1, MAX_CUT)
    many = float((k * k).sum())
    if many > SAMPLES:              # long thin triangles: wider apart, so it never costs much more
        k = np.ceil(edge / (step * math.sqrt(many / SAMPLES))).clip(1, MAX_CUT)
    k = k.astype(np.int64)
    pts, ws, faces = [], [], []
    index = np.arange(len(t))
    rng = np.random.default_rng(0)      # the same file always gives the same signature
    for kk in np.unique(k):
        sel = k == kk
        n = int(sel.sum())
        lat = _lattice(int(kk))
        # each piece is sampled somewhere near its centre, not exactly there, so rows of samples never line
        # up with the histogram's bins
        uv = lat[None] + rng.uniform(-1, 1, (n, len(lat), 2)) / (3 * kk)
        over = uv.sum(axis=2) > 1
        uv[over] = 1 - uv[over][:, ::-1]
        uv = uv.clip(0, 1)
        a = t[sel, 0]
        p = a[:, None, :] + uv[:, :, 0, None] * (t[sel, 1] - a)[:, None, :] \
            + uv[:, :, 1, None] * (t[sel, 2] - a)[:, None, :]
        pts.append(p.reshape(-1, 3))
        ws.append(np.repeat(share[sel] / (kk * kk), len(lat)))
        faces.append(np.repeat(index[sel], len(lat)))
    return np.concatenate(pts), np.concatenate(ws), np.concatenate(faces)


def bucket(sig):
    """The cheap bucket a signature falls in: its proportions on a GRID grid."""
    return (int(sig["shape"][0] / GRID), int(sig["shape"][1] / GRID))


def near(cell):
    """The bucket and its neighbours, the only ones a signature in it is compared with."""
    a, b = cell
    return [(a + i, b + j) for i in (-1, 0, 1) for j in (-1, 0, 1)]


def compare(a, b):
    """How alike two shapes are, 0..1 (1: the same shape)."""
    diff = sum(abs(x - y) for x, y in zip(a["hist"], b["hist"])) / 2
    prop = abs(a["shape"][0] - b["shape"][0]) + abs(a["shape"][1] - b["shape"][1])
    around = max([sum(abs(x - y) for x, y in zip(ha, hb))
                  for ha, hb in zip(a["harm"], b["harm"]) if ha is not None and hb is not None] or [0.0])
    return max(0.0, 1.0 - diff - PROPORTION_WEIGHT * prop - HARMONIC_WEIGHT * around)


def table(sigs):
    """The histograms and proportions of many signatures as two arrays, for rough()."""
    return np.array([s["hist"] for s in sigs]), np.array([s["shape"] for s in sigs])


def rough(hist, prop, i, others):
    """compare() of row i against the rows others, all at once, without the repeats around an axis (which
    only ever lower a score): a pair below SHAPE_MIN here is below it in compare() too."""
    diff = np.abs(hist[others] - hist[i]).sum(axis=1) / 2
    return 1.0 - diff - PROPORTION_WEIGHT * np.abs(prop[others] - prop[i]).sum(axis=1)


def _turn(a, b):
    """The turn, in whole degrees, that takes a's principal axes onto b's (the smallest of the sign choices
    that are not fixed by the shape)."""
    A, B = np.array(a["axes"]), np.array(b["axes"])
    best = 180.0
    for f in _FLIPS:
        R = (B @ f) @ A.T
        c = (np.trace(R) - 1) / 2
        best = min(best, math.degrees(math.acos(max(-1.0, min(1.0, c)))))
    return best


def _mirrored(a, b):
    return a.get("hand", 0) * b.get("hand", 0) < 0


def how(a, b):
    """What differs from a to b, in plain words (b is the copy, a the one it is compared with)."""
    parts = []
    scale = b["size"] / a["size"]
    if abs(scale - 1) > 0.02:
        parts.append("scaled to %d%%" % round(scale * 100))
    sa = np.array(a["span"]) * scale
    sb = np.array(b["span"])
    tol = 0.03 * max(sb.max(), 1e-9)
    if _mirrored(a, b):
        parts.append("mirrored")        # a turn read off a mirror image's axes would mean nothing
    elif np.abs(sa - sb).max() > tol:
        if np.abs(np.sort(sa) - np.sort(sb)).max() <= tol:
            parts.append("turned 90°")
        else:
            deg = _turn(a, b)
            parts.append("turned about %d°" % (5 * round(deg / 5)) if deg >= 2.5 else "turned")
    if b["faces"] < 0.9 * a["faces"]:
        parts.append("fewer triangles")
    elif b["faces"] > 1.1 * a["faces"]:
        parts.append("more triangles")
    if not parts:
        return "Nearly the same shape"
    s = ", ".join(parts)
    return s[0].upper() + s[1:]


def only_moved(a, b):
    """True when b looks like a's very triangles at another place: the same shape, size, extent, way round
    and number of triangles (the moved key can miss when a coordinate's rounding tips over)."""
    return (not _mirrored(a, b) and compare(a, b) >= 0.999 and a["faces"] == b["faces"] and abs(b["size"] / a["size"] - 1) < 1e-3
            and max(abs(x - y) for x, y in zip(a["span"], b["span"])) < 0.02 and _turn(a, b) < 1.0)


def moved_how(low_a, low_b):
    """How far the copy was moved, in plain words."""
    dist = math.dist(low_a, low_b)
    if dist < 0.5:
        return "Same place, another file"
    if dist < 1:
        return "Moved less than 1 mm"
    return "Moved %d mm" % round(dist)
