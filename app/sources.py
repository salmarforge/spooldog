"""Sources: the folders Spooldog reads models from. The library folder is the main library; any folder added on
Setup is an extra source, shown as one top-level folder of the library named by the source (e.g. "Second drive/...").

Extra sources are only ever read: library.assert_writable refuses every write inside one (read_only_source).
They are kept in <data>/sources.json; their tags and notes live in the data folder like those of a read-only
library. library.py reads them one at a time after the main library and tells this module how far it got.
"""
import json
import os
import re
import threading
import time

from config import CACHE, DATA, ROOT, AppError, log, NotFound

MAIN_NAME = "Library"
_lock = threading.RLock()
_list = None                    # [{"id", "name", "path", "on"}], read from sources.json on first use
_run = {}                       # id -> {"files": int|None, "last_read": float|None}
_pass = {"waiting": [], "current": None}


class ReadOnlySource(AppError):
    status = 409
    code = "read_only_source"

    def payload(self):
        return {"error": self.code, "message": str(self)}


def _file():
    return os.path.join(DATA, "sources.json")


def _load():
    global _list
    if _list is None:
        try:
            with open(_file(), encoding="utf-8") as f:
                raw = json.load(f).get("sources")
        except (OSError, ValueError, AttributeError):
            raw = None
        out = []
        for s in raw if isinstance(raw, list) else []:
            if isinstance(s, dict) and isinstance(s.get("id"), str) and isinstance(s.get("name"), str) \
                    and isinstance(s.get("path"), str) and s["id"] != "main":
                out.append({"id": s["id"], "name": s["name"], "path": s["path"], "on": s.get("on") is not False})
        _list = out
    return _list


def _save():
    path = _file()
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    os.makedirs(DATA, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"sources": _list}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def reload():
    """Forget what was read from sources.json (tests, demo mode)."""
    global _list
    with _lock:
        _list = None
        _run.clear()


def extras(on_only=True):
    """The extra sources in the order of the list (copies), switched-on ones only by default."""
    with _lock:
        return [dict(s) for s in _load() if s["on"] or not on_only]


def get(sid):
    with _lock:
        return next((dict(s) for s in _load() if s["id"] == sid), None)


def reachable(path):
    return os.path.isdir(path) and os.access(path, os.R_OK | os.X_OK)


def assert_there(rel):
    """A folder of an extra source whose drive is gone says so, not that it was moved."""
    src, _rest = split(rel)
    if src is not None and not reachable(src["path"]):
        raise NotFound(f"Spooldog can't reach “{src['name']}” right now. Check that the drive or share is connected.",
                       code="source_gone")


def split(rel):
    """-> (source, rest) when the library path rel is inside a switched-on extra source, else (None, rel)."""
    rel = (rel or "").strip("/")
    top, _, rest = rel.partition("/")
    if not top:
        return None, rel
    with _lock:
        for s in _load():
            if s["on"] and s["name"] == top:
                return dict(s), rest
    return None, rel


def disk_of(rel):
    """Where a library path is on disk (no checks: library.resolve does those)."""
    src, rest = split(rel)
    base = src["path"] if src else ROOT
    return os.path.join(base, rest) if rest else base


def assert_not_source(rel):
    src, _rest = split(rel)
    if src is not None:
        raise ReadOnlySource(f"{src['name']} is a folder Spooldog only reads. Copy the file into the main library to change it.")


# ------------------------------------------------------------------ How far the index got (library.py calls these)
def pass_begin(ids):
    with _lock:
        _pass["waiting"], _pass["current"] = list(ids), None


def reading(sid):
    with _lock:
        if sid in _pass["waiting"]:
            _pass["waiting"].remove(sid)
        _pass["current"] = sid


def read_done(sid, files):
    with _lock:
        _run[sid] = {"files": files, "last_read": time.time() if files is not None else (_run.get(sid) or {}).get("last_read")}
        if files is None:
            _run[sid]["files"] = 0
        if _pass["current"] == sid:
            _pass["current"] = None


def pass_end():
    with _lock:
        _pass["waiting"], _pass["current"] = [], None


def current_name():
    """The name of the source being read now, or None."""
    with _lock:
        sid = _pass["current"]
        if sid is None:
            return None
        if sid == "main":
            return MAIN_NAME
        return next((s["name"] for s in _load() if s["id"] == sid), None)


# ------------------------------------------------------------------ API
def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def _entry(s, main=False):
    import scanner
    sid = s["id"]
    with _lock:
        run = dict(_run.get(sid) or {})
        current, waiting = _pass["current"], list(_pass["waiting"])
    msg = None
    if not s["on"]:
        state = "off"
    elif not main and not reachable(s["path"]):
        state = "missing"
        msg = f"Can't reach {s['path']} right now. Check that the drive is mounted."
    elif current == sid:
        state = "reading"
    elif sid in waiting or (not main and not run):      # just added or switched on: not read yet
        state = "waiting"
    else:
        state = "ok"
    watching = scanner.watch_mode(None if main else sid) if s["on"] else "off"
    return {"id": sid, "name": s["name"], "path": s["path"], "main": main, "on": s["on"], "state": state,
            "files": run.get("files") or 0, "last_read": _iso(run.get("last_read")), "message": msg,
            "watching": watching}


def listing():
    main = {"id": "main", "name": MAIN_NAME, "path": ROOT, "on": True}
    return {"sources": [_entry(main, main=True)] + [_entry(s) for s in extras(on_only=False)]}


