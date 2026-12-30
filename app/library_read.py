"""Library paths: where one leads, what may be written, and reading files, also inside packs."""
import os
import tarfile
import threading
import zipfile
from functools import lru_cache

import catalogs
import credits
import gcode
import settings
import sources
from config import (
    ARCH_EXT, CACHE, GCODE_EXT, MAX_MODEL_BYTES, ROOT, ext_of, ForbiddenError, is_junk, libarchive, NotFound,
    PayloadTooLarge,
)
from names import shown_name

fs_lock = threading.Lock()
INDEX_WAKE = threading.Event()


# ------------------------------------------------------------------ Path resolution & safety guards
def is_protected(rel):
    """True inside a read-only library (settings: protected)."""
    return settings.protected_for(rel) is not None


def assert_writable(rel, msg=None):
    sources.assert_not_source(rel)          # an extra source is only ever read (409 read_only_source)
    lib = settings.protected_for(rel)
    if lib is not None:
        raise ForbiddenError(msg or f"Files in the {lib['label']} library cannot be changed from here.")


def resolve(rel):
    """-> (disk_path, inner); inner is None, '' (pack root), or 'dir/file' inside a pack (.zip/.7z/.rar/.tar/.tgz)."""
    rel = (rel or "").strip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise NotFound(rel)
    base = ROOT
    src, _rest = sources.split(rel)
    if src is not None:                 # an extra source: its name is the first path segment
        base = os.path.realpath(src["path"])
        parts = parts[1:]
    cur = base
    for i, p in enumerate(parts):
        nxt = os.path.join(cur, p)
        if p.startswith("."):
            raise NotFound(rel)
        if ext_of(p) in ARCH_EXT and os.path.isfile(nxt):
            real = os.path.realpath(nxt)
            if not real.startswith(base + os.sep):
                raise NotFound(rel)
            return real, "/".join(parts[i + 1:])
        cur = nxt
    real = os.path.realpath(cur)
    if real != base and not real.startswith(base + os.sep):
        raise NotFound(rel)
    if not os.path.exists(real):
        raise NotFound(rel)
    return real, None


def _add_archive_entry(tree, name, size, full, is_dir):
    name = shown_name(name.replace("\\", "/"))      # full keeps the real name, to read the file by
    if is_junk(name):
        return
    parts = [p for p in name.split("/") if p and p != "."]
    if not parts:
        return
    for k in range(len(parts) - (0 if is_dir else 1)):
        d = "/".join(parts[:k])
        tree.setdefault(d, {"dirs": set(), "files": []})["dirs"].add(parts[k])
        tree.setdefault("/".join(parts[:k + 1]), {"dirs": set(), "files": []})
    if not is_dir:
        d = "/".join(parts[:-1])
        tree.setdefault(d, {"dirs": set(), "files": []})["files"].append((parts[-1], size, full))


TAR_EXT = (".tar", ".tgz", ".tar.gz")     # read with the standard library, like zip


def pack_stamp(st):
    """What tells a pack from another put in its place: a copy that keeps dates can't keep the change time."""
    return st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_ino


@lru_cache(maxsize=2048)
def archive_index(path, stamp):
    """{dir: {'dirs': set, 'files': [(name, size, full name in the archive)]}}, junk removed."""
    tree = {"": {"dirs": set(), "files": []}}
    if ext_of(path) == ".zip":
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                _add_archive_entry(tree, info.filename, info.file_size, info.filename, info.is_dir())
    elif ext_of(path) in TAR_EXT:
        with tarfile.open(path) as t:
            for m in t:
                if m.isdir() or m.isfile():
                    _add_archive_entry(tree, m.name, m.size, m.name, m.isdir())
    else:
        if libarchive is None:
            raise NotFound(path)
        with libarchive.file_reader(path) as a:
            for e in a:
                _add_archive_entry(tree, e.pathname, e.size or 0, e.pathname, e.isdir)
    return tree


