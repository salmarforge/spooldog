"""Catalogs: the files of one multi-part print (body, base, stand) as one card with a page of its own.

Nothing in the library is moved, renamed or copied: a catalog is only a grouping, kept in the data folder.

Three kinds:
  pack    every pack (zip, 7z, rar, tar) with two or more 3D files is a catalog by itself; its models are the parts.
          Nothing is stored for it unless a person names it, picks a cover, writes notes or corrects a rule tag.
  folder  follows a folder: the 3D files directly in it are the parts, also the ones dropped there later; files a
          person unticked stay out. Pictures, PDFs and videos in the folder are its attachments.
  hand    made by hand from files anywhere in the library; does not follow a folder.

A catalog needs at least two 3D files, and a file belongs to one catalog.

A catalog id is a string that works wherever the site takes a library path (tags, the hidden list, collections,
a queue item's "source"):
  a pack catalog's id is the pack's own path                 "Minis/Knights/Spearmen kit.zip"
  a folder or hand-made catalog's id is "@catalog/<8 hex>"   "@catalog/3fa91c0e"

<data>/catalogs.json
  {"version": 1,
   "catalogs":  [{"id": "3fa91c0e", "kind": "folder" | "hand", "name", "subtitle", "custom": bool, "made",
                  "folder": "<folder>", "exclude": [path, ...],          folder kind
                  "files": [path, ...],                                   hand kind: 3D files and attachments
                  "notes": "", "cover": {"type": "file" | "upload" | "collage", "path", "v"}}],
   "packs":     {"<pack path>": {"name", "notes", "cover"}},              only what a person set on a pack
   "fixes":     {"<catalog id>": {"group", "subgroup", "type"}},          a rule tag corrected by hand (wins)
   "dismissed": {"<folder>": [3D file name, ...]}}                        "Not a catalog", quiet until new files

For other modules (all read from the current index and catalogs.json, none walks the library):
  list_catalogs(packs=True)  every catalog as a small dict (see _summary); with many packs prefer packs=False
  get_catalog(cid)           one catalog: id, kind, name, subtitle, pack (bool), follows (folder or None), parts,
                             attachments, notes, cover, tags; NotFound when there is none
  catalog_of(path)           the id of the catalog a file belongs to (a pack's own path counts), or None
  is_id(s) / exists(cid)     is this a folder/hand catalog id, and is there such a catalog

The catalog rules (catalog.py, <data>/catalog.json) tag catalogs: a pack by its path, a folder catalog by its
folder, a hand-made one by where its first part lies. Tags a person adds are ordinary tags on the catalog id.
"""
import copy
import hashlib
import io
import json
import os
import re
import secrets
import threading
import time

import credits
import settings
import tags
from config import (
    ARCH_EXT, DATA, IMAGE_EXT, MAX_PHOTO_BYTES, MODEL_EXT, ROOT, NotFound, PayloadTooLarge, ValidationError,
    ext_of, filer, is_junk, log, stem_of,
)
from config import catalog as rules
from names import fold, path_fixer
from store import QUEUE_STORE, JsonStore

ID_PREFIX = "@catalog/"
_ID_RE = re.compile(r"^@catalog/([0-9a-f]{8})$")
VIDEO_EXT = frozenset({".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"})
DOC_EXT = frozenset({".pdf"})
ATTACH_EXT = IMAGE_EXT | VIDEO_EXT | DOC_EXT
MIN_PARTS = 2
MAX_FILES = 500
MAX_NAME = 80
MAX_NOTES = 4000
COVER_DIR = os.path.join(DATA, "catalog-covers")

STORE = JsonStore(os.path.join(DATA, "catalogs.json"),
                  lambda: {"version": 1, "catalogs": [], "packs": {}, "fixes": {}, "dismissed": {}})
_SECTIONS = ("packs", "fixes", "dismissed")


def is_id(s):
    return bool(_ID_RE.match(str(s or "")))


def _doc():
    d = STORE.load()
    if not isinstance(d.get("catalogs"), list):
        d["catalogs"] = []
    for k in _SECTIONS:
        if not isinstance(d.get(k), dict):
            d[k] = {}
    return d


def _nat(s):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", s)]


def _base(p):
    return p.rsplit("/", 1)[-1]


def _parent(p):
    return p.rpartition("/")[0]


# ------------------------------------------------------------------ What the index pass leaves behind
class Built:
    """Per index build: packs and their number of 3D files, the 3D files of every folder, the rules' rows."""

    __slots__ = ("packs", "dirs", "rules", "defn", "lib", "rows_json", "built")

    def __init__(self):
        self.packs = {}         # pack path -> number of 3D files in it
        self.dirs = {}          # folder -> names of the 3D files directly in it (files on disk, not in packs)
        self.rules = {}         # path -> the rules' entry (catalog.build), for the library that has rules
        self.defn = None
        self.lib = None         # the library the rules cover ({"path": ...}) or None
        self.rows_json = b"[]"
        self.built = 0


_built = Built()
_fresh = {}                     # folder -> (Built, names): a folder read from disk since the last index pass
_gen = [0]                      # goes up with every such read, so what is worked out from them is redone


def build(raw_items, rule_rows=None, lib=None):
    """Called by the index pass with its (kind, path, version) items: no disk access of its own."""
    global _built
    b = Built()
    cur = None
    for kind, p, _v in raw_items:
        if kind == "archive":
            cur = p
            b.packs[p] = 0
        elif kind == "model":
            if cur is not None and p.startswith(cur + "/"):
                b.packs[cur] += 1
            else:
                d, _, n = p.rpartition("/")
                b.dirs.setdefault(d, []).append(n)
    b.rules = rule_rows or {}
    b.lib = lib
    if rules is not None and lib is not None:
        b.defn = rules.load_definition(DATA)
    generic = b.defn.generic if b.defn is not None else (rules.GENERIC_LABELS if rules is not None else ())
    rows = []
    for p, n in b.packs.items():
        if n < MIN_PARTS:
            continue
        e = b.rules.get(p)
        if e:
            rows.append(_row(p, e, n, "pack"))
        else:
            name, sub = _split(stem_of(p), generic)
            rows.append([p, name, sub, "", "", "", 0, 0, 0, n, "pack"])
    for p, e in b.rules.items():        # what the rules list that is no catalog: single files, one-model packs
        if b.packs.get(p, 0) < MIN_PARTS:
            rows.append(_row(p, e, 1, ""))
    rows.sort(key=lambda r: r[1].lower())
    b.rows_json = json.dumps(rows, ensure_ascii=False).encode()
    b.built = time.time()
    _fresh.clear()
    _built = b
    return b


