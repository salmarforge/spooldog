"""Filesystem & archive resolution, atomic search index, uploads, reference photos, rename, and 30-day trash."""
import io
import json
import os
import posixpath
import re
import secrets
import shutil
import threading
import tarfile
import time
import traceback
import urllib.parse
import zipfile
from functools import lru_cache

from PIL import Image, ImageOps

import credits
import descriptions
import catalogs
import gcode
import mover
import ownthumb
import scanner
import settings
import sources
import tags
from config import (
    ARCH_EXT, CACHE, DATA, FILAMENT_FILE, FILER_ON, GCODE_EXT, IMAGE_EXT, MAX_MODEL_BYTES,
    CAD_EXT, MAX_PHOTO_BYTES, MODEL_EXT, ROOT, TRASH, TRASH_DAYS, AppError, ForbiddenError,
    NotFound, PayloadTooLarge, ValidationError, catalog, ext_of, filer,
    is_junk, libarchive, log, mem_mb, stem_of,
)
from names import clip_name, path_fixer
from store import COLL_STORE, QUEUE_STORE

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
    name = name.replace("\\", "/")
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


@lru_cache(maxsize=2048)
def archive_index(path, mtime):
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
    return archive_index(path, os.stat(path).st_mtime)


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
    st = os.stat(disk)
    return f"{int(st.st_mtime)}-{st.st_size}"


# ------------------------------------------------------------------ Directory listing
_CREDIT_KEYS = ("folders", "archives", "models", "gcode")


def _mark(out, show_hidden):
    """Leave hidden items out of a listing (or keep them with hidden: true) and give every item its tags."""
    ov = tags.overlay(_index)
    cov = credits.overlay(_index)
    for key in ("folders", "archives", "models", "gcode", "pictures", "files"):
        keep = []
        for item in out[key]:
            p = item["path"]
            if ov.is_hidden(p):
                if not show_hidden:
                    continue
                item["hidden"] = True
            t = ov.effective(p)
            if t:
                item["tagged"] = t
            c = cov.of(p) if key in _CREDIT_KEYS else None
            if c:
                item["credit"] = c
            keep.append(item)
        out[key] = keep
    return catalogs.mark_listing(out, show_hidden)


def list_dir(rel, show_hidden=False):
    rel = (rel or "").strip("/")
    disk, inner = resolve(rel)
    out = {
        "path": rel, "folders": [], "archives": [], "models": [], "gcode": [],
        "pictures": [], "files": [], "in_zip": inner is not None,
    }
    if inner is None:
        if not os.path.isdir(disk):
            raise NotFound(rel)
        with os.scandir(disk) as it:
            entries = sorted(it, key=lambda e: e.name.lower())
        fil_rel = FILAMENT_FILE.strip("/").lower()
        for e in entries:
            if e.name.startswith(".") or is_junk(e.name):
                continue
            p = f"{rel}/{e.name}".strip("/")
            if p.lower() == fil_rel:
                continue
            try:
                st = e.stat()
            except OSError:
                continue
            if e.is_dir():
                out["folders"].append({"name": e.name, "path": p, "v": int(st.st_mtime)})
                continue
            x = ext_of(e.name)
            item = {"name": e.name, "path": p, "size": st.st_size, "v": f"{int(st.st_mtime)}-{st.st_size}"}
            if x in ARCH_EXT:
                item["kind"] = x[1:].upper()
                out["archives"].append(item)
            elif x in MODEL_EXT | CAD_EXT:
                out["models"].append(item)
            elif x in GCODE_EXT:
                item["facts"] = gcode_facts(p, item["v"])
                out["gcode"].append(item)
            elif x in IMAGE_EXT:
                out["pictures"].append(item)
            else:
                item["kind"] = file_kind(e.name)
                out["files"].append(item)
        if not rel:                     # each switched-on extra source is one top-level folder
            for src in sources.extras():
                try:
                    st = os.stat(src["path"])
                except OSError:
                    continue            # missing (a drive not mounted): its files are hidden until it is back
                out["folders"].append({"name": src["name"], "path": src["name"], "v": int(st.st_mtime), "source": src["id"]})
        _mark(out, show_hidden)
        # A project (Category/Project) whose only child is one folder (usually "source") opens straight
        # to that folder's files; back goes to the category.
        if (rel.count("/") == 1 and len(out["folders"]) == 1
                and not (out["archives"] or out["models"] or out["gcode"] or out["pictures"] or out["files"])):
            inner_list = list_dir(out["folders"][0]["path"], show_hidden)
            inner_list["up"] = rel.rpartition("/")[0]
            return inner_list
        # The same page asked for by its own address (a reload): back still goes to the category.
        if rel.count("/") == 2 and rel.lower().endswith("/source"):
            beside = [n for n in os.listdir(os.path.dirname(disk)) if not (n.startswith(".") or is_junk(n))]
            if len(beside) == 1:
                out["up"] = rel.rsplit("/", 2)[0]
        return out

    # Inside a pack; skip single-folder levels
    tree = archive_tree(disk)
    pack_rel = rel[:len(rel) - len(inner)].rstrip("/") if inner else rel
    while True:
        node = tree.get(inner)
        if node is None:
            raise NotFound(rel)
        if len(node["dirs"]) == 1 and not node["files"]:
            only = next(iter(node["dirs"]))
            inner = f"{inner}/{only}".strip("/")
            rel = f"{rel}/{only}"
            continue
        break
    out["path"] = rel

    up, p = None, inner
    while p:
        p = p.rpartition("/")[0]
        n = tree.get(p)
        if p and n is not None and len(n["dirs"]) == 1 and not n["files"]:
            continue
        if p:
            up = f"{pack_rel}/{p}"
        break
    out["up"] = up if up is not None else pack_rel.rpartition("/")[0]

    v = version_of(rel)
    for dname in sorted(node["dirs"], key=str.lower):
        out["folders"].append({"name": dname, "path": f"{rel}/{dname}", "v": v})
    for name, size, _full in sorted(node["files"], key=lambda t: t[0].lower()):
        x = ext_of(name)
        item = {"name": name, "path": f"{rel}/{name}", "size": size, "v": v}
        if x in MODEL_EXT | CAD_EXT:
            out["models"].append(item)
        elif x in GCODE_EXT:
            item["facts"] = gcode_facts(item["path"], v)
            out["gcode"].append(item)
        elif x in IMAGE_EXT:
            out["pictures"].append(item)
        else:
            item["kind"] = file_kind(name)      # a pack in the pack is "other": it stays a download
            out["files"].append(item)
    if inner == _pack_top(tree):
        readme = _pick_readme([n for n, _s, _f in node["files"]])
        if readme:
            out["readme"] = f"{rel}/{readme}"
    return _mark(out, show_hidden)


def _pack_top(tree):
    """The level a pack opens at: its root, past folders that hold nothing but one folder."""
    inner = ""
    while True:
        node = tree.get(inner)
        if node is None or len(node["dirs"]) != 1 or node["files"]:
            return inner
        inner = f"{inner}/{next(iter(node['dirs']))}".strip("/")


def _pick_readme(names):
    """The readme among a pack's top files: README*/readme* first, else a .md; only ones the site shows as text."""
    texts = sorted((n for n in names if file_kind(n) == "text"), key=str.lower)
    return next((n for n in texts if n.lower().startswith("readme")), None) or next((n for n in texts if ext_of(n) == ".md"), None)


def categories():
    return settings.category_names()


# ------------------------------------------------------------------ Atomic search & catalog index
class IndexSnapshot:
    """Immutable snapshot swapped atomically on rebuild; precomputes lowercase haystacks and versions."""

    __slots__ = ("entries", "recent", "built", "catalog", "catalog_json", "stats")

    def __init__(self, entries=(), recent=(), built=0.0, cat=None, catalog_json=b'{"rows": null}', stats=None):
        # entries: tuple of (kind, path, name, name_lower, haystack_lower, version_str, own_lower)
        # own_lower: a folder's own name and catalog tags (a folder is not a hit on its parents' path alone);
        # None for files
        self.entries = entries
        self.recent = recent
        self.built = built
        self.catalog = cat or {}
        self.catalog_json = catalog_json
        self.stats = stats or {}       # file path: (size, mtime, ctime); a model in a pack: its own size, the pack's times