def _bad(msg):
    return 400, {"error": "bad_source", "message": msg}


def _main_tops():
    try:
        return {e.name.lower() for e in os.scandir(ROOT) if e.is_dir() and not e.name.startswith(".")}
    except OSError:
        return set()


def _check_name(name, skip_id=None):
    if not isinstance(name, str) or not name.strip():
        return "Give the source a name."
    name = name.strip()
    if "/" in name or "\\" in name:
        return "A source's name can't have a / in it."
    if name.startswith("."):
        return "A source's name can't start with a dot."
    if len(name) > 80:
        return "That name is too long; keep it under 80 letters."
    low = name.lower()
    if low == MAIN_NAME.lower() or any(s["name"].lower() == low for s in _load() if s["id"] != skip_id):
        return f"There is already a source called {name}. Pick another name."
    if low in _main_tops():
        return f"The main library already has a folder called {name}. Pick another name."
    return None


def _inside(a, b):
    """True when folder a is b or inside it."""
    return a == b or a.startswith(b.rstrip(os.sep) + os.sep)


def _check_path(path):
    if not isinstance(path, str) or not path.strip():
        return None, "Give the folder's full path inside the container, for example /mnt/second."
    path = path.strip()
    if not os.path.isabs(path):
        return None, "The path has to be a full path inside the container, starting with /."
    real = os.path.realpath(path)
    if not os.path.isdir(real):
        return None, f"There is no folder at {path} inside the container. Mount it in your compose file first."
    if not os.access(real, os.R_OK | os.X_OK):
        return None, f"Spooldog can't read {path} (no permission)."
    for what, other in (("the main library", ROOT), ("Spooldog's data folder", os.path.realpath(DATA)),
                        ("Spooldog's cache folder", os.path.realpath(CACHE))):
        if real == other:
            return None, f"That folder is {what}."
        if _inside(real, other):
            return None, f"That folder is inside {what}."
        if _inside(other, real):
            return None, f"That folder holds {what}; pick a folder beside it."
    for s in _load():
        o = os.path.realpath(s["path"])
        if real == o:
            return None, f"That folder is already the source {s['name']}."
        if _inside(real, o):
            return None, f"That folder is inside the source {s['name']}."
        if _inside(o, real):
            return None, f"That folder holds the source {s['name']}; remove that one first."
    return real, None


def add(body):
    with _lock:
        _load()
        bad = _check_name(body.get("name"))
        if bad:
            return _bad(bad)
        path, bad = _check_path(body.get("path"))
        if bad:
            return _bad(bad)
        ids = {s["id"] for s in _list}
        n = 1
        while f"s{n}" in ids:
            n += 1
        s = {"id": f"s{n}", "name": body["name"].strip(), "path": path, "on": True}
        _list.append(s)
        _save()
    log(f"sources: added {s['name']}")
    import library
    library.sources_changed()
    return 201, {"source": _entry(s)}


def change(sid, body):
    import library
    if sid == "main":
        return _bad("The main library is always on and can't be renamed here.")
    with _lock:
        s = next((x for x in _load() if x["id"] == sid), None)
        if s is None:
            return 404, {"error": "not_found", "message": "That source is not on the list."}
        on, name = body.get("on"), body.get("name")
        if on is not None and not isinstance(on, bool):
            return _bad("on is true or false.")
        if name is not None:
            bad = _check_name(name, skip_id=sid)
            if bad:
                return _bad(bad)
            name = name.strip()
        old_name, was_on = s["name"], s["on"]
        if name is not None:
            s["name"] = name
        if on is not None:
            s["on"] = on
        if not s["on"]:
            _run.pop(sid, None)
        _save()
        out = dict(s)
    if name is not None and name != old_name:
        library.source_renamed(sid, old_name, name)
        log(f"sources: renamed {old_name} to {name}")
    if was_on != out["on"]:
        log(f"sources: {out['name']} switched {'on' if out['on'] else 'off'}")
        if not out["on"]:
            library.source_dropped(sid, out["name"])
    library.sources_changed()
    return 200, {"source": _entry(out)}


def remove(sid):
    import library
    if sid == "main":
        return _bad("The main library can't be removed.")
    with _lock:
        s = next((x for x in _load() if x["id"] == sid), None)
        if s is None:
            return 404, {"error": "not_found", "message": "That source is not on the list."}
    n = library.source_dropped(sid, s["name"], forget=True) if s["on"] else 0
    with _lock:
        _list[:] = [x for x in _list if x["id"] != sid]
        _run.pop(sid, None)
        _save()
    library.sources_changed()
    log(f"sources: removed {s['name']} ({n} files forgotten; nothing on the source was touched)")
    return 200, {"removed": sid, "files_forgotten": n}


def route(method, path, body=None):
    """-> (status, answer) for /api/sources, or None for any other path. body() reads the JSON body."""
    if path != "/api/sources" and not path.startswith("/api/sources/"):
        return None
    sid = path[len("/api/sources/"):] if path.startswith("/api/sources/") else ""
    if sid and not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", sid):
        return 404, {"error": "not_found", "message": "That source is not on the list."}
    if method == "GET" and not sid:
        return 200, listing()
    if method == "POST" and not sid:
        b = body() if body else {}
        return add(b if isinstance(b, dict) else {})
    if method == "PATCH" and sid:
        b = body() if body else {}
        return change(sid, b if isinstance(b, dict) else {})
    if method == "DELETE" and sid:
        return remove(sid)
    return None
