"""Creator and licence: who made a model and what its licence allows, kept in the data folder like tags.

credits.json {"version": 1, "paths": {path: value}, "catalogs": {id: value}, "orphaned": [{"path", "value", "since"}]}
value        {"creator": text, "licence": id, "licenceText": text (with "other"), "source": http(s) link,
              "sell": "yes" | "no" (a person's answer to "may prints be sold"; left out: follow the licence)}

A value belongs to a subject: a library path (a file, a folder, a pack, a file inside a pack) or a catalog id.
What a file shows is worked out per field when read, nearest first: the file's own value, its catalog's, then its
folders' (a pack counts as a folder for the files in it). So a folder's creator reaches everything below it without
a write, and a file's own value wins.

Where nobody set a field the site looks at what the file itself says and offers that as a suggestion (marked
"auto", never written over a person's value, never fetched from anywhere): a 3MF's metadata, a "[designer]" in a
file or folder name, a readme or licence file in a pack or folder. What was read is cached per file version in
<cache>/credits-found.json; throwing that file away only costs a re-read on the next index pass.

"Prints may be sold" follows the licence unless a person said otherwise on the same subject or a nearer one.
"""
import html
import io
import os
import re
import threading
import time
import urllib.parse
import zipfile

import tags
from config import CACHE, DATA, ROOT, ValidationError, ext_of, log
from names import path_fixer
from store import JsonStore

CREDITS_FILE = os.path.join(DATA, "credits.json")
FOUND_FILE = os.path.join(CACHE, "credits-found.json")
STORE = JsonStore(CREDITS_FILE, lambda: {"version": 1, "paths": {}, "catalogs": {}, "orphaned": []})
FOUND = JsonStore(FOUND_FILE, lambda: {"version": 1, "items": {}})

# id, name in the pick list, short name on the badge, may prints be sold, what to keep in mind
LICENCES = (
    ("cc-by", "CC BY", "CC BY", "yes", "Name the creator."),
    ("cc-by-sa", "CC BY-SA", "CC BY-SA", "yes", "Name the creator; changed versions keep this licence."),
    ("cc-by-nc", "CC BY-NC", "CC BY-NC", "no", "Not for selling. Name the creator."),
    ("cc-by-nc-sa", "CC BY-NC-SA", "CC BY-NC-SA", "no", "Not for selling. Name the creator; changed versions keep this licence."),
    ("cc-by-nd", "CC BY-ND", "CC BY-ND", "yes", "Name the creator; do not share changed versions."),
    ("cc-by-nc-nd", "CC BY-NC-ND", "CC BY-NC-ND", "no", "Not for selling. Name the creator; do not share changed versions."),
    ("cc0", "CC0 (public domain)", "CC0", "yes", "Free to use for anything."),
    ("gpl", "GPL", "GPL", "yes", "Changed versions keep this licence."),
    ("sdfl", "Standard Digital File Licence", "Standard", "no", "For your own use; not for selling."),
    ("personal", "Personal use only", "Personal use", "no", "For your own use; not for selling."),
    ("commercial", "Commercial licence bought", "Commercial", "yes", "You bought the right to sell prints."),
    ("unknown", "Unknown", "Unknown", "unknown", ""),
    ("other", "Other", "Other", "unknown", ""),
)
_LIC = {x[0]: {"id": x[0], "label": x[1], "short": x[2], "sell": x[3], "note": x[4]} for x in LICENCES}
FIELDS = ("creator", "licence", "licenceText", "source", "sell")
MAX_CREATOR = 80
MAX_TEXT = 120
MAX_LINK = 500
MAX_SUBJECTS = 500
HEAD_BYTES = 128 * 1024          # of a 3MF's model file: its metadata comes before the mesh
NOTE_BYTES = 64 * 1024           # of a readme or licence file
PACKED_3MF_BYTES = 32 << 20      # a 3MF inside a zip is unpacked in memory to read it: only up to this size
_CAT_ID = re.compile(r"^[0-9A-Za-z_-]{1,40}$")
_NOTE_NAME = re.compile(r"^(read[ _-]?me|licen[cs]e|copying|copyright|credits|attribution)([ ._-][^/]*)?$", re.I)
_NOTE_EXT = ("", ".txt", ".md", ".html", ".htm")


def licences_public():
    return [dict(v) for v in _LIC.values()]


# ------------------------------------------------------------------ Cleaning what comes in
def _text(v, limit):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(v or ""))).strip()[:limit].strip()


