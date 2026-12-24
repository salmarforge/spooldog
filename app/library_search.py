"""Looking through the index: recent files, counts, search and the library grid."""
import os
import re
import time
import traceback
import urllib.parse

import catalogs
import credits
import descriptions
import ownthumb
import settings
import sources
import tags
from config import ext_of, NotFound, stem_of, ValidationError
from names import fold
from library_read import gcode_facts
from library_index import get_index


def recent(show_hidden=False):
    """Home's recent cards without hidden ones (or with them marked), each with its tags."""
    snap = get_index()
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
    snap = get_index()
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
    snap = get_index()
    res = _search_hits(snap, q, show_hidden)
    res.sort()
    ov = tags.overlay(snap)
    cov = credits.overlay(snap)
    hidden = ov.hidden
    out = []
    cat = snap.catalog
    for *_r, kind, p, name, v in res[:limit]:
        row = {"kind": kind, "path": p, "name": name, "v": v}
        if p in snap.stats:
            row["size"] = snap.stats[p][0]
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
    for w in fold(q or "").split():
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
GRID_THUMB_REV = "2"      # the grid's /thumb addresses carry the same revision the page uses, so a cover a browser
                          # kept for a year is asked for again under its new address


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
    words = [w for w in fold(q or "").split() if not w.startswith("tag:") and ":" not in w]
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
                    base = fold(part.rsplit("/", 1)[-1])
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
         show_hidden=False, offset=0, limit=120, printed_of=None,
         can="any", can_of=None):
    """Models of a folder (or of everything under it with flat), filtered, sorted and in pages, from the index.

    printed_of: {path: "printed" | "failed"} from the queue's history. Answers the toolbar's listing contract:
    total/bytes of the filtered set, library for the whole library (no hidden, no Archive), items, folders
    (their models and bytes), next.

    can keeps what can be printed ("loaded", "shelf" which includes loaded) or what is "missing" something;
    can_of(files) is canprint.check."""
    snap = get_index()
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
    sources.assert_there(path)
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

    if can not in ("any", "loaded", "shelf", "missing"):
        raise ValidationError("Can print is one of any, loaded, shelf, missing.")
    lib_n = lib_b = 0
    found = []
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
        found.append((p, size, pr, h, e[5]))

    verdicts, checking = {}, 0
    if can != "any":        # asked last: it reads each model it is given
        verdicts, checking = can_of([(x[0], x[4]) for x in found])
        keep = ("loaded", "shelf") if can == "shelf" else (can,)
        found = [x for x in found if (verdicts.get(x[0]) or {}).get("state") in keep]

    picked, folders = [], {}
    for p, size, pr, h, v in found:
        rest = p[len(pre):]
        if not flat and "/" in rest:
            sub = rest.split("/", 1)[0]
            f = folders.get(sub)
            if f is None:
                folders[sub] = f = [0, 0]
            f[0] += 1
            f[1] += size
            continue
        picked.append((p, size, pr, h, v))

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
            "printed": pr, "thumb": f"/thumb?path={urllib.parse.quote(p, safe='')}&v={urllib.parse.quote(v + ownthumb.suffix(p), safe='')}&r={GRID_THUMB_REV}",
            "project": proj, "hidden": h,
        })
        if can != "any":
            items[-1]["can"] = verdicts[p]
    out_folders = [] if flat else [
        {"path": pre + n, "name": n, "models": c[0], "bytes": c[1]} for n, c in sorted(folders.items(), key=lambda kv: kv[0].lower())]
    nxt = offset + limit
    return {"total": total, "bytes": nbytes, "library": {"models": lib_n, "bytes": lib_b},
            "items": items, "folders": out_folders, "next": nxt if nxt < total else None, "checking": checking}