_index = IndexSnapshot()


def get_index():
    return _index


def build_index():
    with scanner.indexing() as found:
        _build_index(found)


# Index parts, one per source: the main library first, then each switched-on extra source in the order of the
# list, read one at a time. A part keeps serving until its source is read again, so a slow source never holds
# back the main library's changes (they are published as soon as the main library is read).
_parts = {}                     # source id -> {"items", "recent", "notes", "stats", "found", "files"}
_main_cat = [{}, b'{"rows": null}', {}, None]       # catalog, its JSON, search tags, the read-only lib it is of
_publish_lock = threading.RLock()


def _walk(base, pre, found):
    """One source's files: library paths start with pre ("" for the main library, "<name>/" for a source)."""
    raw_items = []
    recent = []
    notes = []          # readme and licence files, for credits.scan
    stats = {}

    def unreadable(err):
        rel = os.path.relpath(err.filename or base, base).replace(os.sep, "/")
        if rel not in (".", "") and not rel.startswith(".."):
            try:
                v = str(int(os.stat(err.filename).st_mtime))
            except OSError:
                v = ""
            scanner.found(found, pre + rel, "This folder can't be opened (no permission)."
                          if isinstance(err, PermissionError) else "This folder can't be read.", v)

    for dirpath, dirnames, filenames in os.walk(base, onerror=unreadable):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        rel_dir = os.path.relpath(dirpath, base).replace(os.sep, "/")
        rel_dir = (pre + ("" if rel_dir == "." else rel_dir)).strip("/")
        for d in dirnames:
            full_d = os.path.join(dirpath, d)
            try:
                v = str(int(os.stat(full_d).st_mtime))
            except OSError:
                v = ""
            raw_items.append(("folder", f"{rel_dir}/{d}".strip("/"), v))
        for fn in sorted(filenames):
            if fn.startswith(".") or is_junk(fn):
                continue
            p = f"{rel_dir}/{fn}".strip("/")
            x = ext_of(fn)
            if x not in ARCH_EXT and x not in MODEL_EXT | CAD_EXT and x not in GCODE_EXT:
                if credits.is_note_name(fn):
                    notes.append(p)
                continue
            full_f = os.path.join(dirpath, fn)
            try:
                st = os.stat(full_f)
                v = f"{int(st.st_mtime)}-{st.st_size}"
            except OSError:
                continue
            stats[p] = (st.st_size, int(st.st_mtime), int(st.st_ctime))
            if not rel_dir.startswith("Archive") and x not in GCODE_EXT:
                recent.append((st.st_mtime, p, "archive" if x in ARCH_EXT else "model", v))
            if x in ARCH_EXT:
                raw_items.append(("archive", p, v))
                try:
                    tree = archive_index(full_f, st.st_mtime)
                    for d, node in tree.items():
                        for name, size, _full in node["files"]:
                            k = "model" if ext_of(name) in MODEL_EXT | CAD_EXT else "gcode" if ext_of(name) in GCODE_EXT else None
                            if k:
                                mp = f"{p}/{d}/{name}".replace("//", "/")
                                raw_items.append((k, mp, v))
                                stats[mp] = (size, int(st.st_mtime), int(st.st_ctime))
                except Exception as e:
                    scanner.found(found, p, scanner.pack_reason(fn, e), v)
            else:
                raw_items.append(("gcode" if x in GCODE_EXT else "model", p, v))
                why = scanner.model_problem(full_f, st.st_mtime, st.st_ctime, st.st_size)
                if why:
                    scanner.found(found, p, why, v)
    files = sum(1 for k, _p, _v in raw_items if k != "folder")
    return {"items": raw_items, "recent": recent, "notes": notes, "stats": stats, "found": found, "files": files}


def _main_catalog():
    """Catalog of the read-only library that has one (settings); built after each read of the main library."""
    cat = {}
    catalog_json = b'{"rows": null}'
    tags = {}
    cat_lib = settings.catalog_lib()
    if catalog is not None and cat_lib is not None:
        try:
            cat = catalog.build(ROOT, cat_lib["path"], catalog.load_definition(DATA))
            rows = [
                [
                    p, e["name"], e["subtitle"], e["group"], e["subgroup"] or "", e["type"] or "",
                    1 if e["flag"] else 0, 1 if "group?" in e["guessed"] else 0, e["size"],
                ]
                for p, e in sorted(cat.items(), key=lambda kv: kv[1]["name"].lower())
            ]
            catalog_json = json.dumps({"built": int(time.time()), "rows": rows}, ensure_ascii=False).encode()
            tags = {
                p: " ".join(x for x in (e["name"], e["subtitle"], e["group"], e["subgroup"] or "", e["type"] or "") if x).lower()
                for p, e in cat.items()
            }
            log(f"catalog: {len(rows)} items")
        except Exception:
            traceback.print_exc()
    _main_cat[:] = [cat, catalog_json, tags, cat_lib]


def _build_index(found):
    """One pass: the main library, then each switched-on extra source, never two at once. What could not be
    read goes into found (scanner.found)."""
    order = [("main", ROOT, "")] + [(s["id"], s["path"], s["name"] + "/") for s in sources.extras()]
    sources.pass_begin([sid for sid, _b, _p in order])
    try:
        for i, (sid, base, pre) in enumerate(order):
            if sid != "main" and not _still(sid, pre):
                continue            # removed, switched off or renamed meanwhile: the next pass has it
            sources.reading(sid)
            if sid != "main" and not sources.reachable(base):
                with _publish_lock:         # missing (a drive not mounted): hidden now, tried again next pass
                    _parts.pop(sid, None)
                sources.read_done(sid, None)
                continue
            part = _walk(os.path.realpath(base), pre, {})
            if sid == "main":
                _main_catalog()
            with _publish_lock:
                if sid == "main" or _still(sid, pre):
                    _parts[sid] = part
            sources.read_done(sid, part["files"])
            if sid == "main" and len(order) > 1:
                _publish()          # the main library's changes show before the extra sources are read
        sources.pass_end()
        _publish(found)
    finally:
        sources.pass_end()


def _still(sid, pre):
    cur = sources.get(sid)
    return bool(cur and cur["on"] and cur["name"] + "/" == pre)


def _publish(found=None):
    """Swap in a snapshot made of every part; found (after a full pass) also settles issues, tags and credits."""
    global _index
    with _publish_lock:
        ids = ["main"] + [s["id"] for s in sources.extras()]
        parts = [_parts[i] for i in ids if i in _parts]
        for gone in [k for k in _parts if k not in ids]:
            del _parts[gone]
        cat, catalog_json, tags, cat_lib = _main_cat
        raw_items, recent, notes, stats = [], [], [], {}
        for part in parts:
            raw_items += part["items"]
            recent += part["recent"]
            notes += part["notes"]
            stats.update(part["stats"])
            if found is not None:
                found.update(part["found"])
        _index = _snapshot(raw_items, recent, stats, cat, catalog_json, tags, cat_lib)
    rss, peak = mem_mb()
    log(f"index: {len(_index.entries)} entries, memory {rss} MB (peak {peak} MB)")
    if found is None:
        return
    entries = _index.entries
    scanner.index_done(found, {e[1]: e[5] for e in entries})
    _sweep_tags(entries)
    try:        # what the files themselves say about creator and licence (cached per file version)
        credits.scan(entries, notes, archive_tree, read_member, root=sources.disk_of)
    except Exception:
        traceback.print_exc()


