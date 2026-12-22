"""Which file was made from which, kept in the data folder, so it works for read-only libraries too.

versions.json  {"version": 1, "links": {path: {"of": original, "how", "t"}}, "orphaned": [...], "undo": [...]}

The site links what it makes itself (link); a person links by hand (POST /api/versions).
"""
import os
import secrets
import time

from config import CAD_EXT, DATA, ext_of, MODEL_EXT, ValidationError
from names import path_fixer
from store import JsonStore
from tags import clean_path

STORE = JsonStore(os.path.join(DATA, "versions.json"),
                  lambda: {"version": 1, "links": {}, "orphaned": [], "undo": []})
KEEP = 20               # changes that can still be undone
MOST = 200              # files linked in one go


def _leads_to(links, path, goal):
    seen = set()
    while path and path not in seen:
        if path == goal:
            return True
        seen.add(path)
        path = (links.get(path) or {}).get("of")
    return False


def _entry(of, how):
    return {"of": of, "how": how, "t": time.strftime("%Y-%m-%d")}


def link(path, of, how, keep=False):
    """The site made `path` from `of`. Never fails what made the file. keep: a link that is there stays."""
    try:
        path, of = str(path).strip("/"), str(of).strip("/")
        if not path or not of or path == of:
            return

        def fn(d):
            links = d.setdefault("links", {})
            if (keep and path in links) or _leads_to(links, of, path):
                return
            links[path] = _entry(of, how)
            d["orphaned"] = [o for o in d.get("orphaned", []) if o.get("path") != path]

        STORE.mutate(fn)
    except Exception as e:
        from config import log
        log(f"versions: {path} could not be linked: {e!r}")


def _subject(path, exists):
    path = clean_path(path)
    if ext_of(path) not in MODEL_EXT | CAD_EXT or not exists(path):
        raise ValidationError("That model is not in the library.")
    return path


def change(body, exists):
    """{"path" | "paths", "of"} links (an empty "of" unlinks) -> {"undo"}; {"undo": id} puts a change back."""
    if not isinstance(body, dict):
        raise ValidationError("Pick the file it was made from.")
    if body.get("undo"):
        return _undo(str(body["undo"]))
    paths = body.get("paths") if isinstance(body.get("paths"), list) else [body.get("path")]
    if not paths or len(paths) > MOST or not all(isinstance(p, str) and p.strip("/ ") for p in paths):
        raise ValidationError("Pick the file it was made from.")
    of = str(body.get("of") or "")
    if of:
        of = _subject(of, exists)
        paths = [_subject(p, exists) for p in paths]
    else:
        paths = [clean_path(p) for p in paths]
    uid = secrets.token_hex(6)

    with STORE.lock:
        d = STORE.load()
        links = dict(d.get("links", {}))
        was = {}
        for p in paths:
            was[p] = links.get(p)
            if not of:
                links.pop(p, None)
            elif p == of:
                raise ValidationError("A file can't be made from itself.")
            elif _leads_to(links, of, p):
                raise ValidationError("It is the other way round: that file was made from this one.")
            else:
                links[p] = _entry(of, "hand")
        d["links"] = links
        d["undo"] = (d.get("undo", []) + [{"id": uid, "was": was}])[-KEEP:]
        STORE.save(d)
    return {"ok": True, "undo": uid}


def _undo(uid):
    with STORE.lock:
        d = STORE.load()
        e = next((x for x in d.get("undo", []) if x.get("id") == uid), None)
        if e is None:
            raise ValidationError("That change can't be undone any more.")
        links = d.setdefault("links", {})
        for p, old in e["was"].items():
            if old:
                links[p] = old
            else:
                links.pop(p, None)
        d["undo"] = [x for x in d["undo"] if x is not e]
        STORE.save(d)
    return {"ok": True}


def _row(path, printed):
    from library import version_of
    try:
        v = version_of(path)
        date = time.strftime("%Y-%m-%d", time.localtime(int(v.split("-")[0])))
    except Exception:
        v, date = "", ""
    return {"path": path, "v": v, "date": date, "printed": printed.get(path) == "printed"}


def _live(exists):
    links = STORE.load().get("links", {})
    return {p: e for p, e in links.items() if exists(p) and exists(e.get("of", ""))}


def overview(exists, printed):
    """Every link, for the cards."""
    out = {}
    for p, e in _live(exists).items():
        r = _row(p, printed)
        out[p] = {"of": e["of"], "date": r["date"], "printed": r["printed"]}
    return {"links": out}


def family(path, exists, printed):
    """One file's original and the versions made from it."""
    path = str(path or "").strip("/")
    links = _live(exists)
    e = links.get(path)
    made = [dict(_row(p, printed), how=x.get("how", "")) for p, x in links.items() if x.get("of") == path]
    return {"path": path, "of": dict(_row(e["of"], printed), how=e.get("how", "")) if e else None,
            "versions": sorted(made, key=lambda r: (r["date"], r["path"].lower()), reverse=True)}


def repath(old, new=None):
    fix = path_fixer(old, new)

    def moved(e):
        return dict(e, of=fix(e.get("of", "")))

    with STORE.lock:
        d = STORE.load()
        now = dict(d,
                   links={fix(p): moved(e) for p, e in d.get("links", {}).items()},
                   orphaned=[dict(moved(o), path=fix(o.get("path", ""))) for o in d.get("orphaned", [])],
                   undo=[dict(u, was={fix(p): e and moved(e) for p, e in u["was"].items()})
                         for u in d.get("undo", [])])
        if now != d:
            STORE.save(now)


def sweep(exists):
    """Index pass, as tags.sweep: a link whose file or original is gone waits in "orphaned" and returns with it."""
    with STORE.lock:
        d = STORE.load()
        links, orph = d.setdefault("links", {}), d.setdefault("orphaned", [])
        there = lambda p, of: exists(p) and exists(of)  # noqa: E731
        gone = [p for p, e in links.items() if not there(p, e.get("of", ""))]
        back = [o for o in orph if there(o.get("path", ""), o.get("of", ""))]
        if not gone and not back:
            return
        for o in back:
            orph.remove(o)
            links.setdefault(o["path"], {k: o[k] for k in ("of", "how", "t") if k in o})
        for p in gone:
            orph.append(dict(links.pop(p), path=p))
        STORE.save(d)
