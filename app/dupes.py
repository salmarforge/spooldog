"""Finding duplicate models in the library: same size, same bytes, identical mesh.

Part 1 of the duplicate finder: the three cheap checks. Nothing here ever moves, renames or deletes
a file. find_duplicates(root) walks the library - models, the models inside zip packs, and G-code;
pictures, PDFs and other files are ignored - and returns

    {"groups": [{"tier": "exact"|"mesh", "files": [library-relative paths], "bytes": n}, ...],
     "skipped": [{"file": path, "reason": why it could not be read}, ...],
     "files": how many files were looked at}

fast to slow, the order the whole feature uses:

1. size - a file whose size no other file shares cannot be a byte copy of anything, so its content
   is never read for hashing (it is still compared as a mesh);
2. exact bytes - a sha256 over the content, read in chunks, which matches a model inside a zip pack
   against a loose copy of it too ("pack.zip/model.stl");
 3. identical mesh - a fingerprint of the triangles themselves (coordinates rounded to 0.01 mm and
    packed into one number per vertex, every triangle written with its vertices sorted, then all the
    triangles sorted, then hashed)
   through the site's own mesh reader, so a model re-exported as OBJ or as a text STL still matches
   the original even though the bytes around those triangles are different. 3MF and AMF join the
   mesh tier in part 2; here they are byte-compared like everything else.

Then the Likely tiers (dupeshape.py), never sure enough to delete by themselves:
 4. same triangles, moved - the identical-mesh key after taking away the position, which also reads 3MF and
    AMF projects (a slicer re-centres a model on its bed);
 5. same shape - turned, rescaled or re-meshed, compared by a shape signature within cheap buckets.
   Copies already in an exact or mesh group stand for one file here, so a pair is never reported twice:

    {"tier": "moved", "files": [...], "bytes": n, "how": "Moved 120 mm"}
    {"tier": "shape", "files": [...], "bytes": n, "how": "Turned 90°", "score": 0.99}

   "how" says how the other files differ from the oldest one. fast_shape (the setting dupes_fast_shape)
   signs a large 3MF from part of its triangles.

extra is a list of (name, folder) for the folders that are only read (sources.py): each is walked after the
library, its files are named "<name>/<path>" like everywhere else on the site, and in the Likely tiers a copy
in the library stands for a set of known copies ahead of one in such a folder.

Each file is opened once - only a model too big for the mesh reader is opened again, streamed in
chunks for the byte check - and only when a comparison can still use it. progress(done, total)
is called for every file looked at, the cheap ones first, so a later page can show a bar and stop a
scan by raising from the callback. A pack that cannot be read at all, or one whose member is locked
with a password or damaged, reports that member under "skipped" and the rest of the library is still
scanned. An exact group's "bytes" is the size every file in it shares; a mesh group's is the biggest
file in it. Mesh fingerprints are not cached yet: one scan reads every STL and OBJ once.
"""
import contextlib
import hashlib
import lzma
import math
import os
import time
import zipfile
import zlib

import numpy as np

import dupeshape
import meshio
from config import MAX_MODEL_BYTES, MODEL_EXT, GCODE_EXT, ext_of, is_junk
from names import odd_name

EMPTY = "This file is empty."
CHUNK = 1 << 20                       # files are read this big, never all at once
MESH_EXT = frozenset({".stl", ".obj"})          # the mesh tier of part 1
SHAPE_EXT = MESH_EXT | {".3mf", ".amf"}         # the Likely tiers also read slicer projects
MESH_SCALE = 100                      # mesh fingerprints round coordinates to 0.01 mm
MESH_COORD_MAX = (1 << 20) - 1        # packed vertices need |mm x 100| under this (about 10 m)
# everything a read can fail with, including the errors reading one file out of a pack raises:
# a locked member (RuntimeError), a compression method we cannot read (NotImplementedError), damaged
# deflate data (zlib.error), a member cut short (EOFError) and damaged lzma data (lzma.LZMAError).
# bz2 and zlib members report damage as OSError.
READ_ERRORS = (OSError, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError,
               zlib.error, EOFError, lzma.LZMAError)