def _snapshot(raw_items, recent, stats, cat, catalog_json, tags, cat_lib):
    # Recent list (one card per project)
    seen_dirs, keep = set(), []
    work_re = re.compile(r"painted source|\bwork\b|_temp_", re.I)
    for t, p, k, v in sorted(recent, reverse=True):
        d = p.rsplit("/", 1)[0] if "/" in p else ""
        if not is_protected(d):
            d = "/".join(d.split("/")[:2])
        if (d and d in seen_dirs) or work_re.search(p):
            continue
        if d:
            seen_dirs.add(d)
        keep.append({"path": p, "name": p.rsplit("/", 1)[-1], "kind": k, "v": v, "t": int(t)})
        if len(keep) >= 40:
            break

    catalogs.build(raw_items, cat, cat_lib if catalog is not None else None)

    # Precompute lowercase search haystacks so search() performs zero allocations/stat calls
    entries = []
    for kind, p, v in raw_items:
        name = p.rsplit("/", 1)[-1]
        lp = p.lower()
        t_str = tags.get(p)
        haystack = f"{lp} {t_str}" if t_str else lp
        own = (f"{name.lower()} {t_str}" if t_str else name.lower()) if kind == "folder" else None
        entries.append((kind, p, name, name.lower(), haystack, v, own))
    # a source's own top folder is in the library like any other folder
    for src in sources.extras():
        if src["id"] in _parts:
            n = src["name"]
            entries.append(("folder", n, n, n.lower(), n.lower(), "", n.lower()))

    return IndexSnapshot(
        entries=tuple(entries),
        recent=keep,
        built=time.time(),
        cat=cat,
        catalog_json=catalog_json,
        stats=stats,
    )


# ------------------------------------------------------------------ Extra sources switched off, removed, renamed
def sources_changed():
    """sources.py changed the list: hide what is gone at once, and read what is new."""
    _publish()
    INDEX_WAKE.set()


def source_dropped(sid, name, forget=False):
    """A source switched off or removed: its entries leave the index now. forget also clears its cached pictures.
    -> how many files it had."""
    with _publish_lock:
        part = _parts.pop(sid, None)
    scanner.forget(name + "/")
    if part is None:
        return 0
    if forget:
        _forget_pictures(part["items"])
    return part["files"]


def _forget_pictures(items):
    import media
    n = 0
    for kind, p, _v in items:
        if kind == "gcode":
            continue
        for size in (320, 640):
            try:
                key = media.thumb_key(p, size)
                os.remove(os.path.join(CACHE, "thumbs", key[:2], key + ".webp"))
                n += 1
            except (OSError, AppError):
                pass
    log(f"sources: {n} cached pictures cleared")


def source_renamed(sid, old, new):
    """Its index entries, tags, notes and queue paths move to the new top folder name."""
    o, n = old + "/", new + "/"
    fix = lambda p: n + p[len(o):] if p.startswith(o) else p      # noqa: E731
    with _publish_lock:
        part = _parts.get(sid)
        if part is not None:
            part["items"] = [(k, fix(p), v) for k, p, v in part["items"]]
            part["recent"] = [(t, fix(p), k, v) for t, p, k, v in part["recent"]]
            part["notes"] = [fix(p) for p in part["notes"]]
            part["stats"] = {fix(p): st for p, st in part["stats"].items()}
            part["found"] = {fix(p): it for p, it in part["found"].items()}
    scanner.forget(o)
    repath(old, new)


def _sweep_tags(entries):
    """Tags and hidden entries whose path is gone go to their orphaned list (never while the library looks empty)."""
    if not entries:
        return
    known = {e[1] for e in entries}
    try:
        with fs_lock:           # not while something is being moved: its tags would look like those of a file that is gone
            tags.sweep(lambda p: p in known or path_exists(p))
            credits.sweep(lambda p: p in known or path_exists(p))
            descriptions.sweep(lambda p: p in known or path_exists(p))
    except Exception:
        traceback.print_exc()


def recent(show_hidden=False):
    """Home's recent cards without hidden ones (or with them marked), each with its tags."""
    snap = _index
    ov = tags.overlay(snap)
    out = []
    for it in snap.recent:
        h = ov.is_hidden(it["path"])
        if h and not show_hidden:
            continue
        t = ov.effective(it["path"])
        if h or t:
            it = dict(it, **({"hidden": True} if h else {}), **({"tagged": t} if t else {}))
        out.append(it)
    return out


_counts = [(None, None)]      # (overlay of a snapshot and the hidden list, counts), swapped as one value


def library_counts():
    """Models and projects in the library, per top-level folder, from the current index (no scan).

    Folders are the real top-level directories only (the index's "folder" entries, which come from os.walk, so
    the same set the categories check in settings.update() accepts with os.path.isdir). A pack (.zip/.7z/.rar)
    at the top is not a folder: its models count as loose. A project is an entry two levels down
    (<folder>/<project>/…) with a model somewhere in it; "direct" per folder are its models sitting straight in it
    (not in a project), so the page can say so when a folder has models but no projects. At most 40 folders (the
    categories limit). Computed once per index build. None while the first index is still running."""
    snap = _index
    if not snap.built:
        return None
    ov = tags.overlay(snap)
    seen, out = _counts[0]
    if seen is ov:
        return out
    folders = {p: [0, set(), 0] for kind, p, *_rest in snap.entries
               if kind == "folder" and "/" not in p and p != "Archive" and p not in ov.hidden}
    projects, loose, models = set(), 0, 0
    for kind, p, *_rest in snap.entries:
        if kind != "model" or p in ov.hidden:
            continue
        parts = p.split("/")
        if parts[0] == "Archive":
            continue
        models += 1
        f = folders.get(parts[0]) if len(parts) > 1 else None
        if f is None:       # at the top, or inside a pack at the top
            loose += 1
            continue
        f[0] += 1
        if len(parts) >= 3:
            f[1].add(parts[1])
            projects.add((parts[0], parts[1]))
        else:
            f[2] += 1
    rows = sorted(({"name": n, "models": m, "projects": len(ps), "direct": d} for n, (m, ps, d) in folders.items()),
                  key=lambda r: (-r["models"], r["name"].lower()))
    out = {"models": models, "projects": len(projects), "folders": rows[:40], "loose": loose}
    _counts[0] = (ov, out)
    return out


def search(q, limit=200, show_hidden=False):
    """Words match the path, catalog tags and the person's tags; "tag:word" matches only the person's tags.

    A file carries its own tags and its folders' (inherited); a folder is a hit through its own tags only, as it
    is through its own name. Hidden items are left out unless show_hidden (then they carry hidden: true)."""
    snap = _index
    res = _search_hits(snap, q, show_hidden)
    res.sort()
    ov = tags.overlay(snap)
    cov = credits.overlay(snap)
    hidden = ov.hidden
    out = []
    cat = snap.catalog
    for *_r, kind, p, name, v in res[:limit]:
        row = {"kind": kind, "path": p, "name": name, "v": v}
        e = cat.get(p)
        if e:
            row["title"] = e["name"]
            row["tags"] = " · ".join(x for x in (e["group"], e["subgroup"], e["type"]) if x)
        t = ov.tags.get(p)
        if t:
            row["tagged"] = t
        if p in hidden:
            row["hidden"] = True
        c = cov.shown.get(p)
        if c:
            row["credit"] = c
        if kind == "gcode":
            row["facts"] = gcode_facts(p, v)
        out.append(row)
    return out