def _row(p, e, n, kind):
    return [p, e["name"], e["subtitle"], e["group"] or "", e["subgroup"] or "", e["type"] or "",
            1 if e["flag"] else 0, 1 if "group?" in e["guessed"] else 0, e.get("size", 0), n, kind]


def _split(label, generic=()):
    """The automatic name: ('Fire Dragon', 'Ancient Red Wyrm, Designer') from 'Fire Dragon_Ancient+Red+Wyrm [Designer]'."""
    if rules is None:
        return label, ""
    name, sub = rules.split_name(label, generic or rules.GENERIC_LABELS)
    return name or label, sub


def _names(b, folder):
    f = _fresh.get(folder)
    if f is not None and f[0] is b:
        return f[1]
    return b.dirs.get(folder, ())


def read_since_build():
    """True when a folder was read from disk since the last build(): what is known of it must not outlive the pass."""
    return bool(_fresh)


def _scan(folder):
    """The 3D files directly in one folder, read from disk now (for a change that cannot wait for the index)."""
    full = os.path.join(ROOT, folder)
    try:
        names = sorted(e.name for e in os.scandir(full)
                       if not e.name.startswith(".") and ext_of(e.name) in MODEL_EXT and not is_junk(e.name) and e.is_file())
    except OSError:
        names = []
    _fresh[folder] = (_built, tuple(names))
    _gen[0] += 1
    return names


# ------------------------------------------------------------------ Folder and hand-made catalogs, resolved
class _Live:
    __slots__ = ("cats", "member", "by_folder", "doc", "names")


_live_lock = threading.Lock()
_live_cache = [None, None, None, None]      # Built, store signature, fresh-read counter, _Live


def live():
    """The stored catalogs worked out against the current index; cached until the index or catalogs.json changes."""
    b, sig, nf = _built, STORE._stat_sig(), _gen[0]
    with _live_lock:
        if _live_cache[0] is b and _live_cache[1] == sig and _live_cache[2] == nf:
            return _live_cache[3]
    doc = _doc()
    lv = _Live()
    lv.doc, lv.cats, lv.member, lv.by_folder, lv.names = doc, {}, {}, {}, {}
    recs = [r for r in doc["catalogs"] if isinstance(r, dict) and re.match(r"^[0-9a-f]{8}$", str(r.get("id", "")))]
    for rec in recs:
        if rec.get("kind") != "hand":
            continue
        cid = ID_PREFIX + rec["id"]
        files = [p for p in dict.fromkeys(rec.get("files", [])) if p not in lv.member]
        parts = [p for p in files if ext_of(p) in MODEL_EXT and _base(p) in _names(b, _parent(p))]
        att = [p for p in files if ext_of(p) in ATTACH_EXT]
        for p in files:
            lv.member[p] = cid
        lv.cats[cid] = _resolved(b, doc, rec, cid, parts, att)
    for rec in recs:
        if rec.get("kind") != "folder" or not rec.get("folder"):
            continue
        cid = ID_PREFIX + rec["id"]
        folder = rec["folder"]
        if folder in lv.by_folder:
            continue
        ex = set(rec.get("exclude", []))
        parts = [p for p in (f"{folder}/{n}" for n in _names(b, folder)) if p not in ex and p not in lv.member]
        for p in parts:
            lv.member[p] = cid
        lv.by_folder[folder] = cid
        lv.cats[cid] = _resolved(b, doc, rec, cid, parts, [])
    with _live_lock:
        _live_cache[:] = [b, sig, nf, lv]
    return lv


def _label_of(rec):
    """What the automatic name is made from: the folder (the project above a "source" folder), else the first file."""
    if rec.get("kind") == "folder":
        folder = rec.get("folder", "")
        return _base(_parent(folder)) if _base(folder).lower() == "source" and "/" in folder else _base(folder)
    files = rec.get("files") or [""]
    return stem_of(files[0])


def _rule_path(rec, parts):
    if rec.get("kind") == "folder":
        folder = rec.get("folder", "")
        return _parent(folder) if _base(folder).lower() == "source" and "/" in folder else folder
    first = parts[0] if parts else (rec.get("files") or [""])[0]
    return f"{_parent(first)}/{rec.get('name') or 'catalog'}".strip("/")


def _describe(b, path):
    """The rules' tags for a path in the library they cover (the last part is read as a name), or None."""
    if b.defn is None or b.lib is None or rules is None:
        return None
    lib = b.lib["path"]
    if lib and not path.startswith(lib + "/"):
        return None
    rel = path[len(lib) + 1:] if lib else path
    if "/" not in rel or rel.split("/")[0] in b.defn.skip:
        return None
    try:
        return rules.describe(rel + ".catalog", b.defn)
    except Exception:
        return None


def _apply_fix(e, fix):
    """A rule tag corrected by hand wins; a group set by hand no longer needs a look."""
    for role in ("group", "subgroup", "type"):
        if role in (fix or {}):
            e[role] = fix[role] or ""
            if role == "group":
                e["look"] = 0
    return e


def _resolved(b, doc, rec, cid, parts, att):
    parts.sort(key=lambda p: _nat(_base(p)))
    auto_name, auto_sub = _split(_label_of(rec), b.defn.generic if b.defn is not None else ())
    name = str(rec.get("name") or "") or auto_name
    sub = rec.get("subtitle") if rec.get("name") else auto_sub
    e = _describe(b, _rule_path(rec, parts))
    c = {
        "id": cid, "kind": rec["kind"], "name": name, "subtitle": sub or "", "custom": bool(rec.get("custom")),
        "parts": parts, "attach": att, "folder": rec.get("folder") if rec["kind"] == "folder" else None,
        "notes": rec.get("notes", ""), "cover": rec.get("cover") or None, "live": len(parts) >= MIN_PARTS,
        "group": (e or {}).get("group") or "", "subgroup": (e or {}).get("subgroup") or "",
        "type": (e or {}).get("type") or "", "flag": 1 if (e or {}).get("flag") else 0,
        "look": 1 if e and "group?" in e["guessed"] else 0,
    }
    _apply_fix(c, doc["fixes"].get(cid))
    c["text"] = " ".join(x for x in (name, c["subtitle"], c["group"], c["subgroup"], c["type"], c["notes"]) if x)
    c["text"] = fold(c["text"])
    return c