@contextlib.contextmanager
def _open_member(pack, member):
    """One file out of a pack, with the pack itself closed alongside it instead of on garbage collection."""
    z = zipfile.ZipFile(pack)
    try:
        with z.open(member) as fh:
            yield fh
    finally:
        z.close()


class _File:
    """One file the scan considers: a loose file, or one inside a zip pack (path is then the pack)."""

    __slots__ = ("rel", "size", "ext", "path", "member", "mesh", "shape", "sha", "mtime", "moved", "low", "sig",
                 "extra")

    def __init__(self, rel, size, path, member=None, mtime=0.0):
        self.rel = rel
        self.size = size
        self.path = path
        self.member = member
        self.mtime = mtime
        self.ext = ext_of(member or path)
        self.mesh = self.ext in MESH_EXT
        self.shape = self.ext in SHAPE_EXT
        self.sha = None
        self.moved = self.low = self.sig = None
        self.extra = False                # in a folder that is only read, not in the library itself

    def open(self):
        if self.member is None:
            return open(self.path, "rb")
        return _open_member(self.path, self.member)


def _reason(err):
    """A short plain-words reason for a file or pack that could not be read."""
    if isinstance(err, meshio.MeshTooLarge):
        return "This model is too big to open here."
    if isinstance(err, meshio.MeshError):
        said = str(err)
        return said if said in (meshio.DAMAGED, meshio.NO_MODEL) else "This model can't be read: " + said
    if isinstance(err, zipfile.BadZipFile):
        return "This pack can't be opened."
    if isinstance(err, zipfile.LargeZipFile):
        return "This pack has too many files to open here."
    if isinstance(err, EOFError):
        return "This pack is damaged: the file inside it is cut off."
    if isinstance(err, (zlib.error, lzma.LZMAError)):
        return "This pack is damaged."
    if isinstance(err, NotImplementedError):
        return "This pack uses a kind of packing this site can't read."
    if isinstance(err, RuntimeError):
        return "This model is locked with a password."
    if isinstance(err, OSError):
        return "This file can't be read: " + (str(err) or err.__class__.__name__)
    return "This file can't be read: " + str(err)


# ---------------------------------------------------------------- which files to look at
def _zip_time(info, pack):
    """A pack member's own date as a time, else the pack's."""
    try:
        return time.mktime(tuple(info.date_time) + (0, 0, -1))
    except (ValueError, OverflowError):
        return os.stat(pack).st_mtime


def _add_file(out, skipped, full, rel):
    """A loose file: a model or G-code becomes a candidate; a zip pack is opened for its contents."""
    ext = ext_of(rel)
    if ext == ".zip":
        try:
            with zipfile.ZipFile(full) as z:
                for info in z.infolist():
                    if info.is_dir() or ext_of(info.filename) not in MODEL_EXT | GCODE_EXT:
                        continue
                    if not info.file_size:
                        skipped.append({"file": rel + "/" + info.filename, "reason": EMPTY})
                        continue
                    out.append(_File(rel + "/" + info.filename, info.file_size, full, info.filename,
                                     _zip_time(info, full)))
        except READ_ERRORS as e:
            skipped.append({"file": rel, "reason": _reason(e)})
        return
    if ext in MODEL_EXT | GCODE_EXT:
        st = os.stat(full)
        if not st.st_size:
            skipped.append({"file": rel, "reason": EMPTY})      # two empty files are not copies of a model
            return
        out.append(_File(rel, st.st_size, full, mtime=st.st_mtime))
    # anything else (pictures, PDFs, notes, packs that are not zips) is not compared at all


def _walk_tree(root, name="", leave=()):
    """(candidates, skipped) of one folder: the library, or an extra folder whose paths start with its name.
    leave: folders right under root that are not looked into."""
    out, skipped = [], []
    prefix = name + "/" if name else ""

    def unreadable(err):
        rel = os.path.relpath(err.filename or root, root).replace(os.sep, "/")
        rel = name if rel in (".", "") else prefix + rel
        if rel and not rel.startswith(".."):
            skipped.append({"file": rel,
                            "reason": "This folder can't be opened." if isinstance(err, PermissionError)
                            else "This folder can't be read."})

    for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not odd_name(d))
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        if not rel_dir:
            dirnames[:] = [d for d in dirnames if d not in leave]
        for fn in sorted(filenames):
            if is_junk(fn):
                continue
            rel = prefix + (rel_dir + "/" + fn).strip("/")
            full = os.path.join(dirpath, fn)
            try:
                os.stat(full)
            except OSError as e:
                skipped.append({"file": rel, "reason": _reason(e)})
                continue
            _add_file(out, skipped, full, rel)
    return out, skipped