def clean_link(v):
    """An http(s) link, or "" for none. Only ever stored and shown: the site never opens it itself."""
    v = str(v or "").strip()
    if not v:
        return ""
    if len(v) > MAX_LINK or re.search(r"[\s\x00-\x1f\x7f<>\"'`\\]", v):
        raise ValidationError("That does not look like a link. It must start with http:// or https://.")
    try:
        u = urllib.parse.urlsplit(v)
    except ValueError:
        u = None
    if u is None or u.scheme.lower() not in ("http", "https") or not u.hostname or u.username or u.password:
        raise ValidationError("That does not look like a link. It must start with http:// or https://.")
    return v


def clean_value(v):
    """A stored value from anything a client sends: known fields only, empty ones left out."""
    if not isinstance(v, dict):
        raise ValidationError("Expected creator and licence fields.")
    out = {}
    c = _text(v.get("creator"), MAX_CREATOR)
    if c:
        out["creator"] = c
    lic = str(v.get("licence") or "").strip().lower()
    if lic:
        if lic not in _LIC:
            raise ValidationError("Pick a licence from the list.")
        out["licence"] = lic
        t = _text(v.get("licenceText"), MAX_TEXT)
        if lic == "other" and t:
            out["licenceText"] = t
    s = clean_link(v.get("source"))
    if s:
        out["source"] = s
    sell = v.get("sell")
    sell = {True: "yes", False: "no", None: ""}.get(sell, sell) if isinstance(sell, (bool, type(None))) else str(sell).strip().lower()
    if sell in ("yes", "no"):
        out["sell"] = sell
    elif sell not in ("", "auto", "unknown"):
        raise ValidationError("Prints may be sold: yes, no, or follow the licence.")
    return out


def clean_catalog(c):
    c = str(c or "").strip()
    if not _CAT_ID.match(c):
        raise ValidationError(f"No catalog {c or '(empty)'}.")
    return c


# ------------------------------------------------------------------ Reading licences out of text
def licence_from_text(s):
    """A licence as a file or a person wrote it -> (id, text). ("other", the text) when it is not on the list,
    ("", "") for nothing."""
    raw = _text(s, MAX_TEXT)
    if not raw:
        return "", ""
    t = raw.lower()
    m = re.search(r"creativecommons\.org/(licenses|publicdomain)/([a-z-]+)", t)
    if m:
        t = "cc0" if m.group(1) == "publicdomain" else "cc " + m.group(2)
    t = (t.replace("non-commercial", "nc").replace("noncommercial", "nc").replace("non commercial", "nc")
         .replace("share-alike", "sa").replace("sharealike", "sa").replace("share alike", "sa")
         .replace("no-derivatives", "nd").replace("noderivatives", "nd").replace("no derivatives", "nd")
         .replace("noderivs", "nd").replace("no derivs", "nd").replace("attribution", "by"))
    if re.search(r"\bcc[ -]?0\b|\bcc[ -]?zero\b|public domain|\bzero\b", t):
        return "cc0", ""
    if "standard digital file" in t:
        return "sdfl", ""
    if re.search(r"\bl?gpl\b|gnu (lesser )?general public|\bgnu\b", t):
        return "gpl", ""
    words = set(re.findall(r"[a-z]+", t))
    cc = "cc" in words or "creative" in words or bool(m)
    parts = words & {"by", "nc", "sa", "nd"}
    if (cc or "by" in parts) and parts and not (words - {"cc", "by", "nc", "sa", "nd", "creative", "commons", "licence",
                                                     "license", "international", "unported", "generic", "the", "and"}):
        for k in ("by-nc-sa", "by-nc-nd", "by-nc", "by-nd", "by-sa", "by"):
            if set(k.split("-")) <= parts | {"by"}:
                return "cc-" + k, ""
    if re.search(r"personal use|private use|\bnc\b|not for (sale|resale|commercial)|no commercial", t):
        return "personal", ""
    if t in ("unknown", "none", "n/a", "-"):
        return "unknown", ""
    return "other", raw


_META = re.compile(r"<metadata\s+name=\"([^\"]+)\"[^>]*?(?:/>|>([^<]*)</metadata>)", re.I)
_URL = re.compile(r"https?://[^\s<>\"'`\\)\]]+", re.I)


def _first_link(*texts):
    for t in texts:
        for u in _URL.findall(t or ""):
            u = u.rstrip(".,;:!?")
            if re.search(r"creativecommons\.org|gnu\.org", u, re.I):
                continue
            try:
                return clean_link(u)
            except ValidationError:
                continue
    return ""


