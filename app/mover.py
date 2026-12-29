"""Moving files and folders inside the library, with Undo.

Everything is checked before anything is touched, and what does move, moves as one step: when a rename fails, or a list
in the data folder can't be written, all of it goes back. Tags, collections, catalogs, credits, the queue and the
filing log follow through library.repath and filer.repath, each written once however many files move.

A project's reference pictures live in <category>/<project>/references. They come along with a project folder by
themselves; they are carried over to the new project when that folder ends up inside another project, or when the last
model of a project moves out of it.

The last KEEP moves are in <data>/moves.json, so Undo works after a restart; a later rename or move of a folder is
followed there too (repath, called by library.repath).
"""
import errno
import os
import posixpath
import re
import secrets
import time

import library
import settings
import sources
from config import (
    ARCH_EXT, CAD_EXT, DATA, FILAMENT_FILE, GCODE_EXT, IMAGE_EXT, MODEL_EXT, ROOT, AppError, NotFound, ValidationError, ext_of,
    filer, is_junk, log, stem_of,
)
from names import clip_name, fold, path_fixer
from store import QUEUE_STORE, JsonStore

KEEP = 50                       # moves that can be undone
MOST_PATHS = 1000               # in one move
MOST_TARGETS = 50
PICTURES = "references"
MODELS = "source"
STORE = JsonStore(os.path.join(DATA, "moves.json"), lambda: {"version": 1, "moves": []})
# one move: {"id", "t", "to": folder picked, "items": [[from, to], ...], "pictures": [[from, to], ...],
#            "made": [folders it made], "undone"?: time}


def _disk(rel):
    return os.path.join(ROOT, rel)


def _name(rel):
    return rel.rsplit("/", 1)[-1]


def _parent(rel):
    return rel.rpartition("/")[0]


def _shown(rel):
    return rel.replace("/", " / ")


def _clean(path):
    p = posixpath.normpath(str(path or "").strip("/"))
    return "" if p == "." else p


# ------------------------------------------------------------------ Checks (nothing is changed here)
def _movable(rel):
    """Refuse, in plain words, a path that can't be moved."""
    name = _name(rel)
    sources.assert_not_source(rel)
    try:
        disk, inner = library.resolve(rel)
    except NotFound:
        raise ValidationError(f"{name or 'That file'} is not there any more. Reload the page.")
    if inner:
        raise ValidationError(f"{name} is inside a pack. Only the whole pack can be moved.")
    is_dir = os.path.isdir(disk)
    if "/" not in rel:
        raise ValidationError(f"{name} is one of the library's main folders, which stay where they are." if is_dir
                              else f"{name} is not filed yet. Pick a place for it on Home first.")
    if os.path.islink(_disk(rel)):
        raise ValidationError(f"{name} is a link to another place, so it can't be moved from here.")
    for p in {rel, os.path.relpath(disk, ROOT).replace(os.sep, "/")}:       # also when a folder above it is a link
        library.assert_writable(p)
        lib = library._protected_tree(p)
        if lib is not None:
            raise ValidationError(f"{name} holds the {lib['label']} library, which can only be read.")
    if FILAMENT_FILE == rel or FILAMENT_FILE.startswith(rel + "/"):
        raise ValidationError(f"{name} holds your filament list, so it has to stay where it is.")
    return is_dir


def _place(to):
    """Refuse a folder nothing can be moved into."""
    if not to:
        raise ValidationError("Pick a folder to move to.")
    sources.assert_not_source(to)
    try:
        disk, inner = library.resolve(to)
    except NotFound:
        raise ValidationError("That folder is not there any more. Reload the page.")
    if inner is not None:
        raise ValidationError(f"{_name(to)} is a pack. Files can't be moved into a pack.")
    if not os.path.isdir(disk):
        raise ValidationError(f"{_name(to)} is not a folder.")
    library.assert_writable(to)
    library.assert_writable(os.path.relpath(disk, ROOT).replace(os.sep, "/"))
    if not os.access(disk, os.W_OK):
        raise ValidationError(library.no_write("move"))


def _new_name(name):
    out = re.sub(r'[\x00-\x1f\\/:*?"<>|]', "", str(name or "")).strip(" .")
    out = clip_name(out, 80).strip(" .")
    if not out or is_junk(out):
        raise ValidationError("Type a name for the new folder.")
    return out