def _summary(c, ov=None):
    """What a card needs for a folder or hand-made catalog."""
    out = {"id": c["id"], "kind": c["kind"], "name": c["name"], "subtitle": c["subtitle"], "parts": len(c["parts"]),
           "thumbs": c["parts"][:4], "members": c["parts"]}
    if c["cover"]:
        out["cover"] = c["cover"]
    if c["folder"]:
        out["folder"] = c["folder"]
    if ov is not None:
        t = ov.effective(c["id"])
        if t:
            out["tagged"] = t
        if ov.is_hidden(c["id"]):
            out["hidden"] = True
    return out


def _pack_summary(b, doc, p, n=None):
    """What a card needs for a pack catalog."""
    o = doc["packs"].get(p) or {}
    e = b.rules.get(p)
    if o.get("name"):
        name, sub = o["name"], (e or {}).get("subtitle", "")
    elif e:
        name, sub = e["name"], e["subtitle"]
    else:
        name, sub = _split(stem_of(p), b.defn.generic if b.defn is not None else ())
    out = {"id": p, "kind": "pack", "name": name, "subtitle": sub or "", "parts": n if n is not None else b.packs.get(p, 0)}
    if o.get("cover"):
        out["cover"] = o["cover"]
        if o["cover"].get("type") == "collage":
            out["thumbs"] = _pack_thumbs(p)
    return out


def _pack_thumbs(p, n=4):
    """The first few 3D files of a pack, for a collage (reads the pack's list, which is kept in memory)."""
    import library
    try:
        tree = library.archive_tree(library.resolve(p)[0])
    except Exception:
        return []
    out = []
    for d in sorted(tree, key=_nat):
        for name, _size, _full in sorted(tree[d]["files"], key=lambda t: _nat(t[0])):
            if ext_of(name) in MODEL_EXT:
                out.append(f"{p}/{d}/{name}".replace("//", "/"))
                if len(out) >= n:
                    return out
    return out


def _pack_of(b, path):
    """The pack catalog a path is in (or is), or None."""
    parts = path.split("/")
    for i, name in enumerate(parts):
        if ext_of(name) in ARCH_EXT:
            p = "/".join(parts[:i + 1])
            if p in b.packs:
                return p if b.packs[p] >= MIN_PARTS else None
    return None


# ------------------------------------------------------------------ The small surface for other modules
def exists(cid):
    """True for a folder or hand-made catalog id that is stored (also one whose files are away right now)."""
    return cid in live().cats


def catalog_of(path):
    """The id of the catalog a library path belongs to, or None. A pack that is a catalog answers with itself."""
    path = str(path or "").strip("/")
    lv = live()
    cid = lv.member.get(path)
    if cid and lv.cats[cid]["live"]:
        return cid
    return _pack_of(_built, path)


def name_of(path):
    """The name of the catalog a library path belongs to ("" for none); a pack that is a catalog answers for itself
    and for the files inside it. Cheap: asked once per row of a file list."""
    lv = live()
    cid = lv.member.get(path)
    if cid:
        c = lv.cats[cid]
        return c["name"] if c["live"] else ""
    if ".zip" not in path and "." not in path.rpartition("/")[0] and ext_of(path) not in ARCH_EXT:
        return ""                                   # no pack anywhere in the path
    pk = _pack_of(_built, path)
    if pk is None:
        return ""
    name = lv.names.get(pk)
    if name is None:
        name = lv.names[pk] = _pack_summary(_built, lv.doc, pk)["name"]
    return name


# Creator and licence (credits.py) keep a value per catalog under the eight characters after "@catalog/". A pack
# has none of its own: a value set on the pack's path already reaches the files inside it.
def credit_id(cid):
    """The key credits.py uses for a folder or hand-made catalog, or None (a pack, or no catalog id)."""
    m = _ID_RE.match(str(cid or ""))
    return m.group(1) if m else None


def credit_catalog_of(path):
    """The lookup credits.py asks: the credit key of the stored catalog a path is a part or attachment of."""
    lv = live()
    cid = lv.member.get(path)
    return cid[len(ID_PREFIX):] if cid and lv.cats[cid]["live"] else None


def credit_exists(key):
    """True when a credit key names a stored catalog (the check POST /api/credits makes)."""
    return exists(ID_PREFIX + str(key or ""))


def link_credits():
    """Tell credits.py which stored catalog a path is in (done once when this module loads)."""
    credits.set_catalog_lookup(credit_catalog_of, lambda: (_built.built, STORE._stat_sig(), _gen[0]))


link_credits()


def list_catalogs(packs=True):
    """Every catalog: {"id", "kind", "name", "subtitle", "parts": n, "pack": bool, "follows": folder or None}."""
    b, lv = _built, live()
    out = [dict(_summary(c), pack=False, follows=c["folder"]) for c in lv.cats.values() if c["live"]]
    if packs:
        out += [dict(_pack_summary(b, lv.doc, p, n), pack=True, follows=None) for p, n in b.packs.items() if n >= MIN_PARTS]
    return out


def count():
    """How many catalogs the library has now."""
    return sum(1 for c in live().cats.values() if c["live"]) + sum(1 for n in _built.packs.values() if n >= MIN_PARTS)


def view_stamp(show_hidden=False):
    """Changes whenever view() would answer differently (for the browser's copy of it)."""
    sig = (_built.built, STORE._stat_sig(), tags._sig(), _gen[0], bool(show_hidden),
           os.path.isfile(settings.catalog_rules_file()))
    return hashlib.sha1(repr(sig).encode()).hexdigest()


def cards(ids=None):
    """Cards for the given catalog ids (None where an id is no catalog); without ids, every folder and hand-made
    catalog, for a list to choose from."""
    import library
    b, lv = _built, live()
    ov = tags.overlay(library.get_index())
    if ids is None:
        return sorted((_summary(c, ov) for c in lv.cats.values() if c["live"]), key=lambda s: s["name"].lower())
    out = []
    for cid in ids[:MAX_FILES]:
        cid = str(cid).strip("/")
        c = lv.cats.get(cid)
        if c is not None and c["live"]:
            out.append(_summary(c, ov))
        elif b.packs.get(cid, 0) >= MIN_PARTS:
            s = _pack_summary(b, lv.doc, cid)
            t = ov.tags.get(cid)
            if t:
                s["tagged"] = t
            out.append(s)
        else:
            out.append(None)
    return out


