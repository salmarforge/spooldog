"""Tags and the hidden list: what a person adds to the library, kept in the data folder (never next to the files).

tags.json   {"version": 1, "paths": {path: [tag, ...]}, "orphaned": [{"path", "tags", "since"}]}
hidden.json {"version": 1, "paths": [path, ...], "collections": [id, ...], "orphaned": [{"path", "since"}]}

Paths are library paths as the site uses them: a file, a folder, a pack, or a file inside a pack
("Cat/Proj/kit.zip/part.stl"). A folder's tags are inherited by everything below it when read (a prefix match),
so files added later carry them without a write. Hiding a folder hides everything below it.
"""
import os
import re
import threading
import time

from config import DATA, ValidationError
from names import path_fixer
from store import JsonStore

TAGS_FILE = os.path.join(DATA, "tags.json")
HIDDEN_FILE = os.path.join(DATA, "hidden.json")
TAG_STORE = JsonStore(TAGS_FILE, lambda: {"version": 1, "paths": {}, "orphaned": []})
HIDDEN_STORE = JsonStore(HIDDEN_FILE, lambda: {"version": 1, "paths": [], "collections": [], "orphaned": []})

MAX_TAG = 40            # characters in one tag
MAX_TAGS = 40           # tags on one path
MAX_PATHS = 500         # paths in one request
_COLL_ID = re.compile(r"^[0-9a-z]{3,8}$")


def clean_tag(t):
    t = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]", "", str(t or ""))).strip()
    if t.lower().startswith("tag:"):
        t = t[4:].strip()
    return t[:MAX_TAG]


def clean_path(p):
    p = str(p or "").strip().strip("/")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or any(x == ".." or x.startswith(".") for x in parts):
        raise ValidationError(f"Not a library path: {p or '(empty)'}")
    return "/".join(parts)


def _list(body, key, limit=MAX_PATHS):
    v = body.get(key) or []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        raise ValidationError(f"{key} must be a list.")
    if len(v) > limit:
        raise ValidationError(f"At most {limit} {key} at once.")
    return v


def ancestors(p):
    """'a/b/c' -> ['a', 'a/b'] (the folders above it, outermost first)."""
    parts = p.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


# ------------------------------------------------------------------ Reading
def _sig():
    return (TAG_STORE._stat_sig(), HIDDEN_STORE._stat_sig())


def own_map():
    return TAG_STORE.load()["paths"]


def tags_of(path, catalog=None):
    """{'path', 'own', 'inherited': [{'tag', 'from'}], 'rule', 'hidden'} for one path."""
    path = clean_path(path)
    m = own_map()
    own = list(m.get(path, []))
    seen = {t.lower() for t in own}
    inherited = []
    for a in reversed(ancestors(path)):         # nearest folder first
        for t in m.get(a, []):
            if t.lower() not in seen:
                seen.add(t.lower())
                inherited.append({"tag": t, "from": a})
    rule = []
    e = (catalog or {}).get(path)
    if e:
        rule = [x for x in (e.get("group"), e.get("subgroup"), e.get("type")) if x]
    hid = HIDDEN_STORE.load()
    hset = set(hid["paths"])
    hidden_by = next((a for a in [path] + ancestors(path) if a in hset), None)
    return {"path": path, "own": own, "inherited": inherited, "rule": rule,
            "hidden": hidden_by is not None, **({"hiddenBy": hidden_by} if hidden_by not in (None, path) else {})}


