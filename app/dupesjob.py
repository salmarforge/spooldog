"""The duplicate finder's job: one scan run, its state in dupes.json, and what /api/dupes answers.

dupes.py does the comparing; this holds one run of it in a background thread and keeps what it found in the
data folder, so the page can ask how far the scan got, stop it, carry on later, and hide a group it is not
interested in. Pausing waits where the scan stands and resumes from there; a run the site lost to a restart
reads as paused, and resuming it starts again from the beginning - nobody is shown a scan that is not
happening. Groups are kept by an id made from the paths in them, which is how a dismissed group stays
dismissed across a re-scan and how Undo brings it back.

What comes back is the list a person chooses from: each file's size and time, whether it sits inside a pack,
and whether it could be moved to the trash at all - asked with library.why_not_deletable, the same questions
delete_file asks, so the page never offers to delete something the site would refuse. Which copy to keep is
decided here, for certain groups only: a copy inside a pack when its pack sits in the same project as a loose
copy, else the copy filed in a project folder - ahead of an older copy lying outside any project - else the
oldest, and no copy at all when what is left over is only a pack member inside another project's pack.

Folders that are only read (sources.py) are looked through too. Their copies carry "source", the folder's
name, and can never be moved to the trash. They don't change which of two copies in the library itself is
kept; beside a single copy in the library the older one is kept, and "why" says where the kept copy is. When
that is the folder that is only read, "keep_source" names it: the page then leaves the group out of Keep
recommended, since such a folder may be a backup or a drive that is not always there.
A "moved" or "shape" group
(only alike) is "certain": false and has no copy to keep, so Keep recommended never touches it; it carries
"how" (and "score" for shape) from dupes.py. A file the person deleted in the meantime is left
out when the list is read again, and a group that has one file left disappears with it.

What one scan read of each file (hashes, mesh keys, shape signatures) is kept in <cache>/dupes-memo.json, so
the next scan only reads files that changed.

/api/delete gains the same care: delete_checked is delete_file after a look at the file's time, so a file
that changed since the list was made is not thrown away on the strength of an out-of-date list.
"""
import hashlib
import json
import os
import re
import threading
import time
import zipfile

import dupes
import dupefolders
import library
import settings
import sources
from config import CACHE, DATA, ROOT, AppError, ext_of, log
from store import JsonStore

LABELS = {"exact": "Exact copies", "mesh": "Same model, another file",
          "moved": "Same triangles, moved", "shape": "Same shape",
          "folder": "Same models in two folders", "pack-folder": "A pack and its unpacked folder",
          "overlap": "A pack inside a bigger bundle", "filler": "One file in many folders"}
CERTAIN = {"exact", "mesh", "folder", "pack-folder"}     # only these ever get a copy to keep
PACK_KEEP = "Inside a pack"
OLDEST_KEEP = "Oldest copy"
LIBRARY_KEEP = "In the main library"
PACK_SIDE_KEEP = "Whole pack"
FILED_KEEP = "Filed copy"
NOTHING_KEEP = "Nothing here can be moved to the trash"
OTHER_PACK_KEEP = "A copy here is inside a pack in another project, which can only be moved to the trash as a whole"
RESTART_MSG = "Stopped by a restart. Resume starts again from the beginning."
CHANGED_MSG = "This file changed since the list was made. Analyze again."
NOT_RUNNING_MSG = "Nothing is looking for duplicates right now."
PAUSE_MSG = "Paused. Resume carries on from where it stopped."
SAVE_EVERY = 250         # how many files between two writes of the progress counters

_ID = re.compile(r"^[0-9a-f]{12}$")
_lock = threading.RLock()
_go = threading.Event()               # set: the running thread may carry on; pause clears it, resume sets it
_go.set()
_thread = None
_progress = {"done": 0, "total": 0}
_STATE = None           # dupes.json, made on first use so its cache outlives one request


def _default():
    return {"version": 1, "state": "never", "started": None, "finished": None, "done": 0, "total": 0,
            "message": None, "groups": [], "skipped": [], "dismissed": []}


