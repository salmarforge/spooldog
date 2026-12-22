"""Collections, also smart ones that fill themselves."""
import secrets

import catalogs
from config import NotFound, ValidationError
from library import GRID_PRINTED, grid, resolve
from store import COLL_STORE
from queue_history import printed_by_path

# ------------------------------------------------------------------ Collections
# collections.json {"version": 1, "collections": [{"id", "name", "items": [path, ...], "parent"?: id,
#                   "smart"?: {"tags", "formats", "path", "source", "printed", "q"}}]}
# A smart collection's items are not stored: c_view fills them from the index each time it answers.
SMART_MAX = 500


def _smart_rule(raw):
    """A smart rule from a request: the grid's filters, at least one of them set."""
    if not isinstance(raw, dict):
        raise ValidationError("A smart rule is a set of filters.")
    words = lambda k: [str(x).strip()[:80] for x in (raw.get(k) or []) if str(x).strip()][:20]  # noqa: E731
    if isinstance(raw.get("tags"), str) or isinstance(raw.get("formats"), str):
        raise ValidationError("Tags and formats are lists.")
    rule = {"tags": words("tags"), "formats": [f.lower().lstrip(".") for f in words("formats")],
            "path": str(raw.get("path") or "").strip().strip("/")[:400],
            "source": str(raw.get("source") or "").strip().strip("/")[:400],
            "printed": str(raw.get("printed") or "any"), "q": str(raw.get("q") or "").strip()[:200]}
    if rule["printed"] not in GRID_PRINTED:
        raise ValidationError("Printed is one of " + ", ".join(GRID_PRINTED) + ".")
    if not (rule["tags"] or rule["formats"] or rule["path"] or rule["source"] or rule["q"] or rule["printed"] != "any"):
        raise ValidationError("A smart collection needs at least one filter.")
    return rule


def _parents(cols):
    """{id: parent id or None}, with a parent that is not there or a loop in the file read as top level."""
    ids = {c["id"] for c in cols}
    up = {c["id"]: (c.get("parent") if c.get("parent") in ids and c["id"] != "fav" else None) for c in cols}
    for cid in list(up):
        seen, x = {cid}, up[cid]
        while x is not None:
            if x in seen:
                up[cid] = None
                break
            seen.add(x)
            x = up[x]
    return up


def _set_parent(cols, col, parent):
    if parent in (None, ""):
        col.pop("parent", None)
        return
    if col["id"] == "fav":
        raise ValidationError("Favourites stays at the top.")
    parent = str(parent)
    if not any(x["id"] == parent for x in cols):
        raise NotFound(parent)
    up, x = _parents(cols), parent
    while x is not None:
        if x == col["id"]:
            raise ValidationError("A collection can't go inside itself or one of its own collections.")
        x = up.get(x)
    col["parent"] = parent


def c_change(cid, body):
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        cols = c["collections"]
        if cid is None:
            name = str(body.get("name", "")).strip()[:80] or "New collection"
            col = {"id": secrets.token_hex(4), "name": name, "items": []}
            if body.get("smart") is not None:
                col["smart"] = _smart_rule(body["smart"])
            _set_parent(cols, col, body.get("parent"))
            cols.append(col)
        else:
            col = next((x for x in cols if x["id"] == cid), None)
            if col is None:
                raise NotFound("That collection is not there any more. Reload the page.")
            if "parent" in body:
                _set_parent(cols, col, body["parent"])
            if "smart" in body:
                if col["id"] == "fav":
                    raise ValidationError("Favourites can't be a smart collection.")
                if body["smart"] is None:
                    col.pop("smart", None)
                else:
                    col["smart"] = _smart_rule(body["smart"])
                    col["items"] = []
        if "name" in body and cid is not None and col["id"] != "fav":
            col["name"] = str(body["name"]).strip()[:80] or col["name"]
        if body.get("add"):
            if col.get("smart"):
                raise ValidationError("A smart collection fills itself from its rule.")
            p = str(body["add"]).strip("/")
            if not (catalogs.is_id(p) and catalogs.exists(p)):
                resolve(p)
            if p not in col["items"]:
                col["items"].insert(0, p)
        if body.get("remove"):
            target = str(body["remove"]).strip("/")
            col["items"] = [x for x in col["items"] if x != target]
        if body.get("delete") and col["id"] != "fav":
            up = _parents(cols).get(col["id"])
            for x in cols:          # its collections move up to its parent: nothing is lost
                if x.get("parent") == col["id"]:
                    if up is None:
                        x.pop("parent", None)
                    else:
                        x["parent"] = up
            cols.remove(col)
        COLL_STORE.save(c)
        return c_view(c)


def c_view(data, show_hidden=False):
    """collections.json as the page reads it: smart collections filled from the index, a count for each."""
    cols, printed = [], None
    for col in data.get("collections", []):
        rule = col.get("smart")
        if isinstance(rule, dict):
            if printed is None:
                printed = printed_by_path()
            try:
                g = grid(rule.get("path") or "", True, "name", rule.get("printed") or "any", rule.get("formats") or [],
                         rule.get("source") or "", rule.get("tags") or [], rule.get("q") or "", show_hidden,
                         0, SMART_MAX, printed)
                col = dict(col, items=[i["path"] for i in g["items"]], count=g["total"])
            except (NotFound, ValidationError):         # its folder is gone: an empty collection, not an error
                col = dict(col, items=[], count=0)
        else:
            col = dict(col, count=len(col.get("items") or []))
        cols.append(col)
    return dict(data, collections=cols)