def _search_hits(snap, q, show_hidden=False):
    """search()'s matching: unsorted (-score, not a model, len(path), kind, path, name, version) per hit."""
    words, tag_words = [], []
    q, cwant = credits.split_query(q)       # creator:, licence: and sell: words
    for w in (q or "").lower().split():
        if w.startswith("tag:"):
            if w[4:]:
                tag_words.append(w[4:])
        elif w:
            words.append(w)
    if not words and not tag_words and not cwant:
        return []
    ov = tags.overlay(snap)
    cov = credits.overlay(snap)
    chay = cov.hay
    desc = descriptions.lower_map()
    tl, own_tl, hidden = ov.tags_lower, ov.own_lower, ov.hidden
    res = []
    skip = hidden if hidden and not show_hidden else ()
    w0, rest = (words[0], words[1:]) if words else ("", ())
    for kind, p, name, name_l, haystack, v, own in snap.entries:
        if chay:
            x = chay.get(p)
            if x:               # a plain word also finds a creator's name
                haystack = f"{haystack} {x}"
                if own is not None:
                    own = f"{own} {x}"
        if desc:
            x = desc.get(p)
            if x:               # and its description
                haystack = f"{haystack} {x}"
                if own is not None:
                    own = f"{own} {x}"
        if cwant and not cov.match(p, cwant):
            continue
        ts = (own_tl.get(p) if own is not None else tl.get(p)) if tl or own_tl else None
        if not ts:          # the common case, as fast as before tags: plain words on the path only
            if tag_words or w0 not in haystack or (rest and not all(w in haystack for w in rest)):
                continue
            ts = ()
        else:
            if tag_words and not all(any(w in t for t in ts) for w in tag_words):
                continue
            if words and not all(w in haystack or any(w in t for t in ts) for w in words):
                continue
        if p in skip:
            continue
        # A folder matched only through its parents' path (a project's "source" folder for a search on the
        # project's name) is the same hit as the project itself: leave it out.
        if own is not None and words and not any(w in own or any(w in t for t in ts) for w in words):
            continue
        score = sum(w in name_l for w in words) + sum(any(w == t for t in ts) for w in words + tag_words)
        res.append((-score, kind != "model", len(p), kind, p, name, v))
    return res


# ------------------------------------------------------------------ The library grid: one listing for the toolbar
GRID_SORTS = ("name", "name_desc", "added", "modified", "size")
GRID_PRINTED = ("any", "printed", "never", "failed")


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def _grid_name(p, cat):
    e = cat.get(p)
    if e and e.get("name"):
        return e["name"]
    return re.sub(r"[_\s]+", " ", stem_of(p)).strip() or p.rsplit("/", 1)[-1]


def _query_hits(snap, q):
    """Paths the search would find for q (hidden ones too; the caller filters), and the parts of catalogs and packs
    found by their name, notes or tags, as the search page shows them."""
    hits = {p for _s, _m, _l, kind, p, _n, _v in _search_hits(snap, q, True) if kind in ("model", "gcode")}
    words = [w for w in (q or "").lower().split() if not w.startswith("tag:") and ":" not in w]
    packs = []
    try:
        lv = catalogs.live()
        for r in catalogs.search(q, True):
            if r["kind"] == "catalog":
                c = lv.cats.get(r["path"])
                if not c:
                    continue
                own = c["text"] + " " + " ".join(t.lower() for t in r.get("tagged", ()))
                for part in c["parts"]:
                    base = part.rsplit("/", 1)[-1].lower()
                    if all(w in own or w in base for w in words):
                        hits.add(part)
            elif r["kind"] == "archive" and r.get("catalog"):
                packs.append(r["path"] + "/")
    except Exception:
        traceback.print_exc()
    if packs:
        packs = tuple(packs)
        hits.update(e[1] for e in snap.entries if e[0] in ("model", "gcode") and e[1].startswith(packs))
    return hits


def grid(path="", flat=False, sort="name", printed="any", formats=None, source="", tag=None, q="",
         show_hidden=False, offset=0, limit=120, printed_of=None):
    """Models of a folder (or of everything under it with flat), filtered, sorted and in pages, from the index.

    printed_of: {path: "printed" | "failed"} from the queue's history. Answers the toolbar's listing contract:
    total/bytes of the filtered set, library for the whole library (no hidden, no Archive), items, folders
    (their models and bytes), next."""
    snap = _index
    path = (path or "").strip("/")
    if sort not in GRID_SORTS:
        raise ValidationError("Sort is one of " + ", ".join(GRID_SORTS) + ".")
    if printed not in GRID_PRINTED:
        raise ValidationError("Printed is one of " + ", ".join(GRID_PRINTED) + ".")
    offset, limit = max(0, int(offset)), max(1, min(500, int(limit)))
    printed_of = printed_of or {}
    ov = tags.overlay(snap)
    hidden, stats, cat = ov.hidden, snap.stats, snap.catalog
    pre = path + "/" if path else ""
    in_archive = path == "Archive" or path.startswith("Archive/")

    # The path must be a folder or pack of the library
    if path and not any(e[1] == path and e[0] in ("folder", "archive") for e in snap.entries):
        if not any(e[1].startswith(pre) for e in snap.entries):
            disk = sources.disk_of(path)
            if not os.path.isdir(disk):
                raise NotFound(path)

    src = (source or "").strip("/")
    if src:
        lib = next((x for x in settings.protected() if src in (x["path"], x["label"])), None)
        src = (lib["path"] if lib else src) + "/"
    fmts = {"." + f.strip().lower().lstrip(".") for f in (formats or ()) if f.strip()}
    want_tags = [t.strip().lower() for t in (tag or ()) if t.strip()]
    hits = _query_hits(snap, q) if (q or "").strip() else None

    lib_n = lib_b = 0
    picked, folders = [], {}
    for e in snap.entries:
        kind, p = e[0], e[1]
        if kind != "model" and kind != "gcode":
            continue
        h = p in hidden
        size = stats.get(p, (0, 0, 0))[0]
        if not h and not p.startswith("Archive/"):
            lib_n += 1
            lib_b += size
        if pre and not p.startswith(pre):
            continue
        if not in_archive and p.startswith("Archive/"):
            continue
        if h and not show_hidden:
            continue
        if src and not p.startswith(src):
            continue
        if fmts and ext_of(p) not in fmts:
            continue
        if want_tags:
            ts = ov.tags_lower.get(p) or ()
            if not all(t in ts for t in want_tags):
                continue
        if hits is not None and p not in hits:
            continue
        pr = printed_of.get(p, "never")
        if printed != "any" and pr != printed:
            continue
        rest = p[len(pre):]
        if not flat and "/" in rest:
            sub = rest.split("/", 1)[0]
            f = folders.get(sub)
            if f is None:
                folders[sub] = f = [0, 0]
            f[0] += 1
            f[1] += size
            continue
        picked.append((p, size, pr, h, e[5]))

    total = len(picked)
    nbytes = sum(x[1] for x in picked)
    if sort in ("name", "name_desc"):
        keyed = [(_grid_name(x[0], cat).lower(), x[0], x) for x in picked]
        keyed.sort(reverse=sort == "name_desc")
    else:
        i = {"size": 0, "modified": 1, "added": 2}[sort]
        keyed = [(-(stats.get(x[0], (0, 0, 0))[i] if i else x[1]), x[0], x) for x in picked]
        keyed.sort()
    page = keyed[offset:offset + limit]

    items = []
    for *_k, (p, size, pr, h, v) in page:
        _s, mtime, ctime = stats.get(p, (size, 0, 0))
        parts = p.split("/")
        proj = "/".join(parts[:2]) if len(parts) >= 3 and parts[0] != "Archive" else None
        items.append({
            "path": p, "name": _grid_name(p, cat), "format": ext_of(p).lstrip("."), "size": size,
            "added": _iso(ctime), "modified": _iso(mtime), "tags": list(ov.tags.get(p) or ()),
            "printed": pr, "thumb": f"/thumb?path={urllib.parse.quote(p, safe='')}&v={urllib.parse.quote(v + ownthumb.suffix(p), safe='')}",
            "project": proj, "hidden": h,
        })
    out_folders = [] if flat else [
        {"path": pre + n, "name": n, "models": c[0], "bytes": c[1]} for n, c in sorted(folders.items(), key=lambda kv: kv[0].lower())]
    nxt = offset + limit
    return {"total": total, "bytes": nbytes, "library": {"models": lib_n, "bytes": lib_b},
            "items": items, "folders": out_folders, "next": nxt if nxt < total else None}