def read_3mf(src):
    """What a 3MF says about its maker: {"creator", "licence", "licenceText", "source"} (any of them).

    src is a path or a file object. Only the start of the model file is read: 3MF puts <metadata> before the mesh.
    Slicer projects (Bambu Studio, OrcaSlicer, MakerWorld downloads) write Designer and License; plain 3MF uses
    Designer, LicenseTerms and Copyright."""
    try:
        with zipfile.ZipFile(src) as z:
            names = z.namelist()
            name = "3D/3dmodel.model" if "3D/3dmodel.model" in names else next(
                (n for n in names if n.lower().endswith(".model") and "/" in n), None)
            if name is None:
                return {}
            with z.open(name) as f:
                head = f.read(HEAD_BYTES).decode("utf-8", "replace")
    except Exception:
        return {}
    meta = {}
    for k, v in _META.findall(head):
        meta.setdefault(k.strip().lower(), html.unescape(v or "").strip())
    out = {}
    who = meta.get("designer") or meta.get("author") or meta.get("creator") or ""
    if not who and meta.get("copyright"):
        who = re.sub(r"(?i)copyright|\(c\)|©|\b(19|20)\d\d\b|all rights reserved\.?|[,.]\s*$", " ", meta["copyright"])
    who = _text(who, MAX_CREATOR)
    if who:
        out["creator"] = who
    lic, text = licence_from_text(meta.get("license") or meta.get("licence") or meta.get("licenseterms") or "")
    if lic:
        out["licence"] = lic
        if text:
            out["licenceText"] = text
    link = _first_link(*(meta.get(k, "") for k in ("source", "origin", "url", "link", "modelurl", "sourceurl")))
    if link:
        out["source"] = link
    return out


_WHO_LINE = re.compile(
    r"^[ \t>*#-]*(?:designer|designed by|author|creator|created by|made by|model by|modelled by|sculpted by|sculptor)"
    r"[ \t]*[:=-]?[ \t]+(.{2,80})$", re.I | re.M)
_WHO_BY = re.compile(r"\bby[ \t]+([^\n]{2,60}?)[ \t]+(?:on thingiverse|on printables|is licensed under)", re.I)
_LIC_LINE = re.compile(r"^[ \t>*#-]*licen[cs]e[ \t]*[:=][ \t]*(.{2,120})$", re.I | re.M)
_LIC_UNDER = re.compile(r"licensed under (?:the |a |an )?([^\n.]{2,120})", re.I)
_LIC_CC = re.compile(r"creative commons[^\n.]{0,80}", re.I)
_LIC_WORDS = re.compile(r"standard digital file licen[cs]e|gnu (?:lesser )?general public licen[cs]e|"
                        r"(?:for )?personal use only|not for (?:re)?sale|not for commercial use|no commercial use", re.I)


def read_note(text):
    """What a readme or licence file says: {"creator", "licence", "licenceText", "source"} (any of them)."""
    if "<" in text and re.search(r"<(html|body|p|div|br)\b", text, re.I):
        text = html.unescape(re.sub(r"<[^>]{0,300}>", " ", text))
    out = {}
    m = _WHO_LINE.search(text) or _WHO_BY.search(text)
    if m:
        who = _text(_URL.sub("", m.group(1)), MAX_CREATOR).strip(" -:,.")
        if who:
            out["creator"] = who
    cands = []                  # (text, said outright: a "Licence: ..." line or "licensed under ...")
    m = re.search(r"creativecommons\.org/(?:licenses|publicdomain)/[a-z-]+", text, re.I)
    if m:
        cands.append((m.group(0), False))
    cands += [(x.group(1), True) for x in (_LIC_LINE.search(text), _LIC_UNDER.search(text)) if x]
    cands += [(x.group(0), False) for x in (_LIC_CC.search(text), _LIC_WORDS.search(text)) if x]
    other = ""
    for cand, said in cands:
        if "creativecommons.org" not in cand.lower():
            cand = re.sub(r"(?i)\s*licen[cs]e\.?\s*$", "", _URL.sub(" ", cand)).replace(" - ", " ")
        lic, lt = licence_from_text(cand)
        if lic and lic != "other":
            out["licence"] = lic
            break
        if lic == "other" and said and not other:
            other = lt
    else:
        if other:
            out["licence"], out["licenceText"] = "other", other
    link = _first_link(text)
    if link:
        out["source"] = link
    return out


def is_note_name(name):
    """A readme or licence file by its name ("README.txt", "LICENSE", "licence.md")."""
    stem, ext = os.path.splitext(name)
    if ext.lower() not in _NOTE_EXT:
        stem, ext = name, ""
    return bool(_NOTE_NAME.match(stem))