def _state():
    """dupes.json, made once so its cache outlives a single request."""
    global _STATE
    if _STATE is None:
        _STATE = JsonStore(os.path.join(DATA, "dupes.json"), _default)
    return _STATE


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def _stamp(date_time):
    """A file's date inside a pack (the pack carries its own) as a time."""
    try:
        return time.mktime(tuple(date_time) + (0, 0, -1))
    except (ValueError, OverflowError):
        return None


def _group_id(paths):
    """A group's id: the paths it was found with, hashed. The same copies give the same id, so a dismissed
    group is still the same group after a re-scan."""
    return hashlib.sha1("\n".join(sorted(paths)).encode("utf-8")).hexdigest()[:12]


def _live():
    return _thread is not None and _thread.is_alive()


# ------------------------------------------------------------------ one file of a group, read now
def _file(path):
    """The File a page lists for one group member, or None when it is no longer there."""
    try:
        disk, inner = library.resolve(path)
    except AppError:
        return None
    in_pack = inner not in (None, "")
    if in_pack:
        try:
            with zipfile.ZipFile(disk) as z:
                info = z.getinfo(inner)
        except (OSError, KeyError, zipfile.BadZipFile):
            return None
        size = info.file_size
        mtime = _stamp(info.date_time)
        if mtime is None:
            mtime = os.stat(disk).st_mtime      # a pack whose files carry no readable date
    else:
        try:
            st = os.stat(disk)
        except OSError:
            return None
        size, mtime = st.st_size, st.st_mtime
    src = _source_of(path)
    why = f"{src} is only read" if src else library.why_not_deletable(path)
    out = {"path": path, "bytes": size, "mtime": mtime, "in_pack": in_pack,
           "deletable": why is None, "why_not": why}
    if src:
        out["source"] = src
    return out


def _source_of(path):
    """The name of the folder that is only read a path lies in, or None for the library itself."""
    src, _rest = sources.split(path)
    return src["name"] if src else None


def _placed(copies, pick, when="mtime"):
    """(path to keep or None, why, the read-only folder it is in or None) for a group of copies or sides.
    pick chooses among copies that are all in the library itself, as (path or None, why)."""
    own = [c for c in copies if not c.get("source")]
    if len(own) == len(copies):
        return pick(copies) + (None,)
    if not any(c["deletable"] for c in own):
        return None, NOTHING_KEEP, None
    if len(own) > 1:
        keep, why = pick(own)
        return keep, why if keep is None else why + ", in the main library", None
    # one copy in the library: the oldest stays, the library's own when they are as old. A file inside a pack
    # of another folder never stands in for it.
    mine = own[0]
    rest = [c for c in copies if c.get("source") and not c.get("in_pack")]
    best = min([mine] + rest, key=lambda c: (c[when], c is not mine, len(c["path"]), c["path"]))
    if best is not mine:
        return best["path"], f"{OLDEST_KEEP}, in {best['source']}", best["source"]
    oldest = all(mine[when] <= c[when] for c in copies)
    return mine["path"], f"{OLDEST_KEEP}, in the main library" if oldest else LIBRARY_KEEP, None


# ------------------------------------------------------------------ one side of a folder or pack card
def _side_live(side):
    """(one side of a folder, pack or bundle card as it is now, the files standing for it), or None when
    nothing of it is left. A folder side stands for its own loose models; a pack side stands for the pack
    as one whole file, because its models can only be thrown away together with it."""
    live = [f for f in (_file(p) for p in side["units"]) if f is not None]
    models = len(side["models"]) if side["kind"] == "pack" else len(live)
    if not live or models < 1:
        return None
    out = {"path": side["path"], "kind": side["kind"], "models": models,
           "only_here": [p for p in (side.get("only_here") or []) if _file(p) is not None],
           "bytes": sum(f["bytes"] for f in live), "deletable": any(f["deletable"] for f in live),
           "mtime": min(f["mtime"] for f in live)}
    src = _source_of(side["path"])
    if src:
        out["source"] = src
    if not out["deletable"]:
        out["why_not"] = next((f["why_not"] for f in live if f["why_not"]), NOTHING_KEEP)
    if side.get("loses"):
        out["loses"] = side["loses"]
    return out, live