def indexer(stop=None):
    """Read the index again every few minutes, when the app changed a file, or when the watcher saw a change
    (scanner.watch); never while scanning is paused."""
    stop = stop or threading.Event()
    threading.Thread(target=scanner.watch, args=(stop,), daemon=True).start()
    watchers = {}
    try:
        while not stop.is_set():
            _sync_watchers(watchers, stop)
            if scanner.may_index():
                try:
                    build_index()
                    trash_purge()
                except Exception:
                    traceback.print_exc()
            _sync_watchers(watchers, stop)
            INDEX_WAKE.wait(scanner.SAFETY_S)
            INDEX_WAKE.clear()
            stop.wait(scanner.SETTLE_S)
    finally:
        for w in watchers.values():
            w[0].set()


class _Either:
    """Stops a source's watcher when the indexer stops or the source goes (switched off, removed, moved)."""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def is_set(self):
        return self.a.is_set() or self.b.is_set()

    def wait(self, t):
        self.b.wait(t)
        return self.is_set()


def _sync_watchers(watchers, stop):
    """One watcher per switched-on extra source that is there now; a source that came back is watched again."""
    want = {s["id"]: os.path.realpath(s["path"]) for s in sources.extras() if sources.reachable(s["path"])}
    for sid in list(watchers):
        ev, path = watchers[sid]
        if want.get(sid) != path:
            ev.set()
            del watchers[sid]
    for sid, path in want.items():
        if sid not in watchers:
            ev = threading.Event()
            watchers[sid] = (ev, path)
            threading.Thread(target=scanner.watch, args=(_Either(stop, ev), path, sid), daemon=True).start()


# ------------------------------------------------------------------ Reference photos
def ref_dir(path):
    """Project folder whose references/ holds reference photos (<category>/<project>), or None."""
    path = (path or "").strip("/")
    if sources.split(path)[0] is not None:
        return None             # an extra source is only read: no project folder of ours there
    disk, _inner = resolve(path)
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    lib = settings.protected_for(rel)
    if lib is not None:
        # a print made from a read-only library keeps its reference photos in a project of its own
        if rel == lib["path"]:
            return None
        it = next((x for x in QUEUE_STORE.load()["items"] if x.get("path") == path), None)
        title = re.sub(r'[\\/:*?"<>|]', "", (it or {}).get("title") or stem_of(path)).strip().lstrip(".")[:60] or "Print"
        if title.lower() == lib["label"].lower():
            return None
        return f"{settings.projects_category(lib)}/{title}"
    parts = rel.split("/")
    if len(parts) < (2 if os.path.isdir(disk) else 3) or ext_of(parts[1]) in ARCH_EXT or parts[0].startswith("."):
        return None
    return "/".join(parts[:2])


def refs_list(path):
    d = ref_dir(path)
    out = {"dir": (d + "/references") if d else None, "items": [], "can_add": bool(d) and os.access(ROOT, os.W_OK)}
    if d:
        full = os.path.join(ROOT, d, "references")
        try:
            names = sorted(n for n in os.listdir(full) if ext_of(n) in IMAGE_EXT and not n.startswith("."))
        except OSError:
            names = []
        for n in names:
            rel = f"{d}/references/{n}"
            try:
                out["items"].append({"path": rel, "name": n, "v": version_of(rel)})
            except OSError:
                continue
    return out


def refs_add(path, name, raw):
    sources.assert_not_source(path)
    d = ref_dir(path)
    if not d or not os.access(ROOT, os.W_OK):
        raise ValidationError("This file is not in a project folder yet, so there is nowhere to keep reference photos.")
    assert_writable(d)
    if not raw:
        raise ValidationError("That picture file is empty.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise PayloadTooLarge("That picture is too big (over 25 MB).")
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        im = ImageOps.exif_transpose(im)
    except Exception:
        raise ValidationError("That file is not a picture the site can read (use JPG, PNG or WebP).")
    im = im.convert("RGB")
    im.thumbnail((2400, 2400))

    full = os.path.realpath(os.path.join(ROOT, d, "references"))
    if not full.startswith(ROOT + os.sep):
        raise ForbiddenError("Invalid reference folder.")

    base = re.sub(r'[\x00-\x1f\\/:*?"<>|]', "", os.path.splitext(os.path.basename(str(name)))[0]).strip(". ")
    base = clip_name(base, 80) or "reference"
    with fs_lock:
        old_umask = os.umask(0)
        try:
            os.makedirs(full, mode=0o777, exist_ok=True)
        finally:
            os.umask(old_umask)
        dst, i = os.path.join(full, base + ".jpg"), 2
        while os.path.exists(dst):
            dst = os.path.join(full, f"{base} ({i}).jpg")
            i += 1
        tmp = f"{dst}.{os.getpid()}.{threading.get_ident()}.part"
        try:
            im.save(tmp, "JPEG", quality=88)
            os.chmod(tmp, 0o666)
            os.rename(tmp, dst)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    log(f"reference photo {os.path.relpath(dst, ROOT)}")
    return refs_list(path)


def refs_delete(path, file):
    sources.assert_not_source(path)
    sources.assert_not_source(file)
    d = ref_dir(path)
    file = (file or "").strip("/")
    if not d or os.path.dirname(file) != d + "/references" or ext_of(file) not in IMAGE_EXT:
        raise ValidationError("That is not one of this project's reference photos.")
    assert_writable(file)
    expected_dir = os.path.realpath(os.path.join(ROOT, d, "references"))
    full = os.path.realpath(os.path.join(ROOT, file))
    if not full.startswith(expected_dir + os.sep) or not full.startswith(ROOT + os.sep):
        raise ForbiddenError("Invalid reference photo path.")
    with fs_lock:
        if os.path.isfile(full):
            os.remove(full)
            try:
                os.rmdir(os.path.dirname(full))
            except OSError:
                pass
    return refs_list(path)


def refs_bundle(path):
    """Model file + project's reference photos as one stored zip."""
    path = (path or "").strip("/")
    name = path.rsplit("/", 1)[-1]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr(name, read_bytes(path))
        for it in refs_list(path)["items"]:
            z.write(os.path.join(ROOT, it["path"]), "references/" + it["name"])
    return buf.getvalue(), os.path.splitext(name)[0] + " with reference photos.zip"


# ------------------------------------------------------------------ Uploads, 30-day trash & project rename
def write_state():
    """Can the site write to the library, and if not, is that the mount (read-only on purpose) or the owner?"""
    if os.access(ROOT, os.W_OK):
        return "ok"
    try:
        if os.statvfs(ROOT).f_flag & os.ST_RDONLY:
            return "readonly"
    except OSError:
        pass
    return "owner"


def no_write(verb):
    """Why the site can't add/change/move files, and what to do about it."""
    if write_state() == "readonly":
        return f"Your models folder is mounted read-only, so the site only looks and can't {verb} files."
    return (f"The site can't {verb} files: it runs as user {os.getuid()} and may not write to your models folder. "
            "Make the folder writable for that user, or start the container as the folder's owner "
            "(--user, or user: in Compose).")


def save_upload(name, rfile, n, version_of_path="", into_dir=""):
    sources.assert_not_source(version_of_path)
    sources.assert_not_source(into_dir)
    if filer is None or not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("add"))
    name = os.path.basename(str(name).replace("\\", "/")).strip()
    name = re.sub(r'[\x00-\x1f:*?"<>|]', "", name).lstrip(".").strip()
    name = clip_name(name[:len(name) - len(ext_of(name))], 150).strip() + ext_of(name)      # a long name keeps its ending
    into = ""
    if version_of_path:
        if not name or ext_of(name) not in MODEL_EXT:
            raise ValidationError("A new version has to be an STL, 3MF, OBJ or AMF file.")
        into = ref_dir(version_of_path)
        if not into:
            raise ValidationError("That model is not in a project folder, so a version can't be added to it.")
        assert_writable(into)
    elif not name or ext_of(name) not in filer.UPLOAD_EXT:
        raise ValidationError("Only STL, 3MF, OBJ, AMF, ZIP, 7Z, RAR and TAR files can be added.")
    elif into_dir:
        into = posixpath.normpath(into_dir.strip("/"))
        if into.startswith("..") or is_protected(into) or not ref_dir(into) or not os.path.isdir(os.path.join(ROOT, into)):
            raise ValidationError("Files can only be added inside a project folder.")
    if n <= 0:
        raise ValidationError("That file is empty.")
    if n > MAX_MODEL_BYTES:
        raise PayloadTooLarge(f"That file is too big (over {MAX_MODEL_BYTES // 1024 // 1024} MB).")

    part = os.path.join(ROOT, f".upload-{secrets.token_hex(6)}.part")
    try:
        left = n
        with open(part, "wb") as f:
            while left > 0:
                buf = rfile.read(min(left, 1 << 20))
                if not buf:
                    raise ValidationError("The upload was cut off before it finished.")
                f.write(buf)
                left -= len(buf)
        os.chmod(part, 0o666)
        with fs_lock:
            if into:
                target_dir = os.path.realpath(os.path.join(ROOT, into))
                if not target_dir.startswith(ROOT + os.sep):
                    raise ForbiddenError("Invalid destination folder.")
                old_umask = os.umask(0)
                try:
                    os.makedirs(target_dir, mode=0o777, exist_ok=True)
                finally:
                    os.umask(old_umask)
            else:
                target_dir = ROOT
            dst = os.path.join(target_dir, name)
            ext = ext_of(dst)
            stem_ = dst[: len(dst) - len(ext)]
            i = 2
            while os.path.exists(dst):
                dst = f"{stem_} ({i}){ext}"
                i += 1
            os.rename(part, dst)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    log(f"upload {os.path.relpath(dst, ROOT)} ({n} bytes)")
    INDEX_WAKE.set()
    return {
        "name": os.path.basename(dst),
        "size": n,
        "path": os.path.relpath(dst, ROOT).replace(os.sep, "/") if into else "",
    }