def archive_tree(path):
    return archive_index(path, pack_stamp(os.stat(path)))


def read_member(disk, full):
    if ext_of(disk) == ".zip":
        with zipfile.ZipFile(disk) as z:
            info = z.getinfo(full)
            if info.file_size > MAX_MODEL_BYTES:
                raise PayloadTooLarge("That file is too big to open here.")
            with z.open(info) as f:
                buf = bytearray()
                while True:
                    chunk = f.read(1 << 20)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) > MAX_MODEL_BYTES:
                        raise PayloadTooLarge("That file is too big to open here.")
                return bytes(buf)
    if ext_of(disk) in TAR_EXT:
        with tarfile.open(disk) as t:
            try:
                m = t.getmember(full)
            except KeyError:
                raise NotFound(full)
            if not m.isfile():
                raise NotFound(full)
            if m.size > MAX_MODEL_BYTES:
                raise PayloadTooLarge("That file is too big to open here.")
            return t.extractfile(m).read()
    if libarchive is None:
        raise NotFound(full)
    with libarchive.file_reader(disk) as a:
        for e in a:
            if e.pathname == full:
                buf = bytearray()
                for block in e.get_blocks():
                    buf += block
                    if len(buf) > MAX_MODEL_BYTES:
                        raise PayloadTooLarge("That file is too big to open here.")
                return bytes(buf)
    raise NotFound(full)


def read_bytes(rel):
    disk, inner = resolve(rel)
    if inner is None:
        if os.path.isdir(disk):
            raise NotFound(rel)
        if os.path.getsize(disk) > MAX_MODEL_BYTES:
            raise PayloadTooLarge("That file is too big to open here.")
        with open(disk, "rb") as f:
            return f.read()
    tree = archive_tree(disk)
    d, _, base = inner.rpartition("/")
    for name, size, full in tree.get(d, {}).get("files", []):
        if name == base:
            if size > MAX_MODEL_BYTES:
                raise PayloadTooLarge("That file is too big to open here.")
            return read_member(disk, full)
    raise NotFound(rel)


VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}


def file_kind(name):
    """How the site can open a file that is not a model, G-code or picture: pdf | text | video | other."""
    x = ext_of(name)
    if x == ".pdf":
        return "pdf"
    if x in (".md", ".txt") or (x == "" and credits.is_note_name(name)):
        return "text"
    if x in VIDEO_TYPES:
        return "video"
    return "other"


def _pack_member(disk, inner, rel):
    """(full name, size) of a file inside a pack."""
    d, _, base = inner.rpartition("/")
    for name, size, full in archive_tree(disk).get(d, {}).get("files", []):
        if name == base:
            return full, size
    raise NotFound(rel)


def read_head(rel, limit):
    """(the first `limit` bytes of a file in the library or a pack, whether it has more), reading no more than that."""
    disk, inner = resolve(rel)
    if inner is None:
        if os.path.isdir(disk):
            raise NotFound(rel)
        with open(disk, "rb") as f:
            buf = f.read(limit + 1)
    else:
        full, _size = _pack_member(disk, inner, rel)
        buf, it = bytearray(), iter_member(disk, full)
        try:
            for c in it:
                buf += c
                if len(buf) > limit:
                    break
        finally:
            it.close()
        buf = bytes(buf)
    return buf[:limit], len(buf) > limit


_unpack_lock = threading.Lock()
UNPACK_KEEP = 3         # unpacked videos kept in the cache (oldest go first)