def _walk(root, files, extra=()):
    """(candidates, skipped). files=None walks the whole library and the extra folders, otherwise only those
    paths of the library."""
    if files is None:
        # a library folder with an extra folder's name is hidden behind it everywhere on the site
        out, skipped = _walk_tree(root, leave={name for name, _path in extra})
        for name, path in extra:
            more, bad = _walk_tree(os.path.realpath(path), name)
            for f in more:
                f.extra = True
            out += more
            skipped += bad
        return out, skipped

    out, skipped = [], []

    for given in files:
        rel = str(given).replace(os.sep, "/").strip("/")
        if not rel:
            continue
        full = os.path.join(root, rel)
        if os.path.isfile(full):
            _add_file(out, skipped, full, rel)
            continue
        # a path into a pack ("<pack>.zip/<name>"): find the pack, then that member
        parts = rel.split("/")
        for i in range(len(parts) - 1, 0, -1):
            pack = os.path.join(root, *parts[:i])
            if not (os.path.isfile(pack) and ext_of(parts[i - 1]) == ".zip"):
                continue
            member = "/".join(parts[i:])
            try:
                with zipfile.ZipFile(pack) as z:
                    info = z.getinfo(member)
            except KeyError:
                skipped.append({"file": rel, "reason": "That file is not in the pack."})
            except READ_ERRORS as e:
                skipped.append({"file": rel, "reason": _reason(e)})
            else:
                out.append(_File(rel, info.file_size, pack, member, _zip_time(info, pack)))
            break
        else:
            skipped.append({"file": rel, "reason": "There is no such file here."})
    return out, skipped


# ---------------------------------------------------------------- reading
def _sha(f):
    """sha256 of a file's content, read in chunks."""
    h = hashlib.sha256()
    with f.open() as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _bytes_of(f):
    """A file's bytes, for the mesh reader, never more than the site's model limit."""
    buf = bytearray()
    with f.open() as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            buf += chunk
            if len(buf) > MAX_MODEL_BYTES:
                raise meshio.MeshTooLarge("over the model size limit")
    return bytes(buf)


# ---------------------------------------------------------------- the mesh fingerprint
def _mesh_key(tris):
    """sha256 of the triangles themselves, so one model matches whatever file it sits in: coordinates
    rounded to 0.01 mm and packed into one number per vertex, every triangle written with its three
    vertices sorted, then all the triangles sorted. The same triangles in another order, or wound the
    other way round, give the same key; a moved vertex does not. None when a coordinate is not a number
    or is beyond what the packing holds."""
    q = np.rint(np.asarray(tris, dtype=np.float64) * MESH_SCALE)
    if q.ndim != 3 or q.shape[1:] != (3, 3) or not q.shape[0]:
        return None
    if not np.isfinite(q).all() or np.abs(q).max() > MESH_COORD_MAX:
        return None
    q = q.astype(np.int64) + MESH_COORD_MAX + 1
    key = (q[:, :, 0] << 42) | (q[:, :, 1] << 21) | q[:, :, 2]
    tri = np.sort(key, axis=1)
    tri = tri[np.lexsort((tri[:, 2], tri[:, 1], tri[:, 0]))]
    return hashlib.sha256(tri.reshape(-1).tobytes()).hexdigest()


# ---------------------------------------------------------------- the scan
def _how_signed(fast):
    return "%d%s" % (dupeshape.VERSION, "-fast" if fast else "")


def _remembered(memo, f, fast):
    """What memo holds for f when f has not changed since (same size, time and way of comparing), else None."""
    m = memo.get(f.rel) if memo is not None else None
    if m and m.get("s") == f.size and m.get("t") == f.mtime and m.get("v") == _how_signed(fast):
        return m
    return None