def _keep_side(sides):
    """Which side of a card to keep: a whole pack rather than the files unpacked beside it, a copy filed
    in a category rather than one lying loose at the top of the library, and the oldest of the rest."""
    def rank(s):
        return (s["kind"] != "pack", "/" not in s["path"], s["when"], len(s["path"]), s["path"])
    best = min(sides, key=rank)
    rest = [s for s in sides if s is not best]
    if best["kind"] == "pack" and any(s["kind"] != "pack" for s in rest):
        return best["path"], PACK_SIDE_KEEP
    if "/" in best["path"] and any("/" not in s["path"] for s in rest):
        return best["path"], FILED_KEEP
    return best["path"], OLDEST_KEEP


def _side_group(g):
    """A folder, pack or bundle card as the page sees it, or None when too little of it is left to be a
    card. Each side is read now, so a pack deleted by hand leaves its folder on its own."""
    read = [got for got in (_side_live(side) for side in g["sides"]) if got is not None]
    if len(read) < 2:
        return None
    sides = [got[0] for got in read]
    for s in sides:
        s["when"] = s.pop("mtime")
        s["mtime"] = _iso(s["when"])
    for _, live in read:
        for f in live:
            f["mtime"] = _iso(f["mtime"])
    certain = g["tier"] in CERTAIN
    if certain:
        keep, why, src = (_placed(sides, _keep_side, "when") if any(s["deletable"] for s in sides)
                          else (None, NOTHING_KEEP, None))
    else:
        keep, why, src = None, g.get("why"), None        # overlap and filler: a person decides which side to keep
    out = {"id": g["id"], "tier": g["tier"], "label": g.get("label") or LABELS[g["tier"]],
           "certain": certain, "bytes": sum(s["bytes"] for s in sides), "keep": keep, "why": why,
           "files": [f for got in read for f in got[1]], "sides": sides}
    if src:
        out["keep_source"] = src
    for key in ("beside", "count"):
        if key in g:
            out[key] = g[key]
    return out


def _project_of(rel):
    """The project folder (<category>/<project>) a copy belongs to, or None when it lies outside one. For a
    file inside a pack this is the project its own pack sits in, since a pack member only moves with its pack."""
    parts = rel.split("/")
    for i, part in enumerate(parts):
        if ext_of(part) == dupefolders.PACK_EXT:
            parts = parts[:i + 1]          # the pack itself is the copy
            break
    return "/".join(parts[:2]) if len(parts) > 2 else None


def _oldest(copies):
    return min(copies, key=lambda f: (f["mtime"], len(f["path"]), f["path"]))


def _keeper(files):
    """Which copy of a certain group to keep, and why, as (path or None, plain words).

    A copy inside a pack is kept only when that pack sits in the same project as a loose copy: the pack and
    the project it repeats belong together, and the pack can be moved to the trash whole. A pack in another
    project is left alone, because the copy it holds is not the one that project would be left with - the
    copy filed in the project is kept instead, so the project keeps a model of its own. Of the loose copies
    the filed one comes first too, ahead of an older copy lying outside any project. And when the only copy
    left over is a pack member inside another project's pack, no copy is kept at all: the group is shown
    without a recommendation, and Keep recommended leaves it alone."""
    if not any(f["deletable"] for f in files):
        return None, NOTHING_KEEP
    loose = [f for f in files if not f["in_pack"]]
    packed = [f for f in files if f["in_pack"]]
    projects = {_project_of(f["path"]) for f in loose} - {None}
    near = [f for f in packed if _project_of(f["path"]) in projects]   # the pack repeats a project it sits in
    far = [f for f in packed if f not in near]
    filed = [f for f in loose if _project_of(f["path"])]
    if near:
        keep, why = _oldest(near), PACK_KEEP
    elif loose:
        keep = _oldest(filed or loose)
        outside = len(filed) < len(loose)               # an older copy lay outside every project
        why = FILED_KEEP if _project_of(keep["path"]) and (far or outside) else OLDEST_KEEP
    else:
        keep, why = _oldest(packed), PACK_KEEP
    if far and not any(f is not keep and f["deletable"] for f in files):
        return None, OTHER_PACK_KEEP
    return keep["path"], why