def _protected_tree(rel):
    """The read-only library that contains rel OR sits inside rel, or None."""
    rel = (rel or "").strip("/")
    lib = settings.protected_for(rel)
    if lib is not None:
        return lib
    pre = rel + "/"
    return next((p for p in settings.protected() if p["path"] == rel or p["path"].startswith(pre)), None)


def delete_folder(path):
    """Move a project folder (or subfolder inside a category) to .trash/<date>/ (kept 30 days)."""
    path = posixpath.normpath(str(path or "").strip("/"))
    sources.assert_not_source(path)
    disk, inner = resolve(path)
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    if inner is not None or not os.path.isdir(disk):
        raise ValidationError("Only a folder of its own can be deleted, not one inside a pack.")
    lib = _protected_tree(rel)
    if lib is not None:
        raise ForbiddenError(f"Files in the {lib['label']} library cannot be changed from here.")
    parts = [p for p in rel.split("/") if p]
    if len(parts) < 2 or any(p.startswith(".") for p in parts):
        raise ValidationError("Only a project folder (inside a category) can be deleted here.")
    if not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("change"))
    pre = rel + "/"
    with QUEUE_STORE.lock:
        for it in QUEUE_STORE.load()["items"]:
            p = it.get("path", "")
            if p == rel or p.startswith(pre):
                if it.get("sending") or (it.get("ask") or {}).get("state") in ("waiting", "working"):
                    raise ValidationError("Something from this folder is being prepared right now. Delete it when that is done.")
                if it.get("status") != "printed":
                    raise ValidationError("A file in this folder is in the print queue. Remove it from the queue first.")
    with fs_lock:
        dst = os.path.join(ROOT, TRASH, time.strftime("%Y-%m-%d"), rel)
        old_umask = os.umask(0)
        try:
            os.makedirs(os.path.dirname(dst), mode=0o777, exist_ok=True)
        finally:
            os.umask(old_umask)
        i, base = 2, dst
        while os.path.exists(dst):
            dst = f"{base}.{i}"
            i += 1
        os.rename(disk, dst)
    log(f"deleted folder {rel} (in {TRASH} for {TRASH_DAYS} days)")
    INDEX_WAKE.set()
    return {"ok": True, "trash": os.path.relpath(dst, ROOT).replace(os.sep, "/"), "was": rel, "folder": True}


def in_print_queue(path):
    """Is this path waiting in the print queue right now (a queue item that has not been printed)."""
    with QUEUE_STORE.lock:
        return any(it.get("path") == path and it.get("status") != "printed" for it in QUEUE_STORE.load()["items"])


def _queued_inside(rel):
    """Whether something inside this pack is waiting in the print queue. A pack member is only ever printed
    as part of its pack, so a queued member holds the whole pack here."""
    pre = rel + "/"
    with QUEUE_STORE.lock:
        return any(it.get("path", "").startswith(pre) and it.get("status") != "printed"
                   for it in QUEUE_STORE.load()["items"])


def why_not_deletable(path):
    """Why this path could not be moved to the trash right now, in plain words, or None when delete_file
    would take it. A listing greys a file out with this before anyone clicks; delete_file still decides in
    the end, and asks the same questions here, so the two never disagree about the rules."""
    path = (path or "").strip("/")
    try:
        sources.assert_not_source(path)
    except AppError:
        return "This library is only read"
    try:
        disk, inner = resolve(path)
    except AppError:
        return "There is no such file here."
    if inner not in (None, ""):
        return "Inside a pack"
    if not os.path.isfile(disk):
        return "There is no such file here."
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    try:
        assert_writable(rel)
    except AppError:
        return "This library is only read"
    if not ref_dir(path) or ext_of(rel) not in MODEL_EXT | CAD_EXT | IMAGE_EXT | ARCH_EXT:
        return "Only models, pictures and packs inside a project folder can be moved to the trash here."
    if not os.access(ROOT, os.W_OK):
        return "This library is only read"
    if in_print_queue(path):
        return "In the print queue"
    if ext_of(rel) in ARCH_EXT and _queued_inside(rel):
        return "Something inside this pack is in the print queue"
    return None


def delete_file(path):
    """Move a model, picture, pack or project folder to .trash/<date>/ (kept 30 days). Never touches a
    read-only library."""
    path = (path or "").strip("/")
    sources.assert_not_source(path)
    disk, inner = resolve(path)
    if inner is None and os.path.isdir(disk):
        return delete_folder(path)
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    if inner not in (None, "") or not os.path.isfile(disk):
        raise ValidationError("Only a file of its own can be deleted, not one inside a pack.")
    assert_writable(rel)
    if not ref_dir(path) or ext_of(rel) not in MODEL_EXT | CAD_EXT | IMAGE_EXT | ARCH_EXT:
        raise ValidationError("Only models, pictures and packs inside a project folder can be deleted here.")
    if not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("change"))
    if in_print_queue(path):
        raise ValidationError("This file is in the print queue. Remove it from the queue first.")
    if ext_of(rel) in ARCH_EXT and _queued_inside(rel):
        raise ValidationError("Something inside this pack is in the print queue. Remove it from the queue first.")
    with fs_lock:
        dst = os.path.join(ROOT, TRASH, time.strftime("%Y-%m-%d"), rel)
        old_umask = os.umask(0)
        try:
            os.makedirs(os.path.dirname(dst), mode=0o777, exist_ok=True)
        finally:
            os.umask(old_umask)
        i, base = 2, dst
        while os.path.exists(dst):
            dst = f"{base}.{i}"
            i += 1
        os.rename(disk, dst)
    log(f"deleted {rel} (in {TRASH} for {TRASH_DAYS} days)")
    INDEX_WAKE.set()
    return {"ok": True, "trash": os.path.relpath(dst, ROOT).replace(os.sep, "/"), "was": rel}