def _file_item(p, kind):
    full = os.path.join(ROOT, p)
    try:
        st = os.stat(full)
    except OSError:
        return None
    return {"path": p, "name": _base(p), "size": st.st_size, "v": f"{int(st.st_mtime)}-{st.st_size}", "kind": kind}


def _attach_kind(name):
    x = ext_of(name)
    return "picture" if x in IMAGE_EXT else "video" if x in VIDEO_EXT else "pdf"


def _folder_attachments(folder, exclude=()):
    full = os.path.join(ROOT, folder)
    try:
        names = sorted((e.name for e in os.scandir(full)
                        if not e.name.startswith(".") and ext_of(e.name) in ATTACH_EXT and not is_junk(e.name) and e.is_file()), key=_nat)
    except OSError:
        names = []
    return [f"{folder}/{n}" for n in names if f"{folder}/{n}" not in exclude]


def get_catalog(cid, show_hidden=True):
    """One catalog with its parts and attachments (see the module text). Reads one pack's list or stats its files."""
    import library
    cid = str(cid or "").strip("/")
    b, lv = _built, live()
    doc = lv.doc
    ov = tags.overlay(library.get_index())
    if is_id(cid):
        c = lv.cats.get(cid)
        if c is None:
            raise NotFound("That catalog is not here any more.")
        parts = [x for x in (_file_item(p, "part") for p in c["parts"]) if x]
        att_paths = _folder_attachments(c["folder"], set(_rec(doc, cid).get("exclude", []))) if c["folder"] else c["attach"]
        att = [dict(x, kind=_attach_kind(x["name"])) for x in (_file_item(p, "") for p in att_paths) if x]
        out = {"id": cid, "kind": c["kind"], "pack": False, "follows": c["folder"], "name": c["name"],
               "subtitle": c["subtitle"], "custom": c["custom"], "notes": c["notes"], "cover": c["cover"],
               "where": sorted({_parent(p["path"]) for p in parts}),
               "rule": {k: c[k] for k in ("group", "subgroup", "type", "flag", "look")},
               "ruled": _describe(b, _rule_path(_rec(doc, cid), c["parts"])) is not None,
               "credit": {"catalog": credit_id(cid)}}
        if parts:           # what its parts show: their own or the catalog's value, or what the folders above say
            out["badge"] = credits.badge(parts[0]["path"], credit_id(cid))
    else:
        disk, inner = library.resolve(cid)
        if inner != "":
            raise NotFound("That is not a catalog.")
        tree = library.archive_tree(disk)
        v = library.version_of(cid)
        parts, att = [], []
        for d, node in tree.items():
            for name, size, _full in node["files"]:
                x = ext_of(name)
                p = f"{cid}/{d}/{name}".replace("//", "/")
                if x in MODEL_EXT:
                    parts.append({"path": p, "name": name, "size": size, "v": v, "kind": "part", "dir": d})
                elif x in ATTACH_EXT:
                    att.append({"path": p, "name": name, "size": size, "v": v, "kind": _attach_kind(name), "dir": d})
        if len(parts) < MIN_PARTS:
            raise NotFound("That pack has fewer than two 3D files, so it is not a catalog.")
        parts.sort(key=lambda x: (_nat(x["dir"]), _nat(x["name"])))
        att.sort(key=lambda x: (_nat(x["dir"]), _nat(x["name"])))
        s = _pack_summary(b, doc, cid, len(parts))
        o = doc["packs"].get(cid) or {}
        e = dict(b.rules.get(cid) or {})
        rule = {"group": e.get("group") or "", "subgroup": e.get("subgroup") or "", "type": e.get("type") or "",
                "flag": 1 if e.get("flag") else 0, "look": 1 if "group?" in e.get("guessed", ()) else 0}
        _apply_fix(rule, doc["fixes"].get(cid))
        out = {"id": cid, "kind": "pack", "pack": True, "follows": None, "name": s["name"], "subtitle": s["subtitle"],
               "custom": bool(o.get("name")), "notes": o.get("notes", ""), "cover": o.get("cover") or None,
               "where": [_parent(cid)], "v": v, "rule": rule, "ruled": cid in b.rules,
               "credit": {"path": cid}, "badge": credits.badge(cid)}
    hidden = {p for p in (x["path"] for x in parts) if ov.is_hidden(p)}
    if hidden and not show_hidden:
        parts = [x for x in parts if x["path"] not in hidden]
    for x in parts:
        if x["path"] in hidden:
            x["hidden"] = True
    out["parts"], out["attachments"] = parts, att
    out["tags"] = {"own": ov.effective(cid), "rule": [x for x in (out["rule"]["group"], out["rule"]["subgroup"], out["rule"]["type"]) if x]}
    out["hidden"] = ov.is_hidden(cid)
    out["history"] = history(cid, [x["path"] for x in parts])
    return out


def history(cid, parts=None):
    """Queue items made from this catalog: its parts, or anything whose "source" is the catalog."""
    if parts is None:
        c = live().cats.get(cid)
        parts = c["parts"] if c else []
    own = set(parts)
    pre = cid + "/"
    pack = not is_id(cid)
    out = []
    for it in QUEUE_STORE.load()["items"]:
        p, s = it.get("path", ""), it.get("source", "")
        if s == cid or p in own or (pack and (p == cid or p.startswith(pre) or s.startswith(pre))):
            out.append(it)
    return out


