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
import os
import zipfile
import zlib

import numpy as np

import meshio
from config import MAX_MODEL_BYTES, MODEL_EXT, GCODE_EXT, ext_of, is_junk

CHUNK = 1 << 20                       # files are read this big, never all at once
MESH_EXT = frozenset({".stl", ".obj"})          # the mesh tier of part 1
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

    __slots__ = ("rel", "size", "ext", "path", "member", "mesh", "sha")

    def __init__(self, rel, size, path, member=None):
        self.rel = rel
        self.size = size
        self.path = path
        self.member = member
        self.ext = ext_of(member or path)
        self.mesh = self.ext in MESH_EXT
        self.sha = None

    def open(self):
        if self.member is None:
            return open(self.path, "rb")
        return _open_member(self.path, self.member)


def _reason(err):
    """A short plain-words reason for a file or pack that could not be read."""
    if isinstance(err, meshio.MeshTooLarge):
        return "This model is too big to open here."
    if isinstance(err, meshio.MeshError):
        return "This model can't be read: " + str(err)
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
def _add_file(out, skipped, full, rel):
    """A loose file: a model or G-code becomes a candidate; a zip pack is opened for its contents."""
    ext = ext_of(rel)
    if ext == ".zip":
        try:
            with zipfile.ZipFile(full) as z:
                for info in z.infolist():
                    if info.is_dir() or ext_of(info.filename) not in MODEL_EXT | GCODE_EXT:
                        continue
                    out.append(_File(rel + "/" + info.filename, info.file_size, full, info.filename))
        except READ_ERRORS as e:
            skipped.append({"file": rel, "reason": _reason(e)})
        return
    if ext in MODEL_EXT | GCODE_EXT:
        out.append(_File(rel, os.stat(full).st_size, full))
    # anything else (pictures, PDFs, notes, packs that are not zips) is not compared at all


def _walk(root, files):
    """(candidates, skipped). files=None walks the whole library, otherwise only those paths."""
    out, skipped = [], []

    def unreadable(err):
        rel = os.path.relpath(err.filename or root, root).replace(os.sep, "/")
        if rel not in (".", "") and not rel.startswith(".."):
            skipped.append({"file": rel,
                            "reason": "This folder can't be opened." if isinstance(err, PermissionError)
                            else "This folder can't be read."})

    if files is None:
        for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
            rel_dir = "" if rel_dir == "." else rel_dir
            for fn in sorted(filenames):
                if is_junk(fn):
                    continue
                rel = (rel_dir + "/" + fn).strip("/")
                full = os.path.join(dirpath, fn)
                try:
                    os.stat(full)
                except OSError as e:
                    skipped.append({"file": rel, "reason": _reason(e)})
                    continue
                _add_file(out, skipped, full, rel)
        return out, skipped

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
                out.append(_File(rel, info.file_size, pack, member))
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
def find_duplicates(root, files=None, progress=None):
    """Groups of copies among the files under root; see the module docstring. A file that cannot be
    read is reported under "skipped" with a reason instead of raising."""
    cands, skipped = _walk(os.path.realpath(root), files)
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
        if not (same_size or f.mesh):
            step()      # a size nobody else shares, and not a mesh: nothing to read
            continue
        data = None
        too_big = None
        if f.mesh:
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
        if data is not None:
            try:
                tris, _slots, _palette = meshio.read_mesh(data, f.ext)
                key = _mesh_key(tris)
                if key is None:
                    skipped.append({"file": f.rel,
                                    "reason": "Its coordinates are outside what can be compared."})
                else:
                    mesh.setdefault(key, []).append(f)
            except (meshio.MeshError, ValueError) as e:
                skipped.append({"file": f.rel, "reason": _reason(e)})
        elif too_big is not None:
            skipped.append({"file": f.rel, "reason": _reason(too_big)})
        step()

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
    groups.sort(key=lambda g: (g["tier"] != "exact", -g["bytes"], g["files"][0]))
    return {"groups": groups, "skipped": skipped, "files": total}