def unpacked(rel):
    """A file inside a pack as a file of its own in the cache (unpacked once per pack version), so it can be
    sent in byte ranges, as players ask, without reading the pack again for each one."""
    import hashlib
    disk, inner = resolve(rel)
    if not inner:
        raise NotFound(rel)
    full, size = _pack_member(disk, inner, rel)
    if size > MAX_MODEL_BYTES:
        raise PayloadTooLarge("That file is too big to open here.")
    d = os.path.join(CACHE, "unpacked")
    key = hashlib.sha1(f"{rel}|{version_of(rel)}".encode()).hexdigest()
    out = os.path.join(d, key + ext_of(inner))
    with _unpack_lock:
        if os.path.isfile(out):
            os.utime(out)
            return out
        os.makedirs(d, exist_ok=True)
        tmp = f"{out}.{os.getpid()}.tmp"
        try:
            with open(tmp, "wb") as f:
                for c in iter_member(disk, full):
                    f.write(c)
            os.replace(tmp, out)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        old = sorted((os.path.join(d, n) for n in os.listdir(d) if not n.endswith(".tmp")), key=os.path.getmtime)
        for p in old[:-UNPACK_KEEP]:
            try:
                os.remove(p)
            except OSError:
                pass
    return out


def iter_member(disk, full):
    """A file inside a pack as a stream of chunks (never all of it in memory)."""
    if ext_of(disk) == ".zip":
        with zipfile.ZipFile(disk) as z, z.open(full) as f:
            while True:
                c = f.read(1 << 20)
                if not c:
                    return
                yield c
    elif ext_of(disk) in TAR_EXT:
        with tarfile.open(disk) as t:
            try:
                m = t.getmember(full)
            except KeyError:
                raise NotFound(full)
            f = t.extractfile(m)
            if f is None:
                raise NotFound(full)
            while True:
                c = f.read(1 << 20)
                if not c:
                    return
                yield c
    else:
        if libarchive is None:
            raise NotFound(full)
        with libarchive.file_reader(disk) as a:
            for e in a:
                if e.pathname == full:
                    yield from e.get_blocks()
                    return
        raise NotFound(full)


def gcode_chunks(rel):
    """A G-code file in the library or inside a pack, whole, as a stream of chunks."""
    disk, inner = resolve(rel)
    if inner is not None:
        yield from iter_member(disk, _pack_member(disk, inner, rel)[0])
        return
    with open(disk, "rb") as f:
        while True:
            c = f.read(1 << 20)
            if not c:
                return
            yield c


def gcode_size(rel):
    """The size of a G-code file in the library or inside a pack."""
    disk, inner = resolve(rel)
    return os.path.getsize(disk) if inner is None else _pack_member(disk, inner, rel)[1]


def gcode_head_tail(rel):
    """(head, tail) of a G-code file in the library or inside a pack (see gcode.py)."""
    disk, inner = resolve(rel)
    if inner is None:
        if os.path.isdir(disk):
            raise NotFound(rel)
        return gcode.read_file(disk)
    d, _, base = inner.rpartition("/")
    for name, _size, full in archive_tree(disk).get(d, {}).get("files", []):
        if name == base:
            return gcode.read_stream(iter_member(disk, full))
    raise NotFound(rel)


def gcode_facts(rel, version=None):
    """Print time, filament, layer, nozzle, printer and picture size of a G-code file; cached per version."""
    if ext_of(rel) not in GCODE_EXT:
        raise NotFound(rel)
    return gcode.facts(rel, version or version_of(rel), lambda: gcode_head_tail(rel))


def path_exists(rel):
    """True when a library path is there: a file, folder or pack on disk, or a file or folder inside a pack."""
    if catalogs.is_id(rel):         # a catalog made from a folder or by hand carries tags like a path does
        return catalogs.exists(rel)
    try:
        disk, inner = resolve(rel)
    except NotFound:
        return False
    if not inner:
        return True
    try:
        tree = archive_tree(disk)
    except Exception:
        return False
    if inner in tree:
        return True
    d, _, name = inner.rpartition("/")
    node = tree.get(d)
    return node is not None and any(n == name for n, _s, _f in node["files"])


def version_of(rel):
    disk, _inner = resolve(rel)
    return file_version(disk, os.stat(disk))


def file_version(name, st):
    v = f"{int(st.st_mtime)}-{st.st_size}"
    return f"{v}-{st.st_ctime_ns}" if ext_of(name) in ARCH_EXT else v