# ------------------------------------------------------------------ The library's listings and search
def mark_listing(out, show_hidden=False):
    """Give a folder listing its catalogs: packs and folders that are catalogs carry "catalog" (their card), models
    in a catalog carry its id, "catalogs" are the hand-made ones with files here, "catalog" is the one this folder
    (or pack) is, and "suggest" counts the 3D files here that are in no catalog yet (two or more: offer one)."""
    import library
    b, lv = _built, live()
    doc = lv.doc
    path = out.get("path") or ""
    if out.get("in_zip"):
        pk = _pack_of(b, path)
        if pk:
            out["catalog"] = _pack_summary(b, doc, pk)
        return out
    ov = tags.overlay(library.get_index())
    for z in out.get("archives", ()):
        if b.packs.get(z["path"], 0) >= MIN_PARTS:
            z["catalog"] = _pack_summary(b, doc, z["path"])
    for f in out.get("folders", ()):
        cid = lv.by_folder.get(f["path"])
        if cid is None and f["path"] + "/source" in lv.by_folder and _only_source(f["path"]):
            cid = lv.by_folder[f["path"] + "/source"]      # such a project opens straight to its files: one card
        if cid and lv.cats[cid]["live"]:
            f["catalog"] = _summary(lv.cats[cid], ov)
    here, free = {}, []
    own = lv.by_folder.get(path)
    for m in out.get("models", ()):
        cid = lv.member.get(m["path"])
        if cid and lv.cats[cid]["live"]:
            m["catalog"] = cid
            if cid != own:
                here.setdefault(cid, lv.cats[cid])
        elif not m.get("hidden") and ext_of(m["name"]) in MODEL_EXT:
            free.append(m["name"])
    cards = []
    for c in here.values():
        s = _summary(c, ov)
        if s.get("hidden") and not show_hidden:
            continue
        cards.append(s)
    if cards:
        out["catalogs"] = cards
    if own and lv.cats[own]["live"]:
        out["catalog"] = _summary(lv.cats[own], ov)
    elif path and not own and len(free) >= MIN_PARTS and set(free) - set(doc["dismissed"].get(path, ())):
        out["suggest"] = len(free)
    return out


def _only_source(folder):
    """True for a project folder that holds nothing but a "source" folder (the listing opens that one directly)."""
    try:
        names = [e.name for e in os.scandir(os.path.join(ROOT, folder)) if not e.name.startswith(".") and not is_junk(e.name)]
    except OSError:
        return False
    return names == ["source"]


def view(show_hidden=False):
    """GET /api/catalogs: the catalog view's rows as JSON bytes. "rows" come from the index pass (packs, and the
    single files the rules list): [id, name, subtitle, group, subgroup, type, flag, needs a look, size, parts,
    "pack" or ""]. "live" is what changes between passes: the folder and hand-made catalogs, what a person set on
    packs, tags and hidden ids."""
    import library
    b, lv = _built, live()
    doc = lv.doc
    ov = tags.overlay(library.get_index())
    stored = []
    for c in lv.cats.values():
        if not c["live"]:
            continue
        s = _summary(c, ov)
        if s.get("hidden") and not show_hidden:
            continue
        s["row"] = [c["id"], c["name"], c["subtitle"], c["group"], c["subgroup"], c["type"], c["flag"], c["look"], 0,
                    len(c["parts"]), c["kind"]]
        s["text"] = " ".join([c["notes"]] + [_base(p) for p in c["parts"]]).lower()
        stored.append(s)
    known = lambda p: p in b.packs or p in b.rules      # noqa: E731
    extra = {
        "stored": stored,
        "members": {p: cid for p, cid in lv.member.items() if lv.cats[cid]["live"]},
        "packs": doc["packs"],
        "fixes": {k: v for k, v in doc["fixes"].items() if not is_id(k)},
        "tagged": {p: t for p, t in ov.tags.items() if known(p)},
        "hidden": sorted(p for p in ov.hidden if known(p)),
    }
    head = {"built": int(b.built), "rules": b.defn is not None and os.path.isfile(settings.catalog_rules_file())}
    return (json.dumps(head, ensure_ascii=False)[:-1].encode() + b', "rows": ' + b.rows_json
            + b', "live": ' + json.dumps(extra, ensure_ascii=False).encode() + b"}")


def search(q, show_hidden=False, scope=""):
    """The library's search with catalogs in it: folder and hand-made catalogs match on their name, tags, notes
    and part names ("part" says which part matched); packs that are catalogs carry "catalog". With
    scope="catalogs" only catalogs are returned, and a part found inside one becomes its catalog's row."""
    import library
    only = scope == "catalogs"
    rows = library.search(q, limit=2000 if only else 200, show_hidden=show_hidden)
    words, tag_words = [], []
    for w in fold(q or "").split():
        if w.startswith("tag:"):
            if w[4:]:
                tag_words.append(w[4:])
        elif w:
            words.append(w)
    if not words and not tag_words:
        return rows
    b, lv = _built, live()
    doc = lv.doc
    ov = tags.overlay(library.get_index())
    cats = []
    for c in lv.cats.values():
        if not c["live"]:
            continue
        s = _summary(c, ov)
        if s.get("hidden") and not show_hidden:
            continue
        tl = [t.lower() for t in s.get("tagged", ())]
        if tag_words and not all(any(w in t for t in tl) for w in tag_words):
            continue
        own = c["text"] + " " + " ".join(tl)
        part, ok = None, True
        for w in words:
            if w in own:
                continue
            hit = next((p for p in c["parts"] if w in fold(_base(p))), None)
            if hit is None:
                ok = False
                break
            part = part or hit
        if not ok:
            continue
        row = {"kind": "catalog", "path": c["id"], "name": c["name"], "v": "", "catalog": s}
        if "tagged" in s:
            row["tagged"] = s["tagged"]
        if s.get("hidden"):
            row["hidden"] = True
        if part:
            row["part"] = _base(part)
        cats.append(row)
    seen = set()
    for r in rows:
        if r["kind"] == "archive" and b.packs.get(r["path"], 0) >= MIN_PARTS:
            r["catalog"] = _pack_summary(b, doc, r["path"])
            seen.add(r["path"])
    if words and not tag_words:         # a name or notes a person gave a pack are not in the index
        for p, o in doc["packs"].items():
            if p in seen or b.packs.get(p, 0) < MIN_PARTS or (ov.is_hidden(p) and not show_hidden):
                continue
            text = fold(f"{o.get('name', '')} {o.get('notes', '')}")
            if any(w in text for w in words) and all(w in text or w in fold(p) for w in words):
                r = {"kind": "archive", "path": p, "name": _base(p), "v": "", "catalog": _pack_summary(b, doc, p)}
                t = ov.tags.get(p)
                if t:
                    r["tagged"] = t
                rows.insert(0, r)
                seen.add(p)
    if only:
        keep, got = [], {}
        for r in rows:
            if r["kind"] == "archive" and r.get("catalog"):
                got[r["path"]] = r
        for r in rows:
            if r["kind"] == "archive" and r.get("catalog"):
                keep.append(r)
            elif r["kind"] == "model" and r["path"] not in lv.member:
                pk = _pack_of(b, r["path"])
                if pk is None:
                    continue
                o = got.get(pk)
                if o is None:
                    o = {"kind": "archive", "path": pk, "name": _base(pk), "v": r.get("v", ""),
                         "catalog": _pack_summary(b, doc, pk), "part": r["name"]}
                    t = ov.tags.get(pk)
                    if t:
                        o["tagged"] = t
                    if r.get("hidden"):
                        o["hidden"] = True
                    got[pk] = o
                    keep.append(o)
                elif "part" not in o and not all(w in o["path"].lower() for w in words):
                    o["part"] = r["name"]
        rows = keep
    return (cats + rows)[:200]