def _group(g):
    """One stored group as the page sees it, or None when too few of its files are left to be a group."""
    if g.get("sides"):
        return _side_group(g)
    files = [f for f in (_file(p) for p in g["files"]) if f is not None]
    if len(files) < 2:
        return None
    certain = g["tier"] in CERTAIN
    if certain:
        keep, why, src = _placed(files, _keeper)
    else:
        keep, why, src = None, None, None       # only alike: a person decides, Keep recommended leaves it alone
    for f in files:
        f["mtime"] = _iso(f["mtime"])
    out = {"id": g["id"], "tier": g["tier"], "label": LABELS[g["tier"]], "certain": certain, "bytes": g["bytes"],
           "files": files, "keep": keep, "why": why}
    if src:
        out["keep_source"] = src
    for k in ("how", "score", "count", "why"):
        if k in g:
            out[k] = g[k]
    return out


# ------------------------------------------------------------------ Status
def status():
    """What /api/dupes answers: the run, and the last finished run's groups (dismissed ones left out)."""
    with _lock:
        st = _state().load()
        stored = st.get("state") or "never"
        live = _live()
        done, total = st.get("done") or 0, st.get("total") or 0
        message = st.get("message")
        state = stored
        if stored in ("running", "paused"):
            if live:
                state = "running" if _go.is_set() else "paused"
            else:
                state, message = "paused", RESTART_MSG
            if live:
                done, total = _progress["done"], _progress["total"]
        groups = st.get("groups") or []
        dismissed = set(st.get("dismissed") or [])
        shown = [_group(g) for g in groups if g.get("id") not in dismissed]
        hidden = sum(1 for g in groups if g.get("id") in dismissed)
        skipped = [{"path": s.get("file"), "reason": s.get("reason")} for s in (st.get("skipped") or [])]
        started, finished = st.get("started"), st.get("finished")
    return {"state": state, "done": done, "total": total, "started": _iso(started), "finished": _iso(finished),
            "message": message, "groups": [g for g in shown if g is not None], "dismissed": hidden,
            "skipped": skipped}


# ------------------------------------------------------------------ The run
def _start(st):
    global _thread
    _go.set()
    _progress["done"] = _progress["total"] = 0
    _state().save(dict(st, state="running", started=time.time(), finished=None, message=None,
                       done=0, total=0, skipped=[]))
    _thread = threading.Thread(target=_work, name="dupes", daemon=True)
    _thread.start()


MEMO = os.path.join(CACHE, "dupes-memo.json")


