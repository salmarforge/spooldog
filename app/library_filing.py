"""Filing uploads: suggestions, learned rules, undo, and the pass that files by itself."""
import os
import time
import traceback

import credits
import proposals
import settings
import sources
from config import DATA, FILER_ON, ROOT, filer, log, ValidationError
from store import COLL_STORE
from library_read import INDEX_WAKE, archive_tree, read_member
from library_changes import no_write, repath
from library_index import get_index


# ------------------------------------------------------------------ Upload filer integration
def _inner_names(disk):
    try:
        return [n for node in archive_tree(disk).values() for n, _s, _f in node["files"]]
    except Exception:
        return []


_places_memo = [None, None, None, None]      # snapshot, credit overlay, targets, places


def filing_places():
    """The projects an upload can join, with who made their files: {"Category/Project": {"designers":
    {lower name: [name, count]}}}. Only categories (a read-only library is never filed into); built from the index
    and the credits overlay, kept in memory until either changes."""
    snap, cov, ok = get_index(), credits.overlay(get_index()), {c for c, inbox in settings.filing_targets().items() if not inbox}
    if _places_memo[0] is snap and _places_memo[1] is cov and _places_memo[2] == ok:
        return _places_memo[3]
    ro = tuple(x["path"].strip("/") + "/" for x in settings.protected())     # read-only libraries inside a category
    out = {}
    for kind, p, *_rest in snap.entries:
        parts = p.split("/")
        if len(parts) < 2 or parts[0] not in ok or (kind == "folder") != (len(parts) == 2) or (p + "/").startswith(ro) \
                or any(r.startswith(p + "/") for r in ro):
            continue
        place = out.setdefault(parts[0] + "/" + parts[1], {"designers": {}})
        c = cov.shown.get(p) if kind in ("model", "archive") else None
        if c and c.get("creator"):
            x = place["designers"].setdefault(c["creator"].lower(), [c["creator"], 0])
            x[1] += 1
    _places_memo[:] = [snap, cov, ok, out]
    return out


def _pack_note(disk):
    """The text of a pack's readme (a licence file if it has none), at most credits.NOTE_BYTES of it."""
    notes = [(full.count("/"), not n.lower().startswith("read"), full) for node in archive_tree(disk).values()
             for n, size, full in node["files"] if credits.is_note_name(n) and size <= 4 * credits.NOTE_BYTES]
    if not notes:
        return ""
    return read_member(disk, min(notes)[2])[:credits.NOTE_BYTES].decode("utf-8", "replace")


FILING_ABOUT = {"places": filing_places, "note": _pack_note}
_names_cache = [None, None, None]      # (index snapshot, (targets, skip), library_index) — rebuilt once per index build


def _library_names(targets):
    """The library's name index for filing suggestions, built once per index build, not per upload."""
    snap = get_index()
    skip = [p["path"] for p in settings.protected()]      # read-only libraries are never a place to file into
    if _names_cache[0] is not snap or _names_cache[1] != (targets, skip):
        paths = [e[1] for e in snap.entries if e[0] in ("model", "archive")]
        _names_cache[:] = [snap, (dict(targets), skip), filer.library_index(paths, targets, skip)]
    return _names_cache[2]


def _filing_collections():
    """{id: name} of the collections filing may add to: not a smart one (it fills itself)."""
    return {c["id"]: c.get("name") or "" for c in COLL_STORE.load().get("collections", []) if not c.get("smart")}


def _collection_add(cid, path):
    """Add a filed file to collection `cid`; False (nothing changed) when it is gone or smart."""
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        col = next((x for x in c["collections"] if x["id"] == cid), None)
        if col is None or col.get("smart"):
            return False
        if path not in col["items"]:
            col["items"].insert(0, path)
            COLL_STORE.save(c)
        return True


def _collection_remove(cid, path):
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        col = next((x for x in c["collections"] if x["id"] == cid), None)
        if col is not None and path in col["items"]:
            col["items"] = [x for x in col["items"] if x != path]
            COLL_STORE.save(c)


def _with_collection(s, colls):
    """A suggestion or log entry with its collection's name, or without the collection when that is gone or smart."""
    cid = s.get("collection")
    if not cid:
        return s
    if cid not in colls:
        return dict(s, collection="")
    return dict(s, collection_name=colls[cid])


def _ai_waiting():
    """{upload: its filing suggestion that waits for approval}."""
    return {p["change"]["path"]: {"id": p["id"], "category": p["change"]["category"], "project": p["change"]["project"],
                                  "new": p["change"]["new"], "why": p["reason"], "size": p["change"]["size"]}
            for p in proposals.listing("pending")["proposals"] if p["kind"] == "file"}


def uploads():
    if filer is None:
        return {"writable": False, "auto": False, "pending": [], "filed": [], "categories": []}
    colls = _filing_collections()
    pend = filer.pending(ROOT, DATA, _inner_names, settings.filing_rules(), settings.filing_targets(),
                         _library_names(settings.filing_targets()), FILING_ABOUT)
    ai = _ai_waiting()
    for p in pend:
        a = ai.get(p["path"])
        if a and a["size"] == p["size"]:
            p["ai"] = a
    return {
        "writable": os.access(ROOT, os.W_OK),
        "auto": bool(FILER_ON) and settings.filing_mode() == "auto",     # the Home card's "filing itself" list
        "mode": settings.filing_mode(),
        "categories": list(settings.filing_targets()),
        "inboxes": [k for k, v in settings.filing_targets().items() if v],
        "short": dict({c["name"]: c["short"] for c in settings.categories()}, **{p["label"]: p["short"] for p in settings.protected()}),
        "pending": [dict(p, suggest=_with_collection(p["suggest"], colls)) for p in pend],
        "filed": [_with_collection(e, colls) for e in filer.recent_log(DATA)],
    }