def _not_busy(rels, sending):
    """Refuse while something inside rels is on its way to the printer or being prepared by a helper. A file that
    only waits in the queue may move. sending: a job is being read for the printer right now, and its item doesn't
    say so yet, so any waiting item could be the one."""
    inside = path_fixer({r: "" for r in rels})
    for it in QUEUE_STORE.load()["items"]:
        p = it.get("path", "")
        if inside(p) == p:
            continue
        if it.get("sending") or (it.get("ask") or {}).get("state") in ("waiting", "working") \
                or (sending and it.get("status") != "printed"):
            raise ValidationError(f"{_name(p)} is being prepared for the printer right now. Move it when that is done.")


def _free(rel, taken=()):
    """rel, or rel with " (2)" and up before its ending when that name is in use. taken: lower-case paths."""
    ext = ext_of(rel)
    stem, out, i = rel[:len(rel) - len(ext)], rel, 2
    while out.lower() in taken or os.path.lexists(_disk(out)):
        out = f"{stem} ({i}){ext}"
        i += 1
    return out


def _plan(paths, to, dest):
    """[[from, to], ...] for moving paths into dest (the folder picked, or the new one inside it)."""
    kinds = {}
    for p in paths:
        if p not in kinds:
            kinds[p] = _movable(p)
    inside = path_fixer({p: "" for p, is_dir in kinds.items() if is_dir})
    models = f"{dest}/{MODELS}"
    has_models = dest.count("/") == 1 and os.path.isdir(_disk(models))
    items, taken = [], set()
    for p, is_dir in kinds.items():
        if inside(_parent(p)) != _parent(p):
            continue                    # its folder is in the list too: it goes along
        if is_dir and (to == p or to.startswith(p + "/")):
            raise ValidationError(f"{_name(p)} can't be moved into itself.")
        into = models if has_models and not is_dir and ext_of(p) in MODEL_EXT | CAD_EXT | ARCH_EXT else dest
        if into == _parent(p):
            continue                    # already there
        new = f"{into}/{_name(p)}"
        if is_dir and (new.lower() in taken or os.path.lexists(_disk(new))):
            raise ValidationError(f"There is already a folder called {_name(p)} in {_shown(into)}.")
        if not is_dir:
            new = _free(new, taken)
        library.assert_writable(new)
        taken.add(new.lower())
        items.append([p, new])
    if not items:
        raise ValidationError(f"Already in {_shown(dest)}.")
    return items


# ------------------------------------------------------------------ Reference pictures
def _project(rel, is_dir):
    """The project a file or folder belongs to, or None in a category's own folder."""
    parts = rel.split("/")
    return "/".join(parts[:2]) if len(parts) >= (2 if is_dir else 3) else None


def _pictures(project):
    try:
        return [n for n in sorted(os.listdir(_disk(f"{project}/{PICTURES}")))
                if ext_of(n) in IMAGE_EXT and not n.startswith(".")]
    except OSError:
        return []


def _has_models(project):
    for _dir, dirs, names in os.walk(_disk(project)):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        if any(ext_of(n) in MODEL_EXT | CAD_EXT | ARCH_EXT | GCODE_EXT and not is_junk(n) for n in names):
            return True
    return False


def _pictures_to_carry(items):
    """[(folder the pictures were in, where that folder is now, project they go to)], once the items have moved."""
    out, seen = [], set()
    for old, new in items:
        is_dir = os.path.isdir(_disk(new))
        if not is_dir and ext_of(new) not in MODEL_EXT | CAD_EXT | ARCH_EXT | GCODE_EXT:
            continue
        was, now = _project(old, is_dir), _project(new, is_dir)
        if not was or not now or was == now or was in seen:
            continue
        if was == old:                              # a whole project: its pictures are already inside it
            here = new
        elif not _has_models(was):                  # its last model left
            here = was
        else:
            continue
        seen.add(was)
        if here != now:
            out.append((f"{was}/{PICTURES}", f"{here}/{PICTURES}", now))
    return out


# ------------------------------------------------------------------ Doing it, all or nothing
class _Steps:
    """Renames and new folders of one move, so they can be taken back."""

    def __init__(self):
        self.done, self.made = [], []

    def folder(self, rel):
        """Make rel and the folders above it that are missing."""
        need = []
        while rel and not os.path.isdir(_disk(rel)):
            need.append(rel)
            rel = _parent(rel)
        for r in reversed(need):
            os.mkdir(_disk(r))
            self.made.append(r)
            try:
                os.chmod(_disk(r), 0o777)
            except OSError:
                pass

    def rename(self, src, dst):
        self.folder(_parent(dst))
        if os.path.lexists(_disk(dst)):             # os.rename would replace a file
            raise FileExistsError(errno.EEXIST, "name taken", dst)
        os.rename(_disk(src), _disk(dst))
        self.done.append((src, dst))

    def back(self):
        for src, dst in reversed(self.done):
            try:
                os.rename(_disk(dst), _disk(src))
            except OSError as e:
                log(f"move: could not put back {dst} -> {src}: {e!r}")
        drop_empty(self.made)