class Overlay:
    """Effective tags and hidden state for every entry of one index snapshot, built once per change."""

    __slots__ = ("tags", "tags_lower", "own_lower", "hidden", "hidden_paths", "hidden_colls", "counts", "_own")

    def __init__(self, entries):
        m = self._own = TAG_STORE.load()["paths"]
        hid = HIDDEN_STORE.load()
        self.hidden_paths = set(hid["paths"])
        self.hidden_colls = set(hid.get("collections", []))
        self.tags = {}          # path -> effective tags (own, then nearest folder's, ...)
        self.tags_lower = {}    # path -> [lowercase tags]
        self.own_lower = {p: [t.lower() for t in ts] for p, ts in m.items()}
        self.hidden = set()     # entry paths hidden by themselves or a folder above
        dir_tags, dir_hidden = {}, {}

        def eff_dir(d):          # effective tags of a folder (memoised)
            r = dir_tags.get(d)
            if r is None:
                up = d.rpartition("/")[0]
                r = _merge(m.get(d, ()), eff_dir(up) if up else ())
                dir_tags[d] = r
            return r

        def hid_dir(d):
            r = dir_hidden.get(d)
            if r is None:
                up = d.rpartition("/")[0]
                r = d in self.hidden_paths or (hid_dir(up) if up else False)
                dir_hidden[d] = r
            return r

        counts = {}
        any_tags, any_hidden = bool(m), bool(self.hidden_paths)
        for kind, p, *_rest in entries:
            up = p.rpartition("/")[0]
            h = False
            if any_hidden:
                h = p in self.hidden_paths or (hid_dir(up) if up else False)
                if h:
                    self.hidden.add(p)
            if any_tags:
                ts = _merge(m.get(p, ()), eff_dir(up) if up else ())
                if ts:
                    self.tags[p] = ts
                    self.tags_lower[p] = [t.lower() for t in ts]
                    if kind != "folder" and not h:
                        for t in ts:
                            k = t.lower()
                            c = counts.get(k)
                            counts[k] = [t, 1] if c is None else [c[0], c[1] + 1]
        for ts in m.values():           # tags set only on pictures or paths outside the index still get a chip
            for t in ts:
                counts.setdefault(t.lower(), [t, 0])
        self.counts = sorted(({"tag": t, "count": n} for t, n in counts.values()),
                             key=lambda r: (-r["count"], r["tag"].lower()))

    def is_hidden(self, p):
        if p in self.hidden:
            return True
        if not self.hidden_paths:
            return False
        return p in self.hidden_paths or any(a in self.hidden_paths for a in ancestors(p))

    def effective(self, p):
        """Effective tags of any path (also one not in the index, like a picture)."""
        t = self.tags.get(p)
        if t is not None:
            return t
        m = self._own           # never the store: it hands out a copy of the whole file each time
        out = list(m.get(p, ()))
        for a in reversed(ancestors(p)):
            out = _merge(out, m.get(a, ()))
        return out


def _merge(first, then):
    if not then:
        return list(first)
    if not first:
        return list(then)
    seen = {t.lower() for t in first}
    return list(first) + [t for t in then if t.lower() not in seen]


_ov_lock = threading.Lock()
_ov = [None, None, None]        # snapshot, sig, Overlay


def overlay(snap):
    sig = _sig()
    with _ov_lock:
        if _ov[0] is snap and _ov[1] == sig:
            return _ov[2]
    ov = Overlay(snap.entries)
    with _ov_lock:
        _ov[:] = [snap, sig, ov]
    return ov


# ------------------------------------------------------------------ Changing
def change_tags(body, exists):
    """{"paths": [...], "add": [...], "remove": [...]} -> {"items": [{"path", "own"}]}. exists(path) checks a path.
    "message" says so when a path already had MAX_TAGS and a tag was not added to it."""
    paths = [clean_path(p) for p in _list(body, "paths")]
    add = [t for t in (clean_tag(x) for x in _list(body, "add", MAX_TAGS)) if t]
    remove = {t.lower() for t in (clean_tag(x) for x in _list(body, "remove", MAX_TAGS)) if t}
    if not paths:
        raise ValidationError("Choose something to tag.")
    if not add and not remove:
        raise ValidationError("Type a tag.")
    for p in paths:
        if not exists(p):
            raise ValidationError(f"Not in the library: {p}")

    full = set()

    def fn(d):
        m = d.setdefault("paths", {})
        out = []
        for p in dict.fromkeys(paths):
            cur = [t for t in m.get(p, []) if t.lower() not in remove]
            have = {t.lower() for t in cur}
            for t in add:
                if t.lower() in have:
                    continue
                if len(cur) >= MAX_TAGS:
                    full.add(p)
                    continue
                cur.append(t)
                have.add(t.lower())
            if cur:
                m[p] = cur
            else:
                m.pop(p, None)
            out.append({"path": p, "own": cur})
        return out

    res = {"items": TAG_STORE.mutate(fn)}
    if full:
        who = "This has" if len(paths) == 1 else "One of them has" if len(full) == 1 else f"{len(full)} of them have"
        res["message"] = (f"{who} {MAX_TAGS} tags already, the most there can be, so nothing more was added there. "
                          "Remove a tag to add another.")
    return res