_BRACKET = re.compile(r"\[([^\[\]]{2,60})\]")
_NOT_A_NAME = re.compile(
    r"^(?:v?\d[\d.,x ]*(?:mm|cm|in|%|k|pcs?)?|(?:pre[- ]?|un)?supported|supports?|free|remix(?:ed)?|new|updated?|final|fixed|"
    r"stls?|3mf|obj|files?|nsfw|sfw|hollow(?:ed)?|solid|split|cut|merged|parts?|base|bases|lys|chitubox|fdm|resin|"
    r"\d+ ?(?:mm|cm)|scale .*|\d+[:/]\d+)$", re.I)


def creator_from_name(name):
    """'Dragon [Maple Works].stl' -> 'Maple Works' (the first [..] that is not a size, a version or a file note)."""
    if "[" not in name:
        return ""
    for b in _BRACKET.findall(name):
        b = _text(b.replace("_", " "), MAX_CREATOR)
        if b and not _NOT_A_NAME.match(b) and re.search(r"[^\W\d_]{2}", b):
            return b
    return ""


# ------------------------------------------------------------------ The index pass: read what files say, once per version
def _on_disk(root, p):
    """root is a folder, or a function from a library path to where it is on disk (extra sources)."""
    return root(p) if callable(root) else os.path.join(root, p)


def scan(entries, note_files=(), archive_tree=None, read_member=None, root=ROOT):
    """Fill the found-cache for this index: 3MF metadata and readme/licence files, read only where the version changed.

    entries: the index's (kind, path, name, name_lower, haystack, version, own); note_files: readme/licence files
    on disk as library paths; archive_tree(disk) and read_member(disk, full) come from library.py (not imported
    here, it imports this module). Nothing is ever written to the library."""
    old = FOUND.load().get("items", {})
    new = {}
    packs = {}
    for kind, p, _name, name_l, _hay, v, _own in entries:
        if kind == "archive":
            packs[p] = v
        elif kind == "model" and name_l.endswith(".3mf"):
            was = old.get(p)
            if was and was.get("v") == v:
                new[p] = was
                continue
            new[p] = {"v": v, "via": "file", "found": _scan_3mf(p, packs, read_member, root)}
    for p, v in packs.items():
        was = old.get(p)
        if was and was.get("v") == v:
            new[p] = was
            continue
        found = {}
        try:
            found = _scan_pack(_on_disk(root, p), archive_tree, read_member) if archive_tree and read_member else {}
        except Exception:
            found = {}
        new[p] = {"v": v, "via": "readme", "found": found}
    by_dir = {}
    for p in note_files:
        by_dir.setdefault(p.rpartition("/")[0], []).append(p)
    for d, files in by_dir.items():
        if not d:
            continue            # a readme at the very top says nothing about the whole library
        sig, found = [], {}
        for p in sorted(files, key=_note_rank):
            try:
                st = os.stat(_on_disk(root, p))
            except OSError:
                continue
            sig.append(f"{p.rpartition('/')[2]}:{int(st.st_mtime)}-{st.st_size}")
        v = "|".join(sig)
        was = old.get(d)
        if was and was.get("v") == v and was.get("via") == "readme":
            new[d] = was
            continue
        for p in sorted(files, key=_note_rank):
            try:
                with open(_on_disk(root, p), "rb") as f:
                    got = read_note(f.read(NOTE_BYTES).decode("utf-8", "replace"))
            except OSError:
                continue
            for k, val in got.items():
                found.setdefault(k, val)
        new[d] = {"v": v, "via": "readme", "found": found}
    if new != old:
        FOUND.save({"version": 1, "items": new})
        n = sum(1 for e in new.values() if e.get("found"))
        if n:
            log(f"credits: creator or licence found in {n} files")


def _note_rank(p):
    return (0 if p.rpartition("/")[2].lower().startswith("licen") else 1, p.lower())


def _scan_3mf(p, packs, read_member, root):
    disk = _on_disk(root, p)
    if os.path.isfile(disk):
        return read_3mf(disk)
    pack = next((a for a in tags.ancestors(p) if a in packs), None)       # a 3MF inside a pack
    if pack is None or read_member is None or ext_of(pack) != ".zip":
        return {}
    try:
        with zipfile.ZipFile(_on_disk(root, pack)) as z:
            info = z.getinfo(p[len(pack) + 1:])
            if info.file_size > PACKED_3MF_BYTES:
                return {}
            return read_3mf(io.BytesIO(z.read(info)))
    except Exception:
        return {}