def find_duplicates(root, files=None, progress=None, fast_shape=True, memo=None, extra=()):
    """Groups of copies among the files under root and the extra folders; see the module docstring. A file that cannot be
    read is reported under "skipped" with a reason instead of raising.

    memo: a dict kept between scans (dupesjob.py stores it in the cache folder). It remembers each file's
    hash, mesh keys and shape signature by path, size and time, so a re-scan only reads the files that
    changed; on return it holds exactly the files of this scan."""
    seen = {}
    cands, skipped = _walk(os.path.realpath(root), files, extra)
    by_size = {}
    for f in cands:
        by_size.setdefault(f.size, []).append(f)
    total = len(cands)
    done = 0

    def step():
        nonlocal done
        done += 1
        if progress is not None:
            progress(done, total)

    if progress is not None:
        progress(done, total)

    exact = {}
    mesh = {}
    for f in cands:
        same_size = len(by_size[f.size]) > 1
        if not (same_size or f.shape):
            step()      # a size nobody else shares, and not a mesh: nothing to read
            continue
        fast = fast_shape and f.ext == ".3mf"
        m = _remembered(memo, f, fast)
        if m is not None and (m.get("h") or not same_size):
            f.sha = m.get("h")
            if f.sha:
                exact.setdefault((f.size, f.sha), []).append(f)
            if m.get("k"):
                mesh.setdefault(m["k"], []).append(f)
            f.moved, f.low, f.sig = m.get("m"), m.get("l"), m.get("g")
            seen[f.rel] = m
            step()
            continue
        data = None
        too_big = None
        parsed = False
        key = None
        if m is not None:
            pass        # only its hash is missing: hashed below without reading the mesh again
        elif f.shape:
            try:
                data = _bytes_of(f)     # the mesh tier needs the bytes; hashing reuses them
            except meshio.MeshTooLarge as e:
                too_big = e             # hashed in chunks below, no mesh key
            except READ_ERRORS as e:
                skipped.append({"file": f.rel, "reason": _reason(e)})
                step()
                continue
        if same_size:
            try:
                f.sha = hashlib.sha256(data).hexdigest() if data is not None else _sha(f)
                exact.setdefault((f.size, f.sha), []).append(f)
            except READ_ERRORS as e:
                skipped.append({"file": f.rel, "reason": _reason(e)})
        if m is not None:
            if f.sha:
                seen[f.rel] = dict(m, h=f.sha)
            if m.get("k"):
                mesh.setdefault(m["k"], []).append(f)
            f.moved, f.low, f.sig = m.get("m"), m.get("l"), m.get("g")
        elif data is not None:
            try:
                tris, _slots, _palette = meshio.read_mesh(data, f.ext)
                data = None
                key = _mesh_key(tris) if f.mesh else None
                if f.mesh and key is None:
                    skipped.append({"file": f.rel,
                                    "reason": "Its coordinates are outside what can be compared."})
                elif key is not None:
                    mesh.setdefault(key, []).append(f)
                f.moved, f.low = dupeshape.moved_key(tris, _mesh_key)
                f.sig = dupeshape.signature(tris, fast=fast)
                del tris
                parsed = True
            except (meshio.MeshError, ValueError) as e:
                skipped.append({"file": f.rel, "reason": _reason(e)})
        elif too_big is not None:
            skipped.append({"file": f.rel, "reason": _reason(too_big)})
        if parsed or (not f.shape and f.sha):
            seen[f.rel] = {"s": f.size, "t": f.mtime, "v": _how_signed(fast), "h": f.sha, "k": key,
                           "m": f.moved, "l": f.low, "g": f.sig}
        step()

    if memo is not None:
        memo.clear()
        memo.update(seen)

    groups = [{"tier": "exact", "files": sorted(f.rel for f in same), "bytes": size}
              for (size, _h), same in exact.items() if len(same) > 1]
    for same in mesh.values():
        # files already reported as byte copies collapse to one representative, so a model, a copy of
        # it and its re-export come back as one exact group and one mesh group, not three
        keep, seen = [], set()
        for f in same:
            if f.sha is not None:
                if (f.size, f.sha) in seen:
                    continue
                seen.add((f.size, f.sha))
            keep.append(f)
        if len(keep) > 1:
            groups.append({"tier": "mesh", "files": sorted(f.rel for f in keep),
                           "bytes": max(f.size for f in keep)})
    groups += _likely(cands, groups)
    order = {"exact": 0, "mesh": 1, "moved": 2, "shape": 3}
    groups.sort(key=lambda g: (order[g["tier"]], -g["bytes"], g["files"][0]))
    return {"groups": groups, "skipped": skipped, "files": total}