def change_hidden(body, exists, coll_ids):
    """{"paths": [...], "collections": [...], "hide": true|false} -> the hidden list."""
    hide = body.get("hide", True) is not False
    paths = [clean_path(p) for p in _list(body, "paths")]
    colls = [str(c) for c in _list(body, "collections")]
    if not paths and not colls:
        raise ValidationError("Choose something to hide.")
    for c in colls:
        if not _COLL_ID.match(c) or (hide and c not in coll_ids):
            raise ValidationError(f"No collection {c}.")
    if hide:
        for p in paths:
            if not exists(p):
                raise ValidationError(f"Not in the library: {p}")

    def fn(d):
        for key, vals in (("paths", paths), ("collections", colls)):
            cur = d.setdefault(key, [])
            if hide:
                cur.extend(v for v in dict.fromkeys(vals) if v not in cur)
            else:
                d[key] = [v for v in cur if v not in vals]
        if not hide:        # unhiding a path also forgets it in the orphaned list
            d["orphaned"] = [o for o in d.get("orphaned", []) if o.get("path") not in paths]
        return hidden_public(d)

    return HIDDEN_STORE.mutate(fn)


def hidden_public(d=None):
    d = d or HIDDEN_STORE.load()
    return {"paths": sorted(d.get("paths", [])), "collections": d.get("collections", []),
            "orphaned": d.get("orphaned", [])}


def repath(old, new=None):
    """A folder or file moved from old to new: its tags and hidden entries (and those below it) follow."""
    fix = path_fixer(old, new)

    def ft(d):
        m = d.get("paths", {})
        if any(fix(p) != p for p in m):
            d["paths"] = {fix(p): ts for p, ts in m.items()}
            return True
        return False

    def fh(d):
        ps = d.get("paths", [])
        if any(fix(p) != p for p in ps):
            d["paths"] = list(dict.fromkeys(fix(p) for p in ps))
            return True
        return False

    for st, fn in ((TAG_STORE, ft), (HIDDEN_STORE, fh)):
        with st.lock:
            d = st.load()
            if fn(d):
                st.save(d)


def sweep(exists):
    """Index pass: entries whose path is gone move to "orphaned" (kept, not dropped); one that is back returns.

    exists(path) answers for one path. Called only when the library is readable, so an unmounted library does
    not orphan everything (and if it did, its entries come back on the next pass)."""
    now = int(time.time())

    def ft(d):
        m, orph = d.setdefault("paths", {}), d.setdefault("orphaned", [])
        gone = [p for p in m if not exists(p)]
        back = [o for o in orph if exists(o.get("path", ""))]
        if not gone and not back:
            return False
        for o in back:
            orph.remove(o)
            m[o["path"]] = _merge(m.get(o["path"], []), o.get("tags", []))
        for p in gone:
            orph.append({"path": p, "tags": m.pop(p), "since": now})
        return True

    def fh(d):
        ps, orph = d.setdefault("paths", []), d.setdefault("orphaned", [])
        gone = [p for p in ps if not exists(p)]
        back = [o for o in orph if exists(o.get("path", ""))]
        if not gone and not back:
            return False
        for o in back:
            orph.remove(o)
            if o["path"] not in ps:
                ps.append(o["path"])
        for p in gone:
            ps.remove(p)
            orph.append({"path": p, "since": now})
        return True

    for st, fn in ((TAG_STORE, ft), (HIDDEN_STORE, fh)):
        with st.lock:
            d = st.load()
            if fn(d):
                st.save(d)


def orphaned():
    return {"tags": TAG_STORE.load().get("orphaned", []), "hidden": HIDDEN_STORE.load().get("orphaned", [])}


def mark_collections(data, show_hidden=False):
    """GET /api/collections: hidden collections, and the ones inside them, left out or kept with hidden: true."""
    hid = set(HIDDEN_STORE.load().get("collections", []))
    if not hid:
        return data
    cols = data.get("collections", [])
    up = {c.get("id"): c.get("parent") for c in cols}

    def hidden(cid):
        seen = set()
        while cid is not None and cid not in seen:
            if cid in hid:
                return True
            seen.add(cid)
            cid = up.get(cid)
        return False

    keep = []
    for c in cols:
        if hidden(c.get("id")):
            if not show_hidden:
                continue
            c = dict(c, hidden=True)
        keep.append(c)
    return dict(data, collections=keep)