def _scan_pack(disk, archive_tree, read_member):
    tree = archive_tree(disk)
    d = ""
    node = tree.get("", {"dirs": set(), "files": []})
    if len(node["dirs"]) == 1 and not node["files"]:       # everything in one folder: look there
        d = next(iter(node["dirs"]))
        node = tree.get(d, node)
    cands = sorted(((name, size, full) for name, size, full in node["files"] if is_note_name(name) and 0 < size <= 4 * NOTE_BYTES),
                   key=lambda t: _note_rank(t[0]))
    found = {}
    for _name, _size, full in cands[:4]:
        try:
            got = read_note(read_member(disk, full)[:NOTE_BYTES].decode("utf-8", "replace"))
        except Exception:
            continue
        for k, v in got.items():
            found.setdefault(k, v)
    return found


# ------------------------------------------------------------------ Working out what a file shows
_catalog_of = [None, None]       # fn(path) -> catalog id or None; fn() -> something that changes when catalogs do


def set_catalog_lookup(fn, sig=None):
    """Tell this module which catalog a library path belongs to, so lists, search and filters use a catalog's
    value too. fn(path) -> catalog id or None; sig() -> any value that changes when memberships change."""
    _catalog_of[:] = [fn, sig]
    with _ov_lock:
        _ov[:] = [None, None, None]


def _found_for(path, found):
    """The suggestion layer of one path: what its file says, then a [designer] in its name."""
    e = found.get(path)
    val = dict(e["found"]) if e and e.get("found") else {}
    via = {k: e.get("via", "file") for k in val} if val else {}
    if "creator" not in val and "[" in path:
        c = creator_from_name(path.rpartition("/")[2])
        if c:
            val["creator"] = c
            via["creator"] = "name"
    return val, via


def _layers(path, m, found, catalog=None, catalog_id=None):
    """[(value, where it is from, how)] nearest first: set by a person, then suggestions from the files."""
    out = []
    own = m.get(path)
    if own:
        out.append((own, path, "own"))
    if catalog:
        out.append((catalog, catalog_id, "catalog"))
    ups = list(reversed(tags.ancestors(path)))
    for a in ups:
        v = m.get(a)
        if v:
            out.append((v, a, "folder"))
    for p in [path] + ups:
        val, via = _found_for(p, found)
        if val:
            out.append((val, p, via))
    return out


def _resolve(layers):
    """Per field, the nearest layer that has it. -> {"creator", "licence", "source", "sell"} with where each is from."""
    out = {}
    sell = None
    for val, src, via in layers:
        person = isinstance(via, str)
        how = (lambda k: via) if person else (lambda k: via.get(k, "file"))
        for k in ("creator", "source"):
            if k not in out and val.get(k):
                out[k] = {"value": val[k], "from": src, "via": how(k), **({} if person else {"auto": True})}
        if "licence" not in out and val.get("licence") in _LIC:
            lic = _LIC[val["licence"]]
            text = val.get("licenceText", "") if lic["id"] == "other" else ""
            out["licence"] = {"value": lic["id"], "label": text or lic["label"], "short": _short(lic, text), "note": lic["note"],
                              "from": src, "via": how("licence"), **({"text": text} if text else {}),
                              **({} if person else {"auto": True})}
        # Selling: the nearest subject that says anything about the licence or about selling decides.
        if sell is None and person and (val.get("sell") in ("yes", "no") or val.get("licence") in _LIC):
            if val.get("sell") in ("yes", "no"):
                sell = {"value": val["sell"], "derived": False, "from": src, "via": via}
            else:
                sell = {"value": _LIC[val["licence"]]["sell"], "derived": True, "from": src, "via": via}
    lic = out.get("licence")
    if sell is None:
        sell = {"value": _LIC[lic["value"]]["sell"] if lic else "unknown", "derived": True,
                **({"from": lic["from"], "via": lic["via"], "auto": True} if lic else {})}
    if lic:
        sell["follows"] = _LIC[lic["value"]]["sell"]         # what the licence alone would say
    out["sell"] = sell
    return out


def _short(lic, text):
    if lic["id"] != "other" or not text:
        return lic["short"]
    return text if len(text) <= 18 else text[:17].rstrip() + "…"


def _compact(r):
    """The few fields a card, a badge and the filters need; None when there is nothing to show."""
    c, lic, sell = r.get("creator"), r.get("licence"), r["sell"]
    if not c and not lic and sell["derived"]:
        return None
    out = {"sell": sell["value"]}
    if c:
        out["creator"] = c["value"]
    if lic:
        out["licence"] = lic["value"]
        out["short"] = lic["short"]
    if (c and c.get("auto")) or (lic and lic.get("auto")):
        out["auto"] = True
    return out


