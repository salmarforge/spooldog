"""The index of the whole library, its extra sources, and the thread that keeps it current."""
import json
import os
import re
import threading
import time
import traceback

import catalogs
import credits
import descriptions
import index_cache
import scanner
import settings
import sources
import tags
import versions
from config import (
    ARCH_EXT, CACHE, CAD_EXT, DATA, GCODE_EXT, MODEL_EXT, ROOT, AppError, catalog, ext_of, is_junk, log, mem_mb,
)
from library_read import (
    INDEX_WAKE, archive_index, archive_tree, file_version, fs_lock, is_protected, pack_stamp, path_exists, read_member,
)
from names import fold, odd_name, shown_name
from library_changes import repath, trash_purge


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
_parts = {}                     # source id -> {"items", "recent", "notes", "stats", "found", "files", "read"}
_main_cat = [{}, b'{"rows": null}', {}, None]       # catalog, its JSON, search tags, the read-only lib it is of
_publish_lock = threading.RLock()
_made_of = [None]               # what the current snapshot was made from (_ingredients)
_saved = [None]                 # the snapshot index_cache has
_since = []                     # while a source is read: what was moved or deleted meanwhile, for its listing too
_reading = [False]
_taken = {}                     # deleted path -> [(source id, what it was in that part)], for Undo


def _recent_kind(kind, p):
    """As what a file on disk counts for the recent list; None for G-code and what is in the Archive."""
    if kind == "gcode" or p.rpartition("/")[0].startswith("Archive"):
        return None
    return kind


def _pack_ranges(items):
    """{pack path: (first, end)} of what is inside each pack: it follows the pack in the items."""
    out, cur, start = {}, None, 0
    for i, (_kind, p, _v) in enumerate(items):
        if cur is not None and not p.startswith(cur + "/"):
            out[cur] = (start, i)
            cur = None
        if _kind == "archive":
            cur, start = p, i + 1
    if cur is not None:
        out[cur] = (start, len(items))
    return out


def _walk(base, pre, found, old=None):
    """One source's files: library paths start with pre ("" for the main library, "<name>/" for a source).
    old: the part of the last pass; a pack or model that has not changed since is not opened again."""
    old_items, old_stats, old_found = (old["items"], old["stats"], old["found"]) if old else ((), {}, {})
    packs = _pack_ranges(old_items)
    # times are whole seconds: what changed in the very seconds it was read may have changed again unseen
    read, settled = int(time.time()), old["read"] - 1 if old else 0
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
        for n in [n for n in dirnames + filenames if odd_name(n) and not n.startswith(".")]:
            scanner.found(found, f"{rel_dir}/{shown_name(n)}".strip("/"),
                          "The name has letters that can't be read here, so it is left out. Rename it to see it.")
        dirnames[:] = [d for d in dirnames if not odd_name(d)]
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
                v = file_version(fn, st)
            except OSError:
                continue
            stats[p] = (st.st_size, int(st.st_mtime), int(st.st_ctime))
            same = old_stats.get(p) == stats[p] and stats[p][2] < settled and p not in old_found
            kind = "archive" if x in ARCH_EXT else "gcode" if x in GCODE_EXT else "model"
            rk = _recent_kind(kind, p)
            if rk:
                recent.append((st.st_mtime, p, rk, v))
            if kind == "archive":
                raw_items.append(("archive", p, v))
                if same and p in packs:
                    for it in old_items[slice(*packs[p])]:
                        raw_items.append(it)
                        stats[it[1]] = old_stats[it[1]]
                    continue
                try:
                    tree = archive_index(full_f, pack_stamp(st))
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
                raw_items.append((kind, p, v))
                why = None if same else scanner.model_problem(full_f, st.st_mtime, st.st_ctime, st.st_size)
                if why:
                    scanner.found(found, p, why, v)
    files = sum(1 for k, _p, _v in raw_items if k != "folder")
    return {"items": raw_items, "recent": recent, "notes": notes, "stats": stats, "found": found, "files": files,
            "read": read}


def _main_catalog():
    """Catalog of the read-only library that has one (settings); built after each read of the main library."""
    cat_lib = settings.catalog_lib()
    if catalog is not None and cat_lib is not None:
        try:
            cat = catalog.build(ROOT, cat_lib["path"], catalog.load_definition(DATA))
            if cat != _main_cat[0] or cat_lib != _main_cat[3]:
                _set_catalog(cat, cat_lib)
            log(f"catalog: {len(_main_cat[0])} items")
            return
        except Exception:
            traceback.print_exc()
    if _main_cat[0] or cat_lib != _main_cat[3]:
        _main_cat[:] = [{}, b'{"rows": null}', {}, cat_lib]