# ------------------------------------------------------------------ Changing (each change can be undone)
_undo = {}          # token -> the document before the change
_undo_credit = {}   # token -> (credit key, value): the creator and licence a dissolved catalog had
_undo_lock = threading.Lock()


def _rec(doc, cid):
    m = _ID_RE.match(cid)
    return next((r for r in doc["catalogs"] if m and r.get("id") == m.group(1)), None) or {}


def _need(doc, cid):
    rec = _rec(doc, cid)
    if not rec:
        raise NotFound("That catalog is not here any more.")
    return rec


def _clean_name(s):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]", "", str(s or ""))).strip()[:MAX_NAME]


def _paths(body, key="files"):
    v = body.get(key) or []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        raise ValidationError(f"{key} must be a list.")
    if len(v) > MAX_FILES:
        raise ValidationError(f"At most {MAX_FILES} files at once.")
    return list(dict.fromkeys(tags.clean_path(p) for p in v))


def _check_files(paths):
    """Each path must be a 3D file, picture, PDF or video of its own in the library (not inside a pack)."""
    import library
    for p in paths:
        try:
            disk, inner = library.resolve(p)
        except NotFound:
            raise ValidationError(f"Not in the library: {p}")
        if inner is not None:
            raise ValidationError("Files inside a pack stay with their pack: the pack is their catalog.")
        if not os.path.isfile(disk) or ext_of(p) not in MODEL_EXT | ATTACH_EXT:
            raise ValidationError(f"Only 3D files, pictures, PDFs and videos can go in a catalog: {_base(p)}")
    for d in {_parent(p) for p in paths}:
        _scan(d)


def _taken(lv, paths, but=None):
    for p in paths:
        cid = lv.member.get(p)
        if cid and cid != but:
            raise ValidationError(f"{_base(p)} is already in the catalog “{lv.cats[cid]['name']}”. Take it out there first.",
                                  code="in_catalog")


def _change(fn):
    """Run fn(doc) under the store's lock and keep the document as it was for Undo. -> (fn's result, undo token)."""
    with STORE.lock:
        doc = _doc()
        before = copy.deepcopy(doc)
        out = fn(doc)
        STORE.save(doc)
    token = secrets.token_hex(6)
    with _undo_lock:
        _undo[token] = (before, copy.deepcopy(doc))
        while len(_undo) > 30:
            _undo.pop(next(iter(_undo)))
    return out, token


def undo(token):
    """Put back what one change replaced: only the entries that change touched, so later changes elsewhere stay."""
    with _undo_lock:
        pair = _undo.pop(str(token or ""), None)
    if pair is None:
        raise ValidationError("That can no longer be undone.")
    before, after = pair
    with _undo_lock:
        cred = _undo_credit.pop(str(token), None)

    def revert(cur, was, now):
        """One entry: gone again if the change made it, back if the change removed it, else only the fields it set."""
        if not isinstance(cur, dict) or not isinstance(now, dict) or not isinstance(was or {}, dict):
            return was
        w = was or {}
        for k in set(w) | set(now):
            if w.get(k) != now.get(k):
                if k in w:
                    cur[k] = w[k]
                else:
                    cur.pop(k, None)
        return cur if cur or was is not None else None

    def fn(doc):
        b_recs = {r.get("id"): r for r in before["catalogs"]}
        a_recs = {r.get("id"): r for r in after["catalogs"]}
        for rid in set(b_recs) | set(a_recs):
            if b_recs.get(rid) == a_recs.get(rid):
                continue
            cur = next((r for r in doc["catalogs"] if r.get("id") == rid), None)
            doc["catalogs"] = [r for r in doc["catalogs"] if r.get("id") != rid]
            r = revert(cur, b_recs.get(rid), a_recs.get(rid))
            if r is not None:
                doc["catalogs"].append(r)
        for sec in _SECTIONS:
            for k in set(before[sec]) | set(after[sec]):
                if before[sec].get(k) == after[sec].get(k):
                    continue
                r = revert(doc[sec].get(k), before[sec].get(k), after[sec].get(k))
                if r is None:
                    doc[sec].pop(k, None)
                else:
                    doc[sec][k] = r

    with STORE.lock:
        doc = _doc()
        fn(doc)
        STORE.save(doc)
    if cred:
        try:
            credits.change({"restore": [{"catalog": cred[0], "own": cred[1]}]}, lambda _p: True, credit_exists)
        except Exception as e:      # the grouping is back either way
            log(f"catalog undo: creator and licence not put back: {e}")
    return {"ok": True}


def _dissolved(cid, token):
    """A catalog is gone: its creator and licence go with it, kept for the Undo of this change."""
    key = credit_id(cid)
    val = credits.catalog_value(key) if key else None
    if val:
        with _undo_lock:
            _undo_credit[token] = (key, val)
            while len(_undo_credit) > 30:
                _undo_credit.pop(next(iter(_undo_credit)))
        credits.forget_catalog(key)


def suggest(folder):
    """What "Review files" shows for a folder: a name after the folder and its 3D files, pictures, PDFs and videos."""
    import library
    folder = tags.clean_path(folder)
    disk, inner = library.resolve(folder)
    if inner is not None or not os.path.isdir(disk):
        raise ValidationError("A catalog can only follow a folder in the library.")
    lv = live()
    names = _scan(folder)
    files = []
    for n in sorted(names, key=_nat):
        it = _file_item(f"{folder}/{n}", "part")
        if it:
            cid = lv.member.get(it["path"])
            if cid and lv.cats[cid]["live"]:
                it["taken"] = lv.cats[cid]["name"]
            files.append(it)
    for p in _folder_attachments(folder):
        it = _file_item(p, _attach_kind(p))
        if it:
            files.append(it)
    name, sub = _auto_name({"kind": "folder", "folder": folder}, [f["path"] for f in files if f["kind"] == "part"])
    return {"folder": folder, "name": name, "subtitle": sub, "files": files, "follows": lv.by_folder.get(folder)}


