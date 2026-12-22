"""A check before a model goes to the printer: GET /api/check. It only warns; nothing that is sent changes.

Rather silent than wrong: every test here has a margin, and a doubtful case gets no note. The mesh work runs in the
low-memory helper (meshjob.py), one at a time, and the answer is cached by file version, size, nozzle and bed.
"note.at" points are in the file's own coordinates, so the viewer can mark them however the part is turned.
"""
import hashlib
import json
import os
import threading
import zipfile
import io

import numpy as np

from config import BED, CACHE, MODEL_EXT, ext_of, log

CHECK_VERSION = 1
SAMPLES = 2000              # surface points measured for wall thickness
_GRID = 128
_lock = threading.Lock()
_running = set()
_one = threading.Semaphore(1)
MAX_WAITING = 24


# ------------------------------------------------------------------ Geometry (numpy only)
def _roots(n, a, b):
    """Union-find over n items joined by the pairs (a, b) -> each item's root."""
    parent = np.arange(n)
    while len(a):
        ra, rb = parent[a], parent[b]
        differ = ra != rb
        if not differ.any():
            break
        a, b, ra, rb = a[differ], b[differ], ra[differ], rb[differ]
        m = np.minimum(ra, rb)
        np.minimum.at(parent, ra, m)
        np.minimum.at(parent, rb, m)
        while True:
            up = parent[parent]
            if np.array_equal(up, parent):
                break
            parent = up
    return parent


def _weld(t):
    """Vertex ids (n, 3): corners at the same place get the same id."""
    v = t.reshape(-1, 3)
    lo = v.min(0)
    tol = max(float((v.max(0) - lo).max()) * 1e-6, 1e-4)
    q = np.round((v - lo) / tol).astype(np.int64)
    m = int(q.max()) + 1
    key = (q[:, 0] * m + q[:, 1]) * m + q[:, 2]
    del q
    _u, ids = np.unique(key, return_inverse=True)
    return ids.reshape(-1, 3), len(_u)


def _pieces(t):
    """Connected shells -> a shell number for every face."""
    f, nv = _weld(t)
    root = _roots(nv, np.concatenate([f[:, 0], f[:, 0]]), np.concatenate([f[:, 1], f[:, 2]]))
    _u, comp = np.unique(root[f[:, 0]], return_inverse=True)
    return comp.ravel()


def _touching(t, comp, ncomp, area):
    """Group number for every shell: shells whose surfaces come within a voxel or two of each other share one."""
    lo = t.reshape(-1, 3).min(0)
    cell = max(float((t.reshape(-1, 3).max(0) - lo).max()) / 256, 0.25)
    pts = [t.reshape(-1, 3)]
    who = [np.repeat(comp, 3)]
    edge = np.sqrt(((t - np.roll(t, 1, axis=1)) ** 2).sum(2)).max(1)
    big = np.nonzero(edge > cell)[0]
    if len(big):
        want = np.maximum(area[big] * 3 / cell ** 2, edge[big] * 2 / cell)
        want = np.ceil(want * min(1.0, 2_000_000 / want.sum())).astype(np.int64)
        i = np.repeat(big, want)
        rng = np.random.default_rng(1)
        r1, r2 = np.sqrt(rng.random(len(i))), rng.random(len(i))
        pts.append(t[i, 0] * (1 - r1)[:, None] + t[i, 1] * (r1 * (1 - r2))[:, None] + t[i, 2] * (r1 * r2)[:, None])
        who.append(comp[i])
    pts, who = np.concatenate(pts), np.concatenate(who)
    q = ((pts - lo) / cell).astype(np.int64) + 1
    del pts
    m = int(q.max()) + 2
    pairs = np.unique(((q[:, 0] * m + q[:, 1]) * m + q[:, 2]) * ncomp + who)
    del q, who
    key, c = pairs // ncomp, pairs % ncomp
    same = np.nonzero(key[1:] == key[:-1])[0]
    a, b = [c[same]], [c[same + 1]]
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                off = (dx * m + dy) * m + dz
                if off <= 0:
                    continue
                j = np.minimum(np.searchsorted(key, key + off), len(key) - 1)
                hit = (key[j] == key + off) & (c[j] != c)
                a.append(c[hit])
                b.append(c[j[hit]])
    return _roots(ncomp, np.concatenate(a), np.concatenate(b))