def _set_catalog(cat, cat_lib):
    rows = [
        [
            p, e["name"], e["subtitle"], e["group"], e["subgroup"] or "", e["type"] or "",
            1 if e["flag"] else 0, 1 if "group?" in e["guessed"] else 0, e["size"],
        ]
        for p, e in sorted(cat.items(), key=lambda kv: kv[1]["name"].lower())
    ]
    tags = {
        p: fold(" ".join(x for x in (e["name"], e["subtitle"], e["group"], e["subgroup"] or "", e["type"] or "") if x))
        for p, e in cat.items()
    }
    _main_cat[:] = [cat, json.dumps({"built": int(time.time()), "rows": rows}, ensure_ascii=False).encode(), tags, cat_lib]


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
            with _publish_lock:
                _since.clear()
                _reading[0] = True
                old = _parts.get(sid)
            part = _walk(os.path.realpath(base), pre, {}, old)
            if old and part == dict(old, read=part["read"]):
                old["read"] = part["read"]
                part = old          # nothing changed: _publish sees the same part and keeps the snapshot
            if sid == "main":
                _main_catalog()
            with _publish_lock:
                _reading[0] = False
                for edit in _since:
                    part = edit(sid, part)
                if sid == "main" or _still(sid, pre):
                    _parts[sid] = part
            sources.read_done(sid, part["files"])
            if sid == "main" and len(order) > 1:
                _publish()          # the main library's changes show before the extra sources are read
        sources.pass_end()
        _publish(found)
        _save_index()
    finally:
        _reading[0] = False
        sources.pass_end()


def _places():
    """[(source id, folder on disk, library path prefix)], the main library first."""
    return [("main", os.path.realpath(ROOT), "")] + [
        (s["id"], os.path.realpath(s["path"]), s["name"] + "/") for s in sources.extras() if sources.reachable(s["path"])]


def _save_index():
    try:
        with _publish_lock:
            snap, parts, cat, cat_lib = _index, dict(_parts), _main_cat[0], _main_cat[3]
        if snap is not _saved[0]:
            index_cache.save(_places(), parts, cat, cat_lib)
            _saved[0] = snap
    except Exception:           # a full or read-only cache: the next start reads the library first, as before
        traceback.print_exc()


def load_saved_index():
    """At the start: serve the index of the last run until the first pass has read the library again."""
    if _parts:
        return False
    try:
        got = index_cache.load(_places(), _recent_kind)
        if got is None:
            return False
        parts, cat, cat_lib = got
        with _publish_lock:
            _parts.update(parts)
            if cat_lib is not None and cat_lib == settings.catalog_lib():
                _set_catalog(cat, cat_lib)
            _publish()
        return True
    except Exception:
        traceback.print_exc()
        return False


def _still(sid, pre):
    cur = sources.get(sid)
    return bool(cur and cur["on"] and cur["name"] + "/" == pre)


def _ingredients(parts):
    """All a snapshot is made from. While it stays the same the snapshot is kept, and with it everything the pages
    have worked out from it (tags, credits, catalogs), so a pass that finds nothing new costs nobody anything."""
    try:
        st = os.stat(settings.catalog_rules_file())
        rules = (st.st_mtime_ns, st.st_size)
    except OSError:
        rules = None
    return (*parts, _main_cat[0]), [_main_cat[3], rules, settings.protected(),
                                    [(s["id"], s["name"]) for s in sources.extras()]]


def _same_ingredients(a, b):
    """Parts are compared as objects: a pass that found nothing new keeps the old ones."""
    return a is not None and a[1] == b[1] and len(a[0]) == len(b[0]) and all(x is y for x, y in zip(a[0], b[0]))


def _publish(found=None):
    """Swap in a snapshot made of every part, unless nothing changed; found (after a full pass) also settles issues,
    tags and credits."""
    global _index
    with _publish_lock:
        ids = ["main"] + [s["id"] for s in sources.extras()]
        parts = [_parts[i] for i in ids if i in _parts]
        for gone in [k for k in _parts if k not in ids]:
            del _parts[gone]
        cat, catalog_json, tags, cat_lib = _main_cat
        notes = [n for part in parts for n in part["notes"]]
        if found is not None:
            for part in parts:
                found.update(part["found"])
        made_of = _ingredients(parts)
        if not _same_ingredients(_made_of[0], made_of) or catalogs.read_since_build():
            raw_items, recent, stats = [], [], {}
            for part in parts:
                raw_items += part["items"]
                recent += part["recent"]
                stats.update(part["stats"])
            _index = _snapshot(raw_items, recent, stats, cat, catalog_json, tags, cat_lib)
            _made_of[0] = made_of
        else:
            _index.built = time.time()      # read again just now, and still right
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
        lp = fold(p)
        t_str = tags.get(p)
        haystack = f"{lp} {t_str}" if t_str else lp
        own = (f"{fold(name)} {t_str}" if t_str else fold(name)) if kind == "folder" else None
        entries.append((kind, p, name, fold(name), haystack, v, own))
    # a source's own top folder is in the library like any other folder
    for src in sources.extras():
        if src["id"] in _parts:
            n = src["name"]
            entries.append(("folder", n, n, fold(n), fold(n), "", fold(n)))

    return IndexSnapshot(
        entries=tuple(entries),
        recent=keep,
        built=time.time(),
        cat=cat,
        catalog_json=catalog_json,
        stats=stats,
    )