def drop_empty(folders):
    for r in sorted(folders, key=len, reverse=True):
        try:
            os.rmdir(_disk(r))
        except OSError:
            pass                                    # something is in it, or it is gone


def _why(e):
    if e.errno == errno.EXDEV:
        return "Nothing was moved: the two folders are on different drives."
    if e.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return "Nothing was moved: the site may not write to one of these folders."
    if e.errno == errno.ENOSPC:
        return "Nothing was moved: the disk is full."
    return "Nothing was moved: the folder changed in the meantime. Reload the page and try again."


def _follow(moved):
    library.repath(moved)
    if filer is not None:
        filer.repath(DATA, moved)


def _run(rels, work, record):
    """work(steps) -> {old path: new path}; then every list follows and record(store data) notes the move. When any of
    it fails, the files and the lists go back to how they were."""
    import queue_service
    free = queue_service.send_lock.acquire(blocking=False)      # held: no job is read for the printer meanwhile
    try:
        with library.fs_lock:
            _not_busy(rels, not free)
            steps, moved, before = _Steps(), {}, STORE.load()
            try:
                moved = work(steps)
                _follow(moved)
                STORE.mutate(record)
            except Exception as e:
                steps.back()
                _follow_back(moved, before)
                if isinstance(e, AppError):
                    raise
                log(f"move failed, all put back: {e!r}")
                raise ValidationError(_why(e) if isinstance(e, OSError) else
                                      "Nothing was moved: something went wrong. The server's log says what.") from e
    finally:
        if free:
            queue_service.send_lock.release()
    library.paths_moved(moved)
    library.INDEX_WAKE.set()


def _follow_back(moved, before):
    try:
        if moved:
            _follow({new: old for old, new in moved.items()})
        if STORE.load() != before:
            STORE.save(before)
    except Exception as e:
        log(f"move: a list in the data folder could not be put back: {e!r}")


def move(body):
    """POST /api/move: {"paths", "to", "new"?} moves, {"undo": id} puts a move back."""
    if not isinstance(body, dict):
        raise ValidationError("Pick what to move.")
    if not os.access(ROOT, os.W_OK):
        raise ValidationError(library.no_write("move"))
    if body.get("undo"):
        return _undo(str(body["undo"]))
    paths = body.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p.strip("/ ") for p in paths):
        raise ValidationError("Pick what to move.")
    if len(paths) > MOST_PATHS:
        raise ValidationError(f"That is more than {MOST_PATHS} files at once. Move their folder, or fewer files.")
    to = _clean(body.get("to"))
    _place(to)
    dest = to
    if body.get("new"):
        dest = f"{to}/{_new_name(body['new'])}"
        if os.path.lexists(_disk(dest)):
            raise ValidationError(f"There is already a folder called {_name(dest)} in {_shown(to)}.")
        library.assert_writable(dest)
    paths = [_clean(p) for p in paths]
    entry = {"id": secrets.token_hex(6), "t": time.strftime("%Y-%m-%d %H:%M"), "to": dest,
             "items": [], "pictures": [], "made": []}

    def work(steps):
        items = _plan(paths, to, dest)              # with the library locked: nothing else changes it now
        for old, new in items:
            steps.rename(old, new)
        for was, here, project in _pictures_to_carry(items):
            for n in _pictures(_parent(here)):
                new = _free(f"{project}/{PICTURES}/{n}")
                steps.rename(f"{here}/{n}", new)
                entry["pictures"].append([f"{was}/{n}", new])
        entry["items"], entry["made"] = items, steps.made
        return dict(items + entry["pictures"])

    def record(d):
        d["moves"] = (d["moves"] + [entry])[-KEEP:]

    _plan(paths, to, dest)                          # the refusals first, before the queue's
    _run(paths, work, record)
    log(f"moved {len(entry['items'])} to {dest}")
    return {"ok": True, "moved": [{"from": a, "to": b} for a, b in entry["items"]], "undo": entry["id"]}