def _inside(point, tris):
    """True when a ray going up from point crosses these faces an odd number of times."""
    p = point + np.array([1.37e-4, 2.11e-4, 0.0])
    x, y = tris[:, :, 0], tris[:, :, 1]
    near = (x.min(1) <= p[0]) & (x.max(1) >= p[0]) & (y.min(1) <= p[1]) & (y.max(1) >= p[1])
    s = tris[near]
    if not len(s):
        return False
    a, e1, e2 = s[:, 0], s[:, 1] - s[:, 0], s[:, 2] - s[:, 0]
    det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    ok = np.abs(det) > 1e-12
    a, e1, e2, det = a[ok], e1[ok], e2[ok], det[ok]
    dx, dy = p[0] - a[:, 0], p[1] - a[:, 1]
    u = (dx * e2[:, 1] - dy * e2[:, 0]) / det
    v = (e1[:, 0] * dy - e1[:, 1] * dx) / det
    hit = (u >= 0) & (v >= 0) & (u + v <= 1) & (a[:, 2] + u * e1[:, 2] + v * e2[:, 2] > p[2])
    return bool(np.count_nonzero(hit) % 2)


def _floating(t, comp, area):
    """[(face, corner)] of the lowest point of every group of shells that hangs in the air."""
    ncomp = int(comp.max()) + 1
    if ncomp < 2 or ncomp > 5000:       # thousands of shells is a broken mesh, not thousands of loose parts
        return []
    group = _touching(t, comp, ncomp, area)[comp]
    order = np.argsort(group, kind="stable")
    starts = np.nonzero(np.r_[True, group[order][1:] != group[order][:-1]])[0]
    z0 = float(t[:, :, 2].min())
    out = []
    for faces in np.split(order, starts[1:]):
        v = t[faces]
        if v[:, :, 2].min() - z0 < 0.6 or np.ptp(v.reshape(-1, 3), axis=0).max() < 2.0:
            continue
        low = int(np.argmin(v[:, :, 2]))
        face, corner = int(faces[low // 3]), low % 3
        if len(out) < 20:               # a shell wholly inside another (a cavity, a buried peg) is held
            others = np.ones(len(t), dtype=bool)
            others[faces] = False
            if _inside(t[face, corner], t[others]):
                continue
        out.append((face, corner))
    return out


def _little_contact(t, area, nz):
    z = t[:, :, 2]
    z0 = z.min()
    height = float(z.max() - z0)
    if height < 8:
        return False
    low = z - z0 < 0.3
    flat = low.all(1)
    contact = float((area[flat] * np.abs(nz[flat])).sum())
    if contact >= (40 if height >= 60 else 15):
        return False
    # a mesh with no bottom face at all has an open rim there, and a slicer closes it: stay silent
    band = np.nonzero(low.sum(1) >= 2)[0]
    if not len(band):
        return True
    f, _n = _weld(t)
    rows = []
    for i, j in ((0, 1), (1, 2), (2, 0)):
        keep = band[low[band, i] & low[band, j]]
        rows.append(np.sort(np.stack([f[keep, i], f[keep, j]], 1), axis=1))
    rows = np.concatenate(rows)
    if not len(rows):
        return True
    _u, count = np.unique(rows, axis=0, return_counts=True)
    return int(np.count_nonzero(count == 1)) < 3


def _expand(counts):
    """For items with these counts: (item index, running number within the item) of every entry."""
    item = np.repeat(np.arange(len(counts)), counts)
    return item, np.arange(int(counts.sum())) - np.repeat(np.cumsum(counts) - counts, counts)


def _thin(t, normal, area, limit):
    """(share of the surface with its opposite side nearer than limit, the sample faces and barycentrics there)."""
    total = float(area.sum())
    if total <= 0:
        return 0.0, [], []
    rng = np.random.default_rng(0)
    cum = np.cumsum(area)
    face = np.minimum(np.searchsorted(cum, rng.random(SAMPLES) * cum[-1]), len(t) - 1)
    r1, r2 = np.sqrt(rng.random(SAMPLES)), rng.random(SAMPLES)
    bary = np.stack([1 - r1, r1 * (1 - r2), r1 * r2], 1)
    d = -normal[face]
    o = (t[face] * bary[:, :, None]).sum(1) + d * 1e-4

    lo = t.reshape(-1, 3).min(0)
    cell = max(float((t.reshape(-1, 3).max(0) - lo).max()) / _GRID, limit * 1.5)
    end = o + d * limit
    s0 = np.clip(((np.minimum(o, end) - lo) / cell).astype(np.int64), 0, _GRID)
    s1 = np.clip(((np.maximum(o, end) - lo) / cell).astype(np.int64), 0, _GRID)
    size = _GRID + 1
    span = s1 - s0 + 1
    who, k = _expand(span.prod(1))
    sx, sy = span[who, 0], span[who, 1]
    cells = s0[who] + np.stack([k % sx, k // sx % sy, k // (sx * sy)], 1)
    skey = (cells[:, 0] * size + cells[:, 1]) * size + cells[:, 2]
    order = np.argsort(skey, kind="stable")
    skey, swho = skey[order], who[order]

    seen = np.zeros((size + 1,) * 3, dtype=np.int32)
    seen[cells[:, 0] + 1, cells[:, 1] + 1, cells[:, 2] + 1] = 1
    for axis in range(3):
        np.cumsum(seen, axis=axis, out=seen)

    hit = np.zeros(SAMPLES, dtype=bool)

    def test(ti, si):
        a = t[ti, 0]
        e1, e2 = t[ti, 1] - a, t[ti, 2] - a
        dd = d[si]
        p = np.cross(dd, e2)
        det = (e1 * p).sum(1)
        ok = np.abs(det) > 1e-12
        inv = np.divide(1.0, det, out=np.zeros_like(det), where=ok)
        s = o[si] - a
        u = (s * p).sum(1) * inv
        q = np.cross(s, e1)
        v = (dd * q).sum(1) * inv
        far = (e2 * q).sum(1) * inv
        # only a face that looks back the other way makes a wall; the two sides of a sharp edge do not
        wall = (normal[ti] * dd).sum(1) > 0.94          # within 20 degrees of parallel
        got = ok & wall & (u >= 0) & (v >= 0) & (u + v <= 1) & (far > 0) & (far <= limit)
        hit[si[got]] = True

    step = 100_000
    for start in range(0, len(t), step):
        part = t[start:start + step]
        a0 = np.clip(((part.min(1) - lo) / cell).astype(np.int64), 0, _GRID)
        a1 = np.clip(((part.max(1) - lo) / cell).astype(np.int64), 0, _GRID) + 1
        x0, y0, z0 = a0.T
        x1, y1, z1 = a1.T
        inside = (seen[x1, y1, z1] - seen[x0, y1, z1] - seen[x1, y0, z1] - seen[x1, y1, z0]
                  + seen[x0, y0, z1] + seen[x0, y1, z0] + seen[x1, y0, z0] - seen[x0, y0, z0])
        span = a1 - a0
        cnt = span.prod(1)
        small = np.nonzero((inside > 0) & (cnt <= 64))[0]
        if len(small):
            item, k = _expand(cnt[small])
            ti = small[item]
            sx, sy = span[ti, 0], span[ti, 1]
            c = a0[ti] + np.stack([k % sx, k // sx % sy, k // (sx * sy)], 1)
            key = (c[:, 0] * size + c[:, 1]) * size + c[:, 2]
            left = np.searchsorted(skey, key, "left")
            many = np.searchsorted(skey, key, "right") - left
            item, k = _expand(many)
            pt, ps = ti[item] + start, swho[left[item] + k]
            for i in range(0, len(pt), 400_000):
                test(pt[i:i + 400_000], ps[i:i + 400_000])
        large = np.nonzero((inside > 0) & (cnt > 64))[0]
        for i in range(0, len(large), 100):
            ti = large[i:i + 100] + start
            test(np.repeat(ti, SAMPLES), np.tile(np.arange(SAMPLES), len(ti)))
    at = np.nonzero(hit)[0]
    return len(at) / SAMPLES, face[at], bary[at]


def _spread(points, n=5):
    """Up to n of these points, far from each other."""
    if len(points) <= n:
        return points
    picked = [0]
    far = ((points - points[0]) ** 2).sum(1)
    while len(picked) < n:
        i = int(far.argmax())
        picked.append(i)
        far = np.minimum(far, ((points - points[i]) ** 2).sum(1))
    return points[picked]


def _fit_percent(ext, scale, bed):
    x, y, z = (max(float(v), 1e-9) for v in ext)
    flat = max(min(bed[0] / x, bed[1] / y), min(bed[0] / y, bed[1] / x))
    return int(scale * min(flat, bed[2] / z))


def _too_big(ext, bed):
    x, y, z = ext
    flat = (x <= bed[0] + 0.5 and y <= bed[1] + 0.5) or (x <= bed[1] + 0.5 and y <= bed[0] + 0.5)
    return not (flat and z <= bed[2] + 0.5)


def _mm(v):
    return f"{v:.1f}".rstrip("0").rstrip(".") if v < 10 else f"{v:.0f}"


def check_mesh(orig, placed, *, scale=100.0, bed=BED, nozzle=0.4, figure=False, arranged=False, turned=False):
    """Notes for a part. orig: its faces as in the file (n,3,3); placed: the same faces, in the same order, scaled
    and turned the way they would be sent. arranged: a saved slicer project, which may hold several plates.
    turned: Send would not print it the way the file has it."""
    t = np.asarray(placed, dtype=np.float64)
    if not len(t) or not np.isfinite(t).all():
        return []
    orig = np.asarray(orig)

    def point(face, bary):
        return [round(float(v), 3) for v in (orig[face] * np.asarray(bary)[:, None]).sum(0)]

    ext = np.ptp(t.reshape(-1, 3), axis=0)
    if ext.max() < 5:
        x, y, z = (_mm(v) for v in ext)
        return [{"kind": "tiny", "at": [],
                 "text": f"Only {x} × {y} × {z} mm at this size. It may have been saved in inches or metres."}]

    cr = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    twice = np.linalg.norm(cr, axis=1)
    area = twice / 2
    normal = cr / np.maximum(twice, 1e-12)[:, None]
    if float((t[:, 0] * cr).sum()) < 0:     # wound inside out
        normal = -normal
    del cr, twice
    comp = _pieces(t)
    notes = []

    if _too_big(ext, bed):
        pieces_fit = False
        if arranged and comp.max() > 0:
            pieces_fit = all(not _too_big(np.ptp(t[comp == i].reshape(-1, 3), axis=0), bed)
                             for i in range(min(int(comp.max()) + 1, 200)))
        if not pieces_fit:
            pct = _fit_percent(ext, scale, bed)
            size = f"{bed[0]:g} × {bed[1]:g} × {bed[2]:g} mm"
            fits = f" It fits at {pct} % or smaller." if pct >= 1 else ""
            notes.append({"kind": "size", "at": [], "text": f"Too big for the printer ({size}) at this size.{fits}"})

    loose = _floating(t, comp, area)
    if loose:
        what = "A piece is floating in the air: it needs" if len(loose) == 1 else \
            f"{len(loose)} pieces are floating in the air: they need"
        out = "comes out loose." if len(loose) == 1 else "come out loose."
        notes.append({"kind": "floating", "text": f"{what} supports and {out}",
                      "at": [point(f, np.eye(3)[c]) for f, c in loose[:5]]})

    share, faces, bary = _thin(t, normal, area, nozzle * 0.9)
    if share >= 0.015:
        if share >= 0.3:
            what = "Much of this model is"
        else:
            what = "Some fine parts are" if figure else "Some walls are"
        pts = np.array([point(f, b) for f, b in zip(faces, bary)])
        notes.append({"kind": "thin", "at": _spread(pts).tolist(),
                      "text": f"{what} thinner than the {nozzle:g} mm nozzle can print cleanly at this size."})

    if _little_contact(t, area, normal[:, 2]):
        low = int(np.argmin(t[:, :, 2]))
        what = "The way Send would turn it, very little" if turned else "Very little of it"
        notes.append({"kind": "base", "at": [point(low // 3, np.eye(3)[low % 3])],
                      "text": f"{what} touches the bed, so it may come loose while printing."})
    return notes


# ------------------------------------------------------------------ The helper's side
def child(req):
    """Read the model, place it as Send would, check it and write the answer to the cache."""
    import meshio
    from library import read_bytes
    from queue_service import orient

    data = read_bytes(req["rel"])
    ext = ext_of(req["rel"])
    tris, _slots, _pal = meshio.read_mesh(data, ext)
    figure, scale = bool(req["figure"]), float(req["scale"])
    arranged = False
    if not figure and ext == ".3mf":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                json.loads(z.read("Metadata/project_settings.config"))
            arranged = True
        except Exception:
            pass
    del data, _slots, _pal
    tris = np.asarray(tris, dtype=np.float32)
    placed = tris * np.float32(scale / 100.0)
    turned = False
    if len(tris) and not figure and not arranged:
        placed, _over, how = orient(placed)
        turned = how != "as the file has it"
    notes = check_mesh(tris, placed, scale=scale, bed=req["bed"], nozzle=float(req["nozzle"]), figure=figure,
                       arranged=arranged, turned=turned)
    _write(req["out"], {"state": "ready", "notes": notes})
    return {"faces": len(tris)}


def _write(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.replace(tmp, path)


# ------------------------------------------------------------------ The site's side
def _job(rel, out, kw):
    import media
    try:
        with _one:
            media.run_child("check", rel, remember=False, out=out, **kw)
    except Exception as e:     # too big, unreadable, too slow: say nothing about this one
        log(f"print check skipped: {rel}: {e!r}"[:300])
        try:
            _write(out, {"state": "skipped", "notes": []})
        except OSError:
            pass
    finally:
        with _lock:
            _running.discard(out)


def check(path, scale=100):
    """{"state": "ready" | "working" | "skipped", "notes": [...]}. The first call starts the work."""
    import media
    import settings
    from library import version_of
    from queue_estimate import _fine_nozzle

    path = str(path or "").strip("/")
    skipped = {"state": "skipped", "notes": []}
    if ext_of(path) not in MODEL_EXT:
        return skipped
    try:
        sc = round(max(1.0, min(float(scale or 100), 2000.0)), 1)
    except (TypeError, ValueError):
        sc = 100.0
    version = version_of(path)          # NotFound for a path that is not there
    figure = settings.is_minis(path)
    nozzle = 0.2 if figure and _fine_nozzle() else 0.4
    key = hashlib.sha1(json.dumps([CHECK_VERSION, path, version, sc, nozzle, figure, BED]).encode()).hexdigest()
    out = os.path.join(CACHE, "check", key + ".json")
    try:
        with open(out, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        pass
    if media.is_refused(path):
        return skipped
    with _lock:
        if out not in _running and len(_running) < MAX_WAITING:
            _running.add(out)
            kw = {"scale": sc, "figure": figure, "nozzle": nozzle, "bed": BED}
            threading.Thread(target=_job, args=(path, out, kw), daemon=True).start()
    return {"state": "working", "notes": []}