# ------------------------------------------------------------------ Moved and deleted: known at once
def _split(part, new_path):
    """part with every path run through new_path (None: it is gone); the same object when nothing changes."""
    paths = [p for _k, p, _v in part["items"]] + part["notes"]
    if all(new_path(p) == p for p in paths):
        return part
    items = [(k, new_path(p), v) for k, p, v in part["items"] if new_path(p) is not None]
    return dict(
        part, items=items,
        recent=[(t, new_path(p), k, v) for t, p, k, v in part["recent"] if new_path(p) is not None],
        notes=[new_path(p) for p in part["notes"] if new_path(p) is not None],
        stats={new_path(p): st for p, st in part["stats"].items() if new_path(p) is not None},
        found={new_path(p): it for p, it in part["found"].items() if new_path(p) is not None},
        files=sum(1 for k, _p, _v in items if k != "folder"))


def _edit_parts(edit):
    """edit(source id, part) -> part, for what is known now and for what is being read."""
    with _publish_lock:
        if _reading[0]:
            _since.append(edit)
        changed = False
        for sid, part in list(_parts.items()):
            _parts[sid] = edit(sid, part)
            changed = changed or _parts[sid] is not part
        if changed:
            _publish()


def _under(path, top):
    return path == top or path.startswith(top + "/")


def paths_moved(moved):
    """moved: {old path: new path}. The next reading confirms it."""
    def new_path(p):
        top = p
        while top:
            if top in moved:
                return moved[top] + p[len(top):]
            top = top.rpartition("/")[0]
        return p
    _edit_parts(lambda _sid, part: _split(part, new_path))


def path_deleted(path):
    had = []

    def edit(sid, part):
        inside = lambda p: _under(p, path)    # noqa: E731
        out = _split(part, lambda p: None if inside(p) else p)
        if out is not part:
            had.append((sid, {
                "items": [it for it in part["items"] if inside(it[1])],
                "recent": [r for r in part["recent"] if inside(r[1])],
                "notes": [p for p in part["notes"] if inside(p)],
                "stats": {p: st for p, st in part["stats"].items() if inside(p)},
                "found": {p: it for p, it in part["found"].items() if inside(p)}}))
        return out
    _edit_parts(edit)
    _taken[path] = list(had)
    while len(_taken) > 20:
        del _taken[next(iter(_taken))]


def path_restored(path):
    """Undo of a delete: put back what path_deleted took out."""
    had = _taken.pop(path, [])

    def edit(sid, part):
        for s, was in had:
            if s != sid:
                continue
            base = _split(part, lambda p: None if _under(p, path) else p)
            items = base["items"] + was["items"]
            part = dict(base, items=items, recent=base["recent"] + was["recent"], notes=base["notes"] + was["notes"],
                        stats={**base["stats"], **was["stats"]}, found={**base["found"], **was["found"]},
                        files=sum(1 for k, _p, _v in items if k != "folder"))
        return part
    _edit_parts(edit)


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
        if part is not None:        # a new part, never the old one changed in place: _publish tells them apart as objects
            _parts[sid] = dict(
                part,
                items=[(k, fix(p), v) for k, p, v in part["items"]],
                recent=[(t, fix(p), k, v) for t, p, k, v in part["recent"]],
                notes=[fix(p) for p in part["notes"]],
                stats={fix(p): st for p, st in part["stats"].items()},
                found={fix(p): it for p, it in part["found"].items()})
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
            versions.sweep(lambda p: p in known or path_exists(p))
    except Exception:
        traceback.print_exc()


def indexer(stop=None):
    """Read the index again every few minutes, when the app changed a file, or when the watcher saw a change
    (scanner.watch); never while scanning is paused."""
    stop = stop or threading.Event()
    load_saved_index()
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