def _picked_suggestion(path, category, into):
    """(why, how) of the suggestion for this upload when the place picked by hand is the one suggested, else
    ("", None): a choice of the user's own has no reason to show. Worked out here, not taken from the request."""
    rel = path.strip("/")
    full = os.path.join(ROOT, rel)
    if not rel or "/" in rel or rel.startswith(".") or not os.path.isfile(full):
        return "", None
    targets = settings.filing_targets()
    try:
        inner = _inner_names(full) if filer._split(rel)[1] in filer.PACK_EXT else ()
    except Exception:
        inner = ()
    try:
        s = filer.suggest(full, inner, settings.filing_rules(), filer.learned(DATA), targets,
                          _library_names(targets), FILING_ABOUT)
    except Exception:
        return "", None
    if s.get("category") != category or (s.get("project") or None) != into:
        return "", None
    return s.get("why") or "", s.get("rule")


def upload_file(body, ai_why=""):
    if filer is None or not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("move"))
    category = str(body.get("category", ""))
    sources.assert_not_source(category)
    sources.assert_not_source(str(body.get("path", "")))
    sources.assert_not_source(str(body.get("into", "")))
    rid = str(body.get("rule") or "")      # a learned rule accepted by hand counts toward its "filed N"
    rule = next((r["id"] for r in filer.learned(DATA) if r["id"] == rid and r["to"] == category), None)
    path, into = str(body.get("path", "")), str(body.get("into", "")) or None
    why, how = (ai_why, "ai") if ai_why else _picked_suggestion(path, category, into)
    cid = str(body.get("collection") or "")         # "and add to <collection>", picked on the filing sheet
    cid = cid if cid in _filing_collections() else None
    e = filer.file_one(
        ROOT, DATA, path, category,
        str(body.get("name", "")) or None, auto=False, targets=settings.filing_targets(),
        into=into, rule=rule, why=why, how=how, collection=cid,
    )
    repath(e["src"], e["dst"])
    if cid:
        _collection_add(cid, e["dst"])
    proposals.withdraw_filing(e["src"])
    INDEX_WAKE.set()
    return e


def upload_undo(body):
    if filer is None or not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("move"))
    e = filer.undo(ROOT, DATA, str(body.get("id", "")))
    if e.get("collection"):                 # out of the collection filing put it in, before the paths follow
        _collection_remove(e["collection"], e["dst"])
    repath(e["dst"], e["back"])
    INDEX_WAKE.set()
    return e


def learned_rules():
    """The rules learned from the user's choices, as Setup shows them."""
    if filer is None:
        return {"rules": []}
    colls = _filing_collections()
    return {"rules": [_with_collection(r, colls) for r in filer.learned(DATA, settings.filing_targets())]}


def learn_rule(body):
    """{"words", "to", "project", "collection"} saves a learned rule; {"remove": id} drops one."""
    if filer is None:
        raise ValidationError("Filing is not available on this install.")
    try:
        if body.get("remove"):
            filer.forget(DATA, str(body["remove"]))
        else:
            cid = str(body.get("collection") or "")
            filer.learn(DATA, body.get("words") or [], str(body.get("to", "")), str(body.get("project", "")),
                        targets=settings.filing_targets(), collection=cid if cid in _filing_collections() else "")
    except ValueError as e:
        raise ValidationError(str(e))
    return learned_rules()


def filing_try(body):
    """{"name"}: where an upload of that name would go, with the same suggesters as a real upload but the name
    only (nothing is read or moved) -> the suggestion plus "into", the path it would get."""
    if filer is None:
        raise ValidationError("Filing is not available on this install.")
    name = os.path.basename(str(body.get("name") or "").replace("\\", "/")).strip()[:200]
    if not name or name.startswith(".") or filer._split(name)[1] not in filer.UPLOAD_EXT:
        raise ValidationError("Try a file name that ends in " + ", ".join(sorted(filer.UPLOAD_EXT)) + ".")
    targets = settings.filing_targets()
    s = filer.suggest(name, (), settings.filing_rules(), filer.learned(DATA), targets, _library_names(targets),
                      {"places": filing_places}, ondisk=False)
    if not s.get("category"):
        return {"category": None, "why": "Nothing matches yet: it would wait on Home", "words": s["words"]}
    s = _with_collection(s, _filing_collections())
    return {k: s.get(k) for k in ("category", "project", "why", "sure", "rule", "words", "collection")} | {
        "into": filer.would_go(ROOT, name, s, targets), "collection_name": s.get("collection_name") or ""}


def filer_pass():
    """One pass of filing by itself, as Setup's filing mode says. Returns the entries made."""
    if not FILER_ON or filer is None:
        return []
    targets = settings.filing_targets()
    made = filer.auto_pass(ROOT, DATA, targets, settings.filing_rules(), _inner_names, log,
                           library=_library_names(targets), about=FILING_ABOUT, mode=settings.filing_mode(),
                           collections=_filing_collections())
    for e in made:
        repath(e["src"], e["dst"])
        proposals.withdraw_filing(e["src"])
        if e.get("collection"):
            _collection_add(e["collection"], e["dst"])
    if made:
        INDEX_WAKE.set()
    return made


def filer_loop():
    while True:
        time.sleep(60)
        try:
            filer_pass()
            import aisuggest        # late: it imports this module
            aisuggest.file_pass()   # last: only what is still without a sure place
        except Exception:
            traceback.print_exc()