def undelete_file(trash, was):
    sources.assert_not_source(was)
    src = os.path.realpath(os.path.join(ROOT, (trash or "").strip("/")))
    dst = os.path.realpath(os.path.join(ROOT, (was or "").strip("/")))
    troot = os.path.realpath(os.path.join(ROOT, TRASH))
    is_dir = os.path.isdir(src)
    if not src.startswith(troot + os.sep) or not (os.path.isfile(src) or is_dir) or not dst.startswith(ROOT + os.sep):
        raise ValidationError("That item is no longer in the trash.")
    orig = os.path.relpath(src, troot).replace(os.sep, "/").split("/", 1)[-1]
    rel = os.path.relpath(dst, ROOT).replace(os.sep, "/")
    orig_base = os.path.basename(orig)
    rel_base = os.path.basename(rel)
    same_base = orig_base == rel_base or (orig_base.startswith(rel_base + ".") and orig_base[len(rel_base) + 1:].isdigit())
    if (
        os.path.dirname(rel) != os.path.dirname(orig)
        or not same_base
        or _protected_tree(rel) is not None
        or any(x.startswith(".") for x in rel.split("/"))
        or (len(rel.split("/")) < 2 if is_dir else ext_of(rel) not in MODEL_EXT | CAD_EXT | IMAGE_EXT | ARCH_EXT)
    ):
        raise ValidationError("It can only be put back where it was.")
    with fs_lock:
        if os.path.exists(dst) or not os.path.isdir(os.path.dirname(dst)):
            raise ValidationError("It can't be put back: its place is taken or its folder is gone.")
        os.rename(src, dst)
    log(f"restored {was}")
    INDEX_WAKE.set()
    return {"ok": True}


def trash_purge():
    troot = os.path.join(ROOT, TRASH)
    try:
        days = os.listdir(troot)
    except OSError:
        return
    for d in days:
        try:
            if time.time() - time.mktime(time.strptime(d, "%Y-%m-%d")) > TRASH_DAYS * 86400:
                shutil.rmtree(os.path.join(troot, d))
                log(f"trash: removed {d} for good")
        except (ValueError, OSError):
            pass


def repath(old, new=None):
    """Keep queue items, collections, tags and the hidden list pointing at a moved or renamed folder/file. Several at
    once: old is {old: new} (names.path_fixer), and each list is written once."""
    import aisuggest         # late: it imports this module
    tags.repath(old, new)
    descriptions.repath(old, new)
    aisuggest.repath(old, new)
    credits.repath(old, new)
    catalogs.repath(old, new)
    mover.repath(old, new)
    ownthumb.repath(old, new)
    fix = path_fixer(old, new)
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        if any(fix(it.get(k, "")) != it.get(k, "") for it in q["items"] for k in ("path", "source")):
            for it in q["items"]:
                if it.get("source"):
                    it["source"] = fix(it["source"])
                was = it.get("path", "")
                it["path"] = fix(was)
                if it["path"] != was and it.get("title") == stem_of(was):
                    it["title"] = stem_of(it["path"])
            QUEUE_STORE.save(q)
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        rules = [col["smart"] for col in c["collections"] if isinstance(col.get("smart"), dict)]
        if any(fix(p) != p for col in c["collections"] for p in col["items"]) or \
                any(fix(r.get("path") or "") != (r.get("path") or "") for r in rules):
            for col in c["collections"]:
                col["items"] = [fix(p) for p in col["items"]]
            for r in rules:             # a smart collection's folder follows too
                if r.get("path"):
                    r["path"] = fix(r["path"])
            COLL_STORE.save(c)


def rename_project(path, name):
    """Rename a project folder (<category>/<project>). Queue items, collections, and filer logs follow."""
    path = posixpath.normpath(str(path or "").strip("/"))
    sources.assert_not_source(path)
    parts = path.split("/")
    full = os.path.realpath(os.path.join(ROOT, path))
    if (
        len(parts) != 2
        or parts[0].startswith(".")
        or parts[1].startswith(".")
        or is_protected(path)
        or not full.startswith(ROOT + os.sep)
        or not os.path.isdir(full)
    ):
        raise ValidationError("Only a project folder (one level inside a category) can be renamed here.")
    if not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("change"))
    clean_name = re.sub(r'[\x00-\x1f\\/:*?"<>|]', "", str(name or "")).strip(" .")
    clean_name = clip_name(clean_name, 80).strip(" .")
    if not clean_name:
        raise ValidationError("Type a name for the folder.")
    new = f"{parts[0]}/{clean_name}"
    if new == path:
        return {"path": path}
    if is_protected(new):
        raise ForbiddenError("That folder name is reserved.")
    dst = os.path.realpath(os.path.join(ROOT, new))
    if not dst.startswith(ROOT + os.sep):
        raise ForbiddenError("Invalid destination folder.")
    for it in QUEUE_STORE.load()["items"]:
        if it.get("path", "").startswith(path + "/") and (
            it.get("sending") or (it.get("ask") or {}).get("state") in ("waiting", "working")
        ):
            raise ValidationError("Something from this folder is being prepared right now. Rename it when that is done.")
    with fs_lock:
        if os.path.exists(dst) and new.lower() != path.lower():
            raise ValidationError(f"There is already a folder called {clean_name} in {parts[0]}.")
        os.rename(full, dst)
    repath(path, new)
    if filer is not None:
        filer.repath(DATA, path, new)
    log(f"project renamed: {path} -> {new}")
    INDEX_WAKE.set()
    return {"path": new}


# ------------------------------------------------------------------ Upload filer integration
def _inner_names(disk):
    try:
        return [n for node in archive_tree(disk).values() for n, _s, _f in node["files"]]
    except Exception:
        return []


_places_memo = [None, None, None, None]      # snapshot, credit overlay, targets, places


def _filing_places():
    """The projects an upload can join, with who made their files: {"Category/Project": {"designers":
    {lower name: [name, count]}}}. Only categories (a read-only library is never filed into); built from the index
    and the credits overlay, kept in memory until either changes."""
    snap, cov, ok = _index, credits.overlay(_index), {c for c, inbox in settings.filing_targets().items() if not inbox}
    if _places_memo[0] is snap and _places_memo[1] is cov and _places_memo[2] == ok:
        return _places_memo[3]
    ro = tuple(x["path"].strip("/") + "/" for x in settings.protected())     # read-only libraries inside a category
    out = {}
    for kind, p, *_rest in snap.entries:
        parts = p.split("/")
        if len(parts) < 2 or parts[0] not in ok or (kind == "folder") != (len(parts) == 2) or (p + "/").startswith(ro) \
                or any(r.startswith(p + "/") for r in ro):
            continue
        place = out.setdefault(parts[0] + "/" + parts[1], {"designers": {}})
        c = cov.shown.get(p) if kind in ("model", "archive") else None
        if c and c.get("creator"):
            x = place["designers"].setdefault(c["creator"].lower(), [c["creator"], 0])
            x[1] += 1
    _places_memo[:] = [snap, cov, ok, out]
    return out


def _pack_note(disk):
    """The text of a pack's readme (a licence file if it has none), at most credits.NOTE_BYTES of it."""
    notes = [(full.count("/"), not n.lower().startswith("read"), full) for node in archive_tree(disk).values()
             for n, size, full in node["files"] if credits.is_note_name(n) and size <= 4 * credits.NOTE_BYTES]
    if not notes:
        return ""
    return read_member(disk, min(notes)[2])[:credits.NOTE_BYTES].decode("utf-8", "replace")