def catalog_value(catalog_id):
    """A catalog's own value ({} when it has none)."""
    return dict(STORE.load().get("catalogs", {}).get(str(catalog_id or ""), {}))


def resolve(path, catalog=None):
    """What one file (or folder, or pack) shows, per field, with where each value is from.

    catalog: the value of the catalog the file is in (a dict as stored), or a catalog id to look it up; None when
    it is in none (then the lookup given to set_catalog_lookup is asked, if there is one). A file's own value
    wins, then the catalog's, then its folders', nearest first; what the file itself says fills the rest.
    -> {"creator"?: {"value", "from", "via", "auto"?}, "licence"?: {"value", "label", "short", "note", "text"?,
        "from", "via", "auto"?}, "source"?: {...}, "sell": {"value": yes|no|unknown, "derived", "follows"?, "from"?, "via"?}}
    via: own | catalog | folder (set by a person) or file | name | readme (a suggestion; "auto" is true)."""
    path = tags.clean_path(path)
    d = STORE.load()
    cid = None
    if isinstance(catalog, str):
        cid, catalog = catalog, d.get("catalogs", {}).get(catalog)
    elif catalog is None and _catalog_of[0] is not None:
        cid = _catalog_of[0](path)
        catalog = d.get("catalogs", {}).get(cid) if cid else None
    return _resolve(_layers(path, d.get("paths", {}), FOUND.load().get("items", {}), catalog, cid))


def badge(path, catalog=None):
    """The compact form of resolve(): {"creator"?, "licence"?, "short"?, "sell", "auto"?} or None."""
    return _compact(resolve(path, catalog))


def credit_of(path=None, catalog=None):
    """GET /api/credits?path=..&catalog=..: one subject's own value, what it shows and what its file says."""
    d = STORE.load()
    if not path:
        cid = clean_catalog(catalog)
        own = d.get("catalogs", {}).get(cid, {})
        return {"catalog": cid, "own": own, "shown": _resolve([(own, cid, "own")] if own else []), "found": {}}
    path = tags.clean_path(path)
    found, via = _found_for(path, FOUND.load().get("items", {}))
    r = resolve(path, clean_catalog(catalog) if catalog else None)
    return {"path": path, "own": d.get("paths", {}).get(path, {}), "shown": r, "found": found, "foundVia": via,
            "badge": _compact(r)}


