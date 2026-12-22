"""The last library index, kept in the cache folder, so the site knows the library at once after a restart.

<cache>/index.jsonl, one JSON value per line (written and read line by line, never held twice in memory):
  the header (format, root, the user the site runs as, the rules' catalog and the library it is of), then for each
  source its head {"id", "path", "pre", "read", "notes", "found", "n"} and n items: ["folder", path, version] or
  [kind, path, version, size, mtime, ctime].
Only a copy: a file that is missing, damaged, of another library or another format is passed over, and the index pass
that follows every start puts right whatever changed meanwhile.
"""
import hashlib
import json
import os
import sys
import threading

from config import CACHE, MODEL_EXT, CAD_EXT, GCODE_EXT, ARCH_EXT, ROOT, log

FILE = os.path.join(CACHE, "index.jsonl")
FORMAT = 1              # raise it when what the index pass collects, or the lines here, change
_last = [None]          # digest of what is on disk


def _header():
    exts = sorted(MODEL_EXT | CAD_EXT | GCODE_EXT | set(ARCH_EXT))
    return {"format": FORMAT, "root": os.path.realpath(ROOT), "uid": os.getuid(), "exts": exts}


def _lines(sources, parts, cat, cat_lib):
    yield dict(_header(), lib=cat_lib, cat=cat)
    for sid, path, pre in sources:
        part = parts.get(sid)
        if part is None:
            continue
        items, stats = part["items"], part["stats"]
        times = {p: t for t, p, _k, _v in part["recent"]}
        yield {"id": sid, "path": path, "pre": pre, "read": part["read"], "notes": part["notes"], "found": part["found"],
               "n": len(items)}
        for kind, p, v in items:
            if kind == "folder":
                yield (kind, p, v)
            else:
                size, mtime, ctime = stats[p]
                yield (kind, p, v, size, times.get(p, mtime), ctime)


def save(sources, parts, cat, cat_lib):
    """Write the index when it differs from the file. sources: [(id, disk path, library path prefix)]."""
    def lines():
        for x in _lines(sources, parts, cat, cat_lib):
            yield json.dumps(x, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"

    h = hashlib.sha1()
    for ln in lines():
        h.update(ln)
    if h.digest() == _last[0] and os.path.exists(FILE):
        return False
    tmp = f"{FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.writelines(lines())
        os.replace(tmp, FILE)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    _last[0] = h.digest()
    return True


def load(sources, recent_kind):
    """-> (parts, cat, cat_lib) of the saved index, only for sources still at the same place; None when there is none.
    recent_kind(kind, path) says as what a file on disk counts for the recent list, or None."""
    h = hashlib.sha1()
    want = {tuple(s) for s in sources}
    parts = {}
    try:
        with open(FILE, "rb") as f:
            def line():
                ln = f.readline()
                h.update(ln)
                return json.loads(ln)

            head = line()
            if any(head.get(k) != v for k, v in _header().items()):
                return None
            while f.peek(1):
                src = line()
                items, recent, stats, pack = [], [], {}, None
                for _ in range(src["n"]):
                    kind, p, v, *st = line()
                    kind = sys.intern(kind)
                    if pack and p.startswith(pack):
                        v = pack_v          # one version text for all that is in a pack
                    items.append((kind, p, v))
                    if kind == "folder":
                        continue
                    size, t, ctime = st
                    stats[p] = (size, int(t), ctime)
                    if kind == "archive":
                        pack, pack_v = p + "/", v
                    elif pack and p.startswith(pack):
                        continue
                    k = recent_kind(kind, p)
                    if k:
                        recent.append((t, p, k, v))
                if (src["id"], src["path"], src["pre"]) in want:
                    parts[src["id"]] = {
                        "items": items, "recent": recent, "notes": src["notes"], "stats": stats, "found": src["found"],
                        "files": sum(1 for it in items if it[0] != "folder"), "read": src["read"]}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        log(f"index: the saved copy can't be used ({type(e).__name__}); reading the library")
        return None
    if "main" not in parts:
        return None
    _last[0] = h.digest()
    return parts, head["cat"], head["lib"]