def _auto_name(rec, parts):
    """The automatic name (the filer's rule): a 3MF's own title when it has a readable one, else the cleaned label
    from the folder or file name, with the rest and the [designer] as the subtitle."""
    if filer is not None:
        threemf = [p for p in parts if ext_of(p) == ".3mf"]
        if len(threemf) == 1 or (threemf and rec.get("kind") == "hand" and parts[0] == threemf[0]):
            title, designer = filer.title_3mf(os.path.join(ROOT, threemf[0]))
            if filer.latinish(title) and filer.clean_name(title):
                return filer.clean_name(title), designer
    d = _built.defn
    return _split(_label_of(rec), d.generic if d is not None else ())


def suggest_name(files):
    """The name offered for a hand-made catalog of these files."""
    parts = [p for p in _paths({"files": files}) if ext_of(p) in MODEL_EXT]
    name, sub = _auto_name({"kind": "hand", "files": parts}, parts) if parts else ("", "")
    return {"name": name, "subtitle": sub}


def change(body):
    """POST /api/catalogs: {"op": "create" | "add" | "remove" | "rename" | "notes" | "cover" | "fix" | "dissolve" |
    "dismiss" | "undo", ...}. -> {"ok", "id", "undo": token, "dissolved"?}; the page reads the catalog again."""
    import library
    op = str(body.get("op", ""))
    if op == "undo":
        out = undo(body.get("undo"))
        library.INDEX_WAKE.set()
        return out
    if op == "dismiss":
        folder = tags.clean_path(body.get("folder"))
        names = _scan(folder)
        _, token = _change(lambda doc: doc["dismissed"].__setitem__(folder, names))
        return {"ok": True, "undo": token}
    if op == "create":
        return _create(body)
    cid = str(body.get("id", "")).strip("/")
    if op in ("rename", "notes", "cover", "fix"):
        return _set_field(cid, op, body)
    if not is_id(cid):
        raise ValidationError("A pack's parts are the files inside it. Only a catalog made from a folder or by hand can be changed.")
    if op == "add":
        return _add(cid, body)
    if op == "remove":
        return _remove(cid, body)
    if op == "dissolve":
        def fn(doc):
            rec = _need(doc, cid)
            doc["catalogs"].remove(rec)
            if rec.get("kind") == "folder":        # or the folder would offer the same catalog again at once
                doc["dismissed"][rec["folder"]] = _scan(rec["folder"])
            return rec.get("name", "")
        name, token = _change(fn)
        _dissolved(cid, token)
        log(f"catalog dissolved: {name}")
        return {"ok": True, "id": cid, "dissolved": True, "undo": token}
    raise ValidationError("Unknown catalog change.")


def _create(body):
    kind = str(body.get("kind", "hand"))
    lv = live()
    if kind == "folder":
        import library
        folder = tags.clean_path(body.get("folder"))
        disk, inner = library.resolve(folder)
        if inner is not None or not os.path.isdir(disk):
            raise ValidationError("A catalog can only follow a folder in the library.")
        if folder in lv.by_folder:
            raise ValidationError("This folder is a catalog already.")
        exclude = [p for p in _paths(body, "exclude") if _parent(p) == folder]
        names = _scan(folder)
        ex = set(exclude)
        parts = [p for p in (f"{folder}/{n}" for n in names) if p not in ex and p not in live().member]
        if len(parts) < MIN_PARTS:
            raise ValidationError("A catalog needs at least two 3D files.")
        rec = {"kind": "folder", "folder": folder, "exclude": exclude}
    elif kind == "hand":
        files = _paths(body)
        _check_files(files)
        _taken(live(), files)
        parts = [p for p in files if ext_of(p) in MODEL_EXT]
        if len(parts) < MIN_PARTS:
            raise ValidationError("A catalog needs at least two 3D files.")
        rec = {"kind": "hand", "files": files}
    else:
        raise ValidationError("Unknown kind of catalog.")
    auto_name, auto_sub = _auto_name(rec, parts)
    name = _clean_name(body.get("name"))
    if name and name != auto_name:
        rec.update(name=name, subtitle="", custom=True)
    elif kind == "hand" or auto_name != _split(_label_of(rec))[0]:
        rec.update(name=auto_name, subtitle=auto_sub, custom=False)      # a 3MF's title is read once, here
    if not rec.get("name") and kind == "hand":
        raise ValidationError("Type a name for the catalog.")
    rec.update(id=secrets.token_hex(4), made=time.strftime("%Y-%m-%d %H:%M"), notes="")

    def fn(doc):
        doc["catalogs"].append(rec)
        if kind == "folder":
            doc["dismissed"].pop(rec["folder"], None)

    _, token = _change(fn)
    log(f"catalog made ({kind}): {rec.get('name') or _label_of(rec)}")
    return {"ok": True, "id": ID_PREFIX + rec["id"], "undo": token}


def _add(cid, body):
    files = _paths(body)
    if not files:
        raise ValidationError("Choose the files to add.")
    _check_files(files)
    lv = live()
    _taken(lv, files, cid)
    rec0 = _need(lv.doc, cid)
    converted = False
    if rec0.get("kind") == "folder":
        outside = [p for p in files if _parent(p) != rec0["folder"]]
        if outside and body.get("convert") is not True:
            raise ValidationError(
                "This catalog follows its folder. Adding files from somewhere else turns it into a catalog made by "
                "hand: it keeps its files but no longer picks up new ones from the folder.", code="needs_convert")
        converted = bool(outside)
    c = lv.cats.get(cid) or {"parts": []}
    keep_att = _folder_attachments(rec0["folder"], set(rec0.get("exclude", []))) if converted else []

    def fn(doc):
        rec = _need(doc, cid)
        if rec.get("kind") == "folder" and converted:
            rec.update(kind="hand", files=list(dict.fromkeys(c["parts"] + keep_att + files)), was_folder=rec.pop("folder"))
            rec.pop("exclude", None)
            if not rec.get("name"):
                rec.update(name=c.get("name", ""), subtitle=c.get("subtitle", ""))
        elif rec.get("kind") == "folder":
            rec["exclude"] = [p for p in rec.get("exclude", []) if p not in files]
        else:
            rec["files"] = list(dict.fromkeys(rec.get("files", []) + files))

    _, token = _change(fn)
    return {"ok": True, "id": cid, "undo": token, "converted": converted, "added": len(files)}