class Overlay:
    """What every entry of one index snapshot shows, built once per change (like the tags overlay)."""

    __slots__ = ("shown", "hay", "creators", "licences", "sell", "empty", "_m", "_found", "_cats")

    def __init__(self, entries, hidden=()):
        d = STORE.load()
        m = self._m = d.get("paths", {})
        cats = self._cats = d.get("catalogs", {})
        found = self._found = {p: e for p, e in FOUND.load().get("items", {}).items() if e.get("found")}
        cat_of = _catalog_of[0] if cats else None
        self.shown = {}         # path -> compact value
        self.hay = {}           # path -> lowercase words a search can hit (the creator's name)
        self.empty = not m and not found and not cat_of
        creators, lics, sell = {}, {}, {"yes": 0, "no": 0, "unknown": 0}
        dir_layers = {}

        def below(d_):          # layers of a folder and everything above it: (set by a person, suggestions)
            r = dir_layers.get(d_)
            if r is None:
                up = d_.rpartition("/")[0]
                pa, pb = below(up) if up else ((), ())
                v = m.get(d_)
                val, via = _found_for(d_, found)
                r = (((v, d_, "folder"),) + pa if v else pa, ((val, d_, via),) + pb if val else pb)
                dir_layers[d_] = r
            return r

        dir_shown = {}
        for kind, p, *_rest in entries:
            if self.empty and "[" not in p:         # nothing set and nothing found: only names can say something
                continue
            up = p.rpartition("/")[0]
            own = m.get(p)
            cid = cat_of(p) if cat_of else None
            cat = cats.get(cid) if cid else None
            mine = found.get(p) or "[" in p[len(up):]
            if not own and not cat and not mine:        # the common case: what its folder shows
                c = dir_shown.get(up, 0)
                if c == 0:
                    pa, pb = below(up) if up else ((), ())
                    c = dir_shown[up] = _compact(_resolve(pa + pb)) if pa or pb else None
                if kind == "folder":
                    continue                            # a folder is a hit through its own value only
            else:
                pa, pb = below(up) if up else ((), ())
                val, via = _found_for(p, found)
                layers = (((own, p, "own"),) if own else ()) + (((cat, cid, "catalog"),) if cat else ()) + pa \
                    + (((val, p, via),) if val else ()) + pb
                c = _compact(_resolve(layers)) if layers else None
                if kind == "folder" and not own:
                    continue
            if not c:
                continue
            self.shown[p] = c
            if c.get("creator"):
                self.hay[p] = c["creator"].lower()
            if kind != "folder" and p not in hidden:
                if c.get("creator"):
                    k = c["creator"].lower()
                    x = creators.get(k)
                    creators[k] = [c["creator"], 1] if x is None else [x[0], x[1] + 1]
                if c.get("licence"):
                    lics[c["licence"]] = lics.get(c["licence"], 0) + 1
                sell[c["sell"]] += 1
        for v in list(m.values()) + list(cats.values()):       # set, but on nothing in the index yet: still a suggestion
            if v.get("creator"):
                creators.setdefault(v["creator"].lower(), [v["creator"], 0])
        self.creators = sorted(({"creator": c, "count": n} for c, n in creators.values()),
                               key=lambda r: (-r["count"], r["creator"].lower()))
        self.licences = [{"licence": k, "label": _LIC[k]["label"], "short": _LIC[k]["short"], "count": lics[k]}
                         for k in _LIC if k in lics]
        self.sell = sell

    def of(self, p):
        """The compact value of any path (also one not in the index, like a file added a moment ago)."""
        c = self.shown.get(p)
        if c is not None or self.empty and "[" not in p:
            return c
        cid = _catalog_of[0](p) if _catalog_of[0] and self._cats else None
        return _compact(_resolve(_layers(p, self._m, self._found, self._cats.get(cid) if cid else None, cid)))

    def match(self, p, want):
        """True when a path fits a search's creator:, licence: and sell: words (see split_query)."""
        c = self.shown.get(p)
        if c is None:
            return False
        who = c.get("creator", "").lower()
        if any(w not in who for w in want["creator"]):
            return False
        if want["licence"]:
            lic = _LIC.get(c.get("licence"))
            text = f'{lic["id"]} {lic["label"]} {c.get("short", "")}'.lower() if lic else ""
            if not lic or any(w != lic["id"] if w in _LIC else w not in text for w in want["licence"]):
                return False
        return not want["sell"] or c["sell"] in want["sell"]


_ov_lock = threading.Lock()
_ov = [None, None, None]        # snapshot, sig, Overlay


def overlay(snap):
    sig = (STORE._stat_sig(), FOUND._stat_sig(), tags.HIDDEN_STORE._stat_sig(), _catalog_of[1]() if _catalog_of[1] else None)
    with _ov_lock:
        if _ov[0] is snap and _ov[1] == sig:
            return _ov[2]
    ov = Overlay(snap.entries, tags.overlay(snap).hidden)
    with _ov_lock:
        _ov[:] = [snap, sig, ov]
    return ov


_Q = re.compile(r"^(creator|by|maker|designer|licen[cs]e|sell|sold):(.*)$")
_SELL_WORDS = {"yes": "yes", "y": "yes", "ok": "yes", "no": "no", "n": "no", "unknown": "unknown", "?": "unknown"}


def split_query(q):
    """'dragon creator:maple licence:cc-by sell:yes' -> ('dragon', {"creator": [..], "licence": [..], "sell": {..}}).
    The second value is None when the search has no such words (the usual case)."""
    if ":" not in (q or ""):
        return q, None
    rest, want = [], {"creator": [], "licence": [], "sell": set()}
    for w in q.split():
        m = _Q.match(w.lower())
        if not m or not m.group(2):
            rest.append(w)
        elif m.group(1) in ("sell", "sold"):
            want["sell"].add(_SELL_WORDS.get(m.group(2), "none"))
        elif m.group(1).startswith("licen"):
            want["licence"].append(m.group(2))
        else:
            want["creator"].append(m.group(2))
    if not (want["creator"] or want["licence"] or want["sell"]):
        return q, None
    return " ".join(rest), want


def summary(snap):
    """GET /api/credits: the pick list, and the creators and licences in use (for suggestions and filter chips)."""
    ov = overlay(snap)
    return {"licences": licences_public(), "creators": ov.creators, "used": ov.licences, "sell": ov.sell,
            "orphaned": STORE.load().get("orphaned", [])}