FILING_ABOUT = {"places": _filing_places, "note": _pack_note}


_names_cache = [None, None, None]      # (index snapshot, (targets, skip), library_index) — rebuilt once per index build


def _library_names(targets):
    """The library's name index for filing suggestions, built once per index build, not per upload."""
    snap = _index
    skip = [p["path"] for p in settings.protected()]      # read-only libraries are never a place to file into
    if _names_cache[0] is not snap or _names_cache[1] != (targets, skip):
        paths = [e[1] for e in snap.entries if e[0] in ("model", "archive")]
        _names_cache[:] = [snap, (dict(targets), skip), filer.library_index(paths, targets, skip)]
    return _names_cache[2]


def _filing_collections():
    """{id: name} of the collections filing may add to: not a smart one (it fills itself)."""
    return {c["id"]: c.get("name") or "" for c in COLL_STORE.load().get("collections", []) if not c.get("smart")}


def _collection_add(cid, path):
    """Add a filed file to collection `cid`; False (nothing changed) when it is gone or smart."""
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        col = next((x for x in c["collections"] if x["id"] == cid), None)
        if col is None or col.get("smart"):
            return False
        if path not in col["items"]:
            col["items"].insert(0, path)
            COLL_STORE.save(c)
        return True


def _collection_remove(cid, path):
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        col = next((x for x in c["collections"] if x["id"] == cid), None)
        if col is not None and path in col["items"]:
            col["items"] = [x for x in col["items"] if x != path]
            COLL_STORE.save(c)


def _with_collection(s, colls):
    """A suggestion or log entry with its collection's name, or without the collection when that is gone or smart."""
    cid = s.get("collection")
    if not cid:
        return s
    if cid not in colls:
        return dict(s, collection="")
    return dict(s, collection_name=colls[cid])


def uploads():
    if filer is None:
        return {"writable": False, "auto": False, "pending": [], "filed": [], "categories": []}
    colls = _filing_collections()
    pend = filer.pending(ROOT, DATA, _inner_names, settings.filing_rules(), settings.filing_targets(),
                         _library_names(settings.filing_targets()), FILING_ABOUT)
    return {
        "writable": os.access(ROOT, os.W_OK),
        "auto": bool(FILER_ON) and settings.filing_mode() == "auto",     # the Home card's "filing itself" list
        "mode": settings.filing_mode(),
        "categories": list(settings.filing_targets()),
        "inboxes": [k for k, v in settings.filing_targets().items() if v],
        "short": dict({c["name"]: c["short"] for c in settings.categories()}, **{p["label"]: p["short"] for p in settings.protected()}),
        "pending": [dict(p, suggest=_with_collection(p["suggest"], colls)) for p in pend],
        "filed": [_with_collection(e, colls) for e in filer.recent_log(DATA)],
    }


def _picked_suggestion(path, category, into):
    """(why, how) of the suggestion for this upload when the place picked by hand is the one suggested, else
    ("", None): a choice of the user's own has no reason to show. Worked out here, not taken from the request."""
    rel = path.strip("/")
    full = os.path.join(ROOT, rel)
    if not rel or "/" in rel or rel.startswith(".") or not os.path.isfile(full):
        return "", None
    targets = settings.filing_targets()
    try:
        inner = _inner_names(full) if filer._split(rel)[1] in filer.PACK_EXT else ()
    except Exception:
        inner = ()
    try:
        s = filer.suggest(full, inner, settings.filing_rules(), filer.learned(DATA), targets,
                          _library_names(targets), FILING_ABOUT)
    except Exception:
        return "", None
    if s.get("category") != category or (s.get("project") or None) != into:
        return "", None
    return s.get("why") or "", s.get("rule")


def upload_file(body):
    if filer is None or not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("move"))
    category = str(body.get("category", ""))
    sources.assert_not_source(category)
    sources.assert_not_source(str(body.get("path", "")))
    sources.assert_not_source(str(body.get("into", "")))
    rid = str(body.get("rule") or "")      # a learned rule accepted by hand counts toward its "filed N"
    rule = next((r["id"] for r in filer.learned(DATA) if r["id"] == rid and r["to"] == category), None)
    path, into = str(body.get("path", "")), str(body.get("into", "")) or None
    why, how = _picked_suggestion(path, category, into)
    cid = str(body.get("collection") or "")         # "and add to <collection>", picked on the filing sheet
    cid = cid if cid in _filing_collections() else None
    e = filer.file_one(
        ROOT, DATA, path, category,
        str(body.get("name", "")) or None, auto=False, targets=settings.filing_targets(),
        into=into, rule=rule, why=why, how=how, collection=cid,
    )
    repath(e["src"], e["dst"])
    if cid:
        _collection_add(cid, e["dst"])
    INDEX_WAKE.set()
    return e


def upload_undo(body):
    if filer is None or not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("move"))
    e = filer.undo(ROOT, DATA, str(body.get("id", "")))
    if e.get("collection"):                 # out of the collection filing put it in, before the paths follow
        _collection_remove(e["collection"], e["dst"])
    repath(e["dst"], e["back"])
    INDEX_WAKE.set()
    return e


def learned_rules():
    """The rules learned from the user's choices, as Setup shows them."""
    if filer is None:
        return {"rules": []}
    colls = _filing_collections()
    return {"rules": [_with_collection(r, colls) for r in filer.learned(DATA, settings.filing_targets())]}


def learn_rule(body):
    """{"words", "to", "project", "collection"} saves a learned rule; {"remove": id} drops one."""
    if filer is None:
        raise ValidationError("Filing is not available on this install.")
    try:
        if body.get("remove"):
            filer.forget(DATA, str(body["remove"]))
        else:
            cid = str(body.get("collection") or "")
            filer.learn(DATA, body.get("words") or [], str(body.get("to", "")), str(body.get("project", "")),
                        targets=settings.filing_targets(), collection=cid if cid in _filing_collections() else "")
    except ValueError as e:
        raise ValidationError(str(e))
    return learned_rules()


def filing_try(body):
    """{"name"}: where an upload of that name would go, with the same suggesters as a real upload but the name
    only (nothing is read or moved) -> the suggestion plus "into", the path it would get."""
    if filer is None:
        raise ValidationError("Filing is not available on this install.")
    name = os.path.basename(str(body.get("name") or "").replace("\\", "/")).strip()[:200]
    if not name or name.startswith(".") or filer._split(name)[1] not in filer.UPLOAD_EXT:
        raise ValidationError("Try a file name that ends in " + ", ".join(sorted(filer.UPLOAD_EXT)) + ".")
    targets = settings.filing_targets()
    s = filer.suggest(name, (), settings.filing_rules(), filer.learned(DATA), targets, _library_names(targets),
                      {"places": _filing_places}, ondisk=False)
    if not s.get("category"):
        return {"category": None, "why": "Nothing matches yet: it would wait on Home", "words": s["words"]}
    s = _with_collection(s, _filing_collections())
    return {k: s.get(k) for k in ("category", "project", "why", "sure", "rule", "words", "collection")} | {
        "into": filer.would_go(ROOT, name, s, targets), "collection_name": s.get("collection_name") or ""}


def filer_pass():
    """One pass of filing by itself, as Setup's filing mode says. Returns the entries made."""
    if not FILER_ON or filer is None:
        return []
    targets = settings.filing_targets()
    made = filer.auto_pass(ROOT, DATA, targets, settings.filing_rules(), _inner_names, log,
                           library=_library_names(targets), about=FILING_ABOUT, mode=settings.filing_mode(),
                           collections=_filing_collections())
    for e in made:
        repath(e["src"], e["dst"])
        if e.get("collection"):
            _collection_add(e["collection"], e["dst"])
    if made:
        INDEX_WAKE.set()
    return made


def filer_loop():
    while True:
        time.sleep(60)
        try:
            filer_pass()
        except Exception:
            traceback.print_exc()