def _load_memo():
    """What the last scan remembered of each file (dupes.find_duplicates), or nothing."""
    try:
        with open(MEMO, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_memo(memo):
    tmp = MEMO + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(memo, f, separators=(",", ":"))
        os.replace(tmp, MEMO)
    except OSError as e:
        log("dupes: could not keep what the scan read:", repr(e))


def _work():
    def progress(done, total):
        _progress["done"], _progress["total"] = done, total
        while not _go.is_set():
            _go.wait(0.5)       # paused: wait where the scan stands, then carry on with the same file
        if done and (done % SAVE_EVERY == 0 or done == total):
            with _lock:
                _state().mutate(lambda d: d.update(state="running", done=done, total=total))

    try:
        memo = _load_memo()
        extra = [(s["name"], s["path"]) for s in sources.extras()]
        out = dupes.find_duplicates(ROOT, progress=progress, fast_shape=settings.dupes_fast_shape(), memo=memo,
                                    extra=extra)
        _save_memo(memo)
    except Exception as e:        # a scan never takes the site down
        log("dupes: the search stopped:", repr(e))
        with _lock:
            _state().mutate(lambda d: d.update(state="failed", finished=time.time(),
                                               message="The search stopped before it finished."))
        return
    with _lock:
        folded, skipped = dupefolders.fold(ROOT, out["groups"], out["skipped"], extra)
        groups = [dict({k: g[k] for k in ("how", "score", "label", "beside", "count", "why", "sides")
                        if k in g},
                       id=_group_id([s["path"] for s in g["sides"]] if g.get("sides") else g["files"]),
                       tier=g["tier"], bytes=g["bytes"], files=g["files"])
                  for g in folded]
        ids = {g["id"] for g in groups}
        st = _state().load()
        _state().save(dict(st, state="done", finished=time.time(), message=None,
                           done=out["files"], total=out["files"], groups=groups, skipped=skipped,
                           dismissed=[i for i in (st.get("dismissed") or []) if i in ids]))
        _progress["done"], _progress["total"] = out["files"], out["files"]


def analyze():
    """Start a run (202), or say one is already going (409)."""
    with _lock:
        if _live():
            return 409, {"error": "running", "message": "Already looking for duplicates."}
        _start(_state().load())
        return 202, {"state": "running"}


def pause():
    with _lock:
        st = _state().load()
        if not _live():
            if st.get("state") in ("running", "paused"):      # a run the site lost already reads paused
                return 200, {"state": "paused"}
            return 409, {"error": "not_running", "message": NOT_RUNNING_MSG}
        _go.clear()
        _state().save(dict(st, state="paused", message=PAUSE_MSG))
        return 200, {"state": "paused"}


def resume():
    with _lock:
        st = _state().load()
        if _live():
            _go.set()
            _state().save(dict(st, state="running", message=None))
            return 200, {"state": "running"}
        if st.get("state") in ("running", "paused"):          # the run stopped with the site: start again
            _start(st)
            return 200, {"state": "running"}
        return 409, {"error": "not_running", "message": NOT_RUNNING_MSG}


def _ids(body):
    raw = body.get("ids") if isinstance(body, dict) else None
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [i for i in raw if isinstance(i, str) and _ID.match(i)]


def dismiss(body, on=True):
    """Hide groups (or bring them back). Kept by group id, so a re-scan of the same copies stays hidden."""
    ids = _ids(body)
    with _lock:
        st = _state().load()
        cur = list(st.get("dismissed") or [])
        cur = list(dict.fromkeys(cur + ids)) if on else [i for i in cur if i not in set(ids)]
        _state().save(dict(st, dismissed=cur))
        known = {g.get("id") for g in (st.get("groups") or [])}
        return 200, {"dismissed": sum(1 for i in cur if i in known)}


# ------------------------------------------------------------------ Deleting what the list showed
class FileChanged(AppError):
    """The file is not the one the duplicate list was made from."""
    status = 409
    code = "changed"

    def payload(self):
        return {"error": self.code, "message": str(self)}


def delete_checked(path, mtime=None):
    """library.delete_file, but a file that changed since the list was made is refused first. mtime is the
    File's own time, sent back by the page; nothing is sent for a delete asked some other way."""
    if mtime:
        now = None
        try:
            disk, inner = library.resolve(path)
            if inner in (None, ""):
                now = _iso(os.stat(disk).st_mtime)
        except (AppError, OSError):
            now = None        # let delete_file give its own answer about a file that is not there
        if now is not None and now != str(mtime):
            raise FileChanged(CHANGED_MSG)
    return library.delete_file(path)


def route(method, path, body=None):
    """-> (status, answer) for a /api/dupes request, or None for any other path. body() reads the JSON body."""
    if not path.startswith("/api/dupes"):
        return None
    if method == "GET":
        return (200, status()) if path == "/api/dupes" else None
    if path not in ("/api/dupes/analyze", "/api/dupes/pause", "/api/dupes/resume",
                    "/api/dupes/dismiss", "/api/dupes/undismiss"):
        return None
    b = body() if body else {}
    if path == "/api/dupes/analyze":
        return analyze()
    if path == "/api/dupes/pause":
        return pause()
    if path == "/api/dupes/resume":
        return resume()
    if path == "/api/dupes/dismiss":
        return dismiss(b)
    return dismiss(b, on=False)
