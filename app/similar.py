"""Similar models: the closest by shape, from the signatures the duplicate finder's last scan kept.

Read only, and nothing leaves the site. The signatures (dupeshape.py) sit in dupesjob.MEMO; they are read once
into numpy arrays and again only when a scan rewrites the file, so one question is a single pass over arrays
however big the library is. A model the scan has not seen yet is signed on the spot when it is small.

"Similar" leaves out what is no news: copies of the model (same bytes, same mesh, same triangles moved).
"""
import json
import os
import threading

import numpy as np

import dupes
import dupeshape
import dupesjob
import library
import meshio
import tags
from config import AppError, ext_of

LIMIT = 12
PER_PROJECT = 3                  # so that one set of near-alike parts does not fill the row
# Weights of what differs. Far gentler on repeats than dupeshape.compare(), which asks "the same shape?" and so
# puts unlike shapes in no useful order.
WEIGHTS = (0.25, 0.5, 0.5, 0.7, 0.25, 0.3)      # one for each of _features() but the repeats
REPEATS = 0.1
SIGN_BYTES = 8 * 1024 * 1024     # a file the scan has not seen is read for its shape only up to this
_AXES, _REPEATS = 3, dupeshape.HARMONICS - 1

_lock = threading.Lock()
_table = None                    # (memo's stamp, _Table)


def _features(sigs):
    """What signatures are compared by: one array each, a row per signature, in the order of WEIGHTS; the
    repeats come last. All rows at once, so a big library's are ready quickly. The summed ones make a near
    miss by one bin count little."""
    n = len(sigs)
    hist = np.array([s["hist"] for s in sigs], np.float32).reshape(n, dupeshape.TILTS, dupeshape.BINS)
    step = dupeshape.RADIUS_MAX / dupeshape.BINS
    span = np.sort(np.array([s["span"] for s in sigs], np.float32).reshape(n, 3), axis=1)
    unset = [np.nan] * _REPEATS
    harm = np.array([[h if h is not None else unset for h in s["harm"]] for s in sigs], np.float32)
    return (hist.sum(axis=2),                                        # how square the surface faces the centre
            np.cumsum(hist.sum(axis=1), axis=1) * step,              # how far out it lies
            np.array([s["shape"] for s in sigs], np.float32).reshape(n, 2),     # proportions of its spread
            span[:, :2] / np.maximum(span[:, 2:], 1e-9),             # proportions of its bounding box
            hist.reshape(n, dupeshape.TILTS * dupeshape.BINS),       # both of the first two, together
            np.cumsum(hist, axis=2).reshape(n, dupeshape.TILTS * dupeshape.BINS) * step,
            harm.reshape(n, _AXES, _REPEATS))


class _Table:
    """The remembered signatures as arrays, one row per file that has one."""

    def __init__(self, memo):
        rows = [(rel, m) for rel, m in memo.items() if m.get("g")]
        self.paths = [rel for rel, _m in rows]
        self.row = {rel: i for i, rel in enumerate(self.paths)}
        self.same = [_same_keys(m) for _rel, m in rows]
        self.columns = _features([m["g"] for _rel, m in rows])

    def scores(self, features):
        """Every row against one model's features, higher is closer (1: the same)."""
        score = np.ones(len(self.paths), np.float32)
        for weight, column, own in zip(WEIGHTS, self.columns, features):
            score -= weight * np.abs(column - own).sum(axis=1)
        around = np.abs(self.columns[-1] - features[-1]).sum(axis=2)
        return score - REPEATS * np.nan_to_num(around, nan=0.0).max(axis=1)     # an axis one of them does not set: 0


def _same_keys(m):
    """What two files share when one is a copy of the other."""
    return {(kind, m[kind]) for kind in ("h", "k", "m") if m.get(kind)}


def _load():
    global _table
    try:
        st = os.stat(dupesjob.MEMO)
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    with _lock:
        if _table is None or _table[0] != stamp:
            try:
                with open(dupesjob.MEMO, encoding="utf-8") as f:
                    _table = (stamp, _Table(json.load(f)))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return None
        return _table[1]


def _project(rel):
    """The folder a model's neighbours sit in; "" at the top of the library."""
    folder = rel.rpartition("/")[0]
    head, _sep, last = folder.rpartition("/")
    return head if head and last.lower() == "source" else folder


def _sign(rel):
    """The signature of a file the scan has not seen, or None when it is too big or cannot be read."""
    ext = ext_of(rel)
    if ext not in dupes.SHAPE_EXT:
        return None
    try:
        disk, inner = library.resolve(rel)
        if not inner and os.path.getsize(disk) > SIGN_BYTES:
            return None
        data = library.read_bytes(rel)
        if len(data) > SIGN_BYTES:
            return None
        return dupeshape.signature(meshio.read_mesh(data, ext)[0])
    except (AppError, meshio.MeshError, ValueError, *dupes.READ_ERRORS):
        return None


def _there(rel):
    """The file's size and version when it is still in the library, else None."""
    try:
        disk, inner = library.resolve(rel)
        st = os.stat(disk)
        if inner:
            node = library.archive_tree(disk).get(inner.rpartition("/")[0])
            size = next((s for name, s, _f in node["files"] if name == inner.rpartition("/")[2]), None)
            return None if size is None else (size, library.version_of(rel))
        return st.st_size, f"{int(st.st_mtime)}-{st.st_size}"
    except (AppError, TypeError, *dupes.READ_ERRORS):
        return None


def similar(path, show_hidden=False, limit=LIMIT):
    """{"state": "ok" | "never" (no scan yet) | "unread" (this file's shape is not known), "items": [...]}"""
    path = str(path or "").strip("/")
    library.resolve(path)       # refuses a path outside the library
    table = _load()
    if table is None or not table.paths:
        return {"state": "never", "items": []}
    i = table.row.get(path)
    if i is None:
        sig = _sign(path)
        if sig is None:
            return {"state": "unread", "items": []}
        features, own = [col[0] for col in _features([sig])], set()
    else:
        features, own = [col[i] for col in table.columns], table.same[i]
    hidden = None if show_hidden else tags.overlay(library.get_index())
    score = table.scores(features)
    taken, per, items = set(own), {}, []
    for j in np.argsort(-score, kind="stable"):
        rel = table.paths[j]
        project = _project(rel)
        if rel == path or per.get(project, 0) >= PER_PROJECT:
            continue
        if table.same[j] & taken or (hidden and hidden.is_hidden(rel)):     # also what is in a hidden pack
            continue
        found = _there(rel)
        if found is None:
            continue
        taken |= table.same[j]
        if project:
            per[project] = per.get(project, 0) + 1
        items.append({"path": rel, "name": rel.rpartition("/")[2], "size": found[0], "v": found[1],
                      "score": round(float(score[j]), 3)})
        if len(items) >= limit:
            break
    return {"state": "ok", "items": items}