# ---------------------------------------------------------------- the Likely tiers
class _Sets:
    """Union-find over files: which ones are already known to be copies of each other."""

    def __init__(self):
        self.up = {}

    def top(self, x):
        while self.up.get(x, x) != x:
            self.up[x] = self.up.get(self.up[x], self.up[x])
            x = self.up[x]
        return x

    def join(self, a, b):
        a, b = self.top(a), self.top(b)
        if a != b:
            self.up[b] = a


def _first(fs):
    """The file the others are described against: one in the library itself, the oldest, the shortest path."""
    return min(fs, key=lambda f: (f.extra, f.mtime, len(f.rel), f.rel))


def _reps(fs, sets):
    """One file per set of known copies (see _first)."""
    by = {}
    for f in fs:
        by.setdefault(sets.top(f.rel), []).append(f)
    return [_first(same) for same in by.values()]


def _likely(cands, groups):
    """The moved and shape groups (see the module docstring), never repeating a pair already grouped."""
    sets = _Sets()
    for g in groups:
        for p in g["files"][1:]:
            sets.join(g["files"][0], p)
    out = []
    moved = {}
    for f in cands:
        if f.moved:
            moved.setdefault(f.moved, []).append(f)
    for same in moved.values():
        keep = _reps(same, sets)
        if len(keep) < 2:
            continue
        ref = _first(keep)
        far = max(keep, key=lambda f: math.dist(ref.low, f.low))
        out.append({"tier": "moved", "files": sorted(f.rel for f in keep), "bytes": max(f.size for f in keep),
                    "how": dupeshape.moved_how(ref.low, far.low)})
        for f in keep[1:]:
            sets.join(keep[0].rel, f.rel)

    # shape: the oldest file not yet in a group is a group's centre, and every later file alike enough to
    # it (not merely to another member) joins it, so a row of slowly changing models never chains into one
    shaped = sorted(_reps([f for f in cands if f.sig], sets), key=lambda f: (f.mtime, len(f.rel), f.rel))
    if not shaped:
        return out
    hist, prop = dupeshape.table([f.sig for f in shaped])
    cells = {}
    for i, f in enumerate(shaped):
        cells.setdefault(dupeshape.bucket(f.sig), []).append(i)
    cells = {c: np.array(ix) for c, ix in cells.items()}
    taken = np.zeros(len(shaped), dtype=bool)
    for i, ref in enumerate(shaped):
        if taken[i]:
            continue
        near = [cells[c] for c in dupeshape.near(dupeshape.bucket(ref.sig)) if c in cells]
        cand = np.concatenate(near)
        cand = cand[(cand > i) & ~taken[cand]]
        if not cand.size:
            continue
        cand = cand[dupeshape.rough(hist, prop, i, cand) >= dupeshape.SHAPE_MIN]
        alike = [(int(j), dupeshape.compare(ref.sig, shaped[j].sig)) for j in cand]
        alike = [(j, sc) for j, sc in alike if sc >= dupeshape.SHAPE_MIN]
        if not alike:
            continue
        taken[i] = True
        for j, _sc in alike:
            taken[j] = True
        same = [shaped[j] for j, _sc in alike]
        names = sorted([ref.rel] + [f.rel for f in same])
        size = max(f.size for f in same + [ref])
        if all(dupeshape.only_moved(ref.sig, f.sig) for f in same):
            far = max(same, key=lambda f: math.dist(ref.sig["low"], f.sig["low"]))
            out.append({"tier": "moved", "files": names, "bytes": size,
                        "how": dupeshape.moved_how(ref.sig["low"], far.sig["low"])})
            continue
        hows = list(dict.fromkeys(dupeshape.how(ref.sig, f.sig) for f in same))
        out.append({"tier": "shape", "files": names, "bytes": size,
                    "how": "; ".join(hows), "score": round(min(sc for _j, sc in alike), 3)})
    return out