def _undo(mid):
    e = next((x for x in STORE.load()["moves"] if x["id"] == mid), None)
    if e is None or e.get("undone"):
        raise ValidationError("There is nothing to undo any more.")
    result = []

    def work(steps):
        e = next(x for x in STORE.load()["moves"] if x["id"] == mid)
        for old, new in e["items"]:
            if not os.path.lexists(_disk(new)):
                raise ValidationError(f"{_name(new)} is not where it was moved to any more, so this can't be undone.")
            _movable(new)
            library.assert_writable(old)
            if os.path.isdir(_disk(new)) and os.path.lexists(_disk(old)):
                raise ValidationError(f"There is a new folder called {_name(old)} in {_shown(_parent(old))}, "
                                      "so this can't be undone.")
        moved = {}
        here = path_fixer(dict(e["items"]))         # a project's own pictures folder is still inside the moved project
        for old, new in e["pictures"]:
            if os.path.isfile(_disk(new)):          # one deleted since is no reason to refuse
                at = _free(here(old))
                steps.rename(new, at)
                moved[new] = f"{_parent(old)}/{_name(at)}"
        for old, new in reversed(e["items"]):
            back = old if os.path.isdir(_disk(new)) else _free(old)
            steps.rename(new, back)
            moved[new] = back
            result.insert(0, {"from": new, "to": back})
        return moved

    def record(d):
        for x in d["moves"]:
            if x["id"] == mid:
                x["undone"] = time.strftime("%Y-%m-%d %H:%M")

    _run([new for _old, new in e["items"]], work, record)
    drop_empty(e["made"])
    log(f"move undone: {len(result)} back from {e['to']}")
    return {"ok": True, "moved": result}


def repath(old, new=None):
    """A folder or file moved or was renamed: Undo of earlier moves still finds what they moved, and puts it back into
    a folder that has a new name since."""
    fix = path_fixer(old, new)

    def was(p):         # only the folder it was in counts: what moved now may be another file that took its old name
        return f"{fix(_parent(p))}/{_name(p)}"

    with STORE.lock:
        d = STORE.load()
        changed = False
        for e in d["moves"]:
            if e.get("undone"):
                continue
            now = {"to": fix(e["to"]), "made": [fix(p) for p in e["made"]],
                   "items": [[was(a), fix(b)] for a, b in e["items"]],
                   "pictures": [[was(a), fix(b)] for a, b in e["pictures"]]}
            if any(e[k] != v for k, v in now.items()):
                e.update(now)
                changed = True
        if changed:
            STORE.save(d)


def moved_to(path):
    """Where a recorded move took the file that was at path, or None."""
    for e in reversed(STORE.load()["moves"]):
        if not e.get("undone"):
            new = path_fixer(dict(e["items"] + e["pictures"]))(path)
            if new != path and os.path.exists(_disk(new)):
                return new
    return None


# ------------------------------------------------------------------ Where to
def _alike(path):
    """{project: how many of its files are named like path} (as filing works out where an upload belongs)."""
    if filer is None or not path:
        return {}
    words, lead = filer._sig(stem_of(path))
    if not words:
        return {}
    out = {}
    for (cat, project), p in library._library_names(settings.filing_targets()).items():
        n = sum(1 for w, first in p["files"] if filer._close(words, w) or (lead and first == lead))
        if p["name"] and p["name"] <= words:
            n += 2
        if n:
            out[f"{cat}/{project}"] = n
    return out


def targets(q="", for_path=""):
    """GET /api/move/targets: folders for_path can go to, the ones moved to lately first, then where files named like
    it are, then by name."""
    path = _clean(for_path)
    lately = {}
    for e in reversed(STORE.load()["moves"]):
        if not e.get("undone"):
            lately.setdefault(e["to"], len(lately))
    closed = tuple(p["path"] + "/" for p in settings.protected()) + tuple(s["name"] + "/" for s in sources.extras())
    here = {path, _parent(path)}
    if _name(_parent(path)) == MODELS:
        here.add(_parent(_parent(path)))
    words = fold(str(q or "")).split()

    def fits(p):
        parts = p.split("/")
        return not ((p + "/").startswith(closed) or p in here or (path and p.startswith(path + "/"))
                    or PICTURES in parts[2:] or (len(parts) == 3 and parts[2] == MODELS)
                    or any(x.startswith(".") or is_junk(x) for x in parts)
                    or not all(w in fold(p) for w in words))

    found = {e[1] for e in library.get_index().entries if e[0] == "folder"} | set(lately)
    alike = _alike(path)
    ranked = sorted((p for p in found if fits(p)),
                    key=lambda p: (lately.get(p, len(lately)), -alike.get(p, 0), _name(p).lower(), p.lower()))
    out = []
    for p in ranked:
        if os.path.isdir(_disk(p)) and os.access(_disk(p), os.W_OK):       # the index can be a minute behind
            out.append({"path": p, "label": _name(p), "in": _parent(p)})
            if len(out) == MOST_TARGETS:
                break
    return {"targets": out}