def _remove(cid, body):
    files = set(_paths(body))
    if not files:
        raise ValidationError("Choose the files to take out.")
    c = live().cats.get(cid)
    left = [p for p in (c["parts"] if c else []) if p not in files]

    def fn(doc):
        rec = _need(doc, cid)
        if len(left) < MIN_PARTS:       # fewer than two 3D files left: only the grouping goes
            doc["catalogs"].remove(rec)
            if rec.get("kind") == "folder":
                doc["dismissed"][rec["folder"]] = _scan(rec["folder"])
            return True
        if rec.get("kind") == "folder":
            rec["exclude"] = list(dict.fromkeys(rec.get("exclude", []) + [p for p in files if _parent(p) == rec["folder"]]))
        else:
            rec["files"] = [p for p in rec.get("files", []) if p not in files]
        return False

    dissolved, token = _change(fn)
    if dissolved:
        _dissolved(cid, token)
    return {"ok": True, "id": cid, "undo": token, "dissolved": dissolved}


def _set_field(cid, op, body):
    """Name, notes, cover and a corrected rule tag: the same for every kind (a pack keeps them under its path)."""
    b = _built
    if not is_id(cid):
        cid = tags.clean_path(cid)
        if b.packs.get(cid, 0) < MIN_PARTS and not (b.built == 0 and ext_of(cid) in ARCH_EXT):
            raise NotFound("That catalog is not here any more.")

    def target(doc):
        if is_id(cid):
            return _need(doc, cid)
        return doc["packs"].setdefault(cid, {})

    def fn(doc):
        t = target(doc)
        if op == "rename":
            name = _clean_name(body.get("name"))
            if name:
                t.update(name=name, custom=True)
                if is_id(cid):
                    t["subtitle"] = ""
            elif is_id(cid) and t.get("kind") == "hand":
                raise ValidationError("Type a name for the catalog.")
            else:                       # back to the automatic name
                for k in ("name", "subtitle", "custom"):
                    t.pop(k, None)
        elif op == "notes":
            t["notes"] = re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(body.get("notes") or ""))[:MAX_NOTES].strip()
        elif op == "cover":
            cv = body.get("cover") if isinstance(body.get("cover"), dict) else {}
            kind = str(cv.get("type", ""))
            if kind == "file":
                p = tags.clean_path(cv.get("path"))
                if catalog_of(p) != cid and live().member.get(p) != cid and not (is_id(cid) and _parent(p) == t.get("folder")):
                    raise ValidationError("The cover has to be one of this catalog's own files.")
                t["cover"] = {"type": "file", "path": p}
            elif kind == "collage":
                t["cover"] = {"type": "collage"}
            elif kind == "upload" and os.path.isfile(_cover_file(cid)):
                t["cover"] = {"type": "upload", "v": int(time.time())}
            else:                       # the automatic cover
                t.pop("cover", None)
        elif op == "fix":
            fx = dict(doc["fixes"].get(cid) or {})
            for role in ("group", "subgroup", "type"):
                if role in body:
                    v = tags.clean_tag(body[role])
                    if body[role] is None:
                        fx.pop(role, None)      # back to what the rules say
                    else:
                        fx[role] = v
            if fx:
                doc["fixes"][cid] = fx
            else:
                doc["fixes"].pop(cid, None)
        if not is_id(cid) and not {k: v for k, v in doc["packs"].get(cid, {}).items() if v}:
            doc["packs"].pop(cid, None)

    _, token = _change(fn)
    return {"ok": True, "id": cid, "undo": token}


# ------------------------------------------------------------------ An uploaded cover picture
def _cover_file(cid):
    return os.path.join(COVER_DIR, hashlib.sha1(cid.encode()).hexdigest()[:20] + ".jpg")


def cover_path(cid):
    p = _cover_file(str(cid or "").strip("/"))
    if not os.path.isfile(p):
        raise NotFound("No cover picture.")
    return p


def cover_upload(cid, raw):
    """Keep an uploaded picture as the catalog's cover (in the data folder, never next to the files)."""
    from PIL import Image, ImageOps
    cid = str(cid or "").strip("/")
    if is_id(cid):
        if not exists(cid):
            raise NotFound("That catalog is not here any more.")
    elif _built.packs.get(cid, 0) < MIN_PARTS:
        raise NotFound("That catalog is not here any more.")
    if not raw:
        raise ValidationError("That picture file is empty.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise PayloadTooLarge("That picture is too big (over 25 MB).")
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:
        raise ValidationError("That file is not a picture the site can read (use JPG, PNG or WebP).")
    im.thumbnail((1200, 1200))
    os.makedirs(COVER_DIR, exist_ok=True)
    dst = _cover_file(cid)
    tmp = f"{dst}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        im.save(tmp, "JPEG", quality=86)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return _set_field(cid, "cover", {"cover": {"type": "upload"}})


# ------------------------------------------------------------------ A folder or file that moved
def repath(old, new=None):
    """A folder or file moved from old to new: catalogs, and what was set on packs, follow."""
    fix = path_fixer(old, new)

    with STORE.lock:
        doc = _doc()
        before = json.dumps(doc, sort_keys=True)
        for rec in doc["catalogs"]:
            if rec.get("folder"):
                rec["folder"] = fix(rec["folder"])
            for k in ("exclude", "files"):
                if k in rec:
                    rec[k] = [fix(p) for p in rec[k]]
            if (rec.get("cover") or {}).get("path"):
                rec["cover"]["path"] = fix(rec["cover"]["path"])
        for sec in _SECTIONS:
            doc[sec] = {fix(k): v for k, v in doc[sec].items()}
        for o in doc["packs"].values():
            if (o.get("cover") or {}).get("path"):
                o["cover"]["path"] = fix(o["cover"]["path"])
        if json.dumps(doc, sort_keys=True) != before:
            STORE.save(doc)