# ------------------------------------------------------------------ Changing
def change(body, exists, catalog_exists=None):
    """POST /api/credits. One of:
      {"paths": [..], "catalogs": [..], "set": {field: value}}   set these fields on every subject ("" clears one;
                                                                 fields left out stay as they are)
      {"paths": [..], "keep": true}                              write what the files say where nobody set a field
      {"restore": [{"path" or "catalog", "own": value}]}         put whole values back (Undo)
    -> {"items": [{"path" or "catalog", "own"}], "before": [the same, as it was]}
    exists(path) checks a library path; catalog_exists(id), when given, checks a catalog id."""
    restore = body.get("restore")
    todo = []                   # (kind, key, fn(old value) -> new value)
    if restore is not None:
        if not isinstance(restore, list) or not restore or len(restore) > MAX_SUBJECTS:
            raise ValidationError("Nothing to put back.")
        for r in restore:
            if not isinstance(r, dict):
                raise ValidationError("Nothing to put back.")
            val = clean_value(r.get("own") or {})
            if r.get("catalog"):
                todo.append(("catalogs", clean_catalog(r["catalog"]), lambda _old, v=val: v))
            else:
                todo.append(("paths", tags.clean_path(r.get("path")), lambda _old, v=val: v))
    else:
        paths = [tags.clean_path(p) for p in tags._list(body, "paths", MAX_SUBJECTS)]
        cats = [clean_catalog(c) for c in tags._list(body, "catalogs", MAX_SUBJECTS)]
        if not paths and not cats:
            raise ValidationError("Choose something to set the creator or licence on.")
        for p in paths:
            if not exists(p):
                raise ValidationError(f"Not in the library: {p}")
        for c in cats:
            if catalog_exists is not None and not catalog_exists(c):
                raise ValidationError(f"No catalog {c}.")
        if body.get("keep") is True:
            found = FOUND.load().get("items", {})

            def keep(old, p):
                r = _resolve(_layers(p, {p: old} if old else {}, found))
                new = dict(old)
                for k in ("creator", "source"):
                    if k not in new and r.get(k, {}).get("auto"):
                        new[k] = r[k]["value"]
                lic = r.get("licence")
                if "licence" not in new and lic and lic.get("auto"):
                    new["licence"] = lic["value"]
                    if lic.get("text"):
                        new["licenceText"] = lic["text"]
                return clean_value(new)

            todo = [("paths", p, lambda old, p=p: keep(old, p)) for p in dict.fromkeys(paths)]
        else:
            fields = body.get("set")
            if not isinstance(fields, dict) or not any(k in fields for k in FIELDS):
                raise ValidationError("Nothing to change.")
            given = {k: fields[k] for k in FIELDS if k in fields}
            clean_value(given)                                   # refuse a bad link or licence before any write

            def merged(old):
                new = dict(old)
                new.update(given)
                if "licence" in given and "licenceText" not in given:
                    new.pop("licenceText", None)
                return clean_value(new)

            todo = [("paths", p, merged) for p in dict.fromkeys(paths)] + [("catalogs", c, merged) for c in dict.fromkeys(cats)]

    def fn(d):
        items, before, changed = [], [], 0
        for kind, key, make in todo:
            m = d.setdefault(kind, {})
            old = m.get(key, {})
            new = make(old)
            changed += new != old
            if new:
                m[key] = new
            else:
                m.pop(key, None)
            label = "path" if kind == "paths" else "catalog"
            items.append({label: key, "own": new})
            before.append({label: key, "own": old})
        return {"items": items, "before": before, "changed": changed}

    return STORE.mutate(fn)


def forget_catalog(catalog_id):
    """A catalog was deleted: its value goes with it."""
    def fn(d):
        return d.get("catalogs", {}).pop(str(catalog_id), None) is not None

    with STORE.lock:
        d = STORE.load()
        if fn(d):
            STORE.save(d)


def repath(old, new=None):
    """A folder or file moved from old to new: its value (and those below it) follows."""
    fix = path_fixer(old, new)
    with STORE.lock:
        d = STORE.load()
        m = d.get("paths", {})
        if any(fix(p) != p for p in m):
            d["paths"] = {fix(p): v for p, v in m.items()}
            STORE.save(d)


def sweep(exists):
    """Index pass: values whose path is gone move to "orphaned" (kept, not dropped); one that is back returns."""
    now = int(time.time())
    with STORE.lock:
        d = STORE.load()
        m, orph = d.setdefault("paths", {}), d.setdefault("orphaned", [])
        gone = [p for p in m if not exists(p)]
        back = [o for o in orph if exists(o.get("path", ""))]
        if not gone and not back:
            return
        for o in back:
            orph.remove(o)
            m[o["path"]] = dict(o.get("value", {}), **m.get(o["path"], {}))
        for p in gone:
            orph.append({"path": p, "value": m.pop(p), "since": now})
        STORE.save(d)
