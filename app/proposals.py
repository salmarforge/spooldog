"""Proposals: changes that wait for a person to approve them (proposals.json in the data folder).

An assistant on /mcp (mcp.py), the filing helper and the optional AI suggestions all ask for changes the same way:
add(kind, payload, source, reason). A person sees them under /api/proposals and approves or denies each one.
Approving runs the very function the page uses for that change; nothing here writes the library's stores itself.

One proposal:
  {"id", "kind", "target", "change": payload, "summary": "Add tags painted, mini to planter.stl",
   "source": "agent" | "filing" | "ai" | ..., "by": agent name (agents only), "agent": agent id (agents only),
   "reason", "created", "state": "pending" | "approved" | "denied" | "failed", "decided", "message"}

Kinds and their payloads (what the page sends for the same change):
  tags            {"paths": [...], "add": [...], "remove": [...]}           tags.change_tags
  collection_add  {"collection": id, "name": its name, "add": path or catalog id}   queue_service.c_change
  queue_add       {"path", "copies"?, "list"?, "title"?, "note"?, "scale"?}  queue_service.q_add
  note            {"queue_item": id, "note"} or {"catalog": id or pack path, "notes"}
                                                                            queue_service.q_change / catalogs.change
  preset          {"preset": {...}, "id"?: an existing preset to change}     settings.save_preset
  description     {"path", "text"}                                          descriptions.change
  file            {"path", "size", "category", "project", "new"}            library.upload_file
"""
import os
import secrets
import threading
import time
import traceback

from config import DATA, AppError, ValidationError, log
from store import JsonStore

FILE = os.path.join(DATA, "proposals.json")
STORE = JsonStore(FILE, lambda: {"version": 1, "items": []})
KINDS = ("tags", "collection_add", "queue_add", "note", "preset", "description", "file")
STATES = ("pending", "approved", "denied", "failed")
KEEP_DECIDED = 300          # decided proposals kept for the page's history; pending ones are always kept
MAX_PENDING = 500
_decide = threading.Lock()  # one approval at a time: a proposal is applied once


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


def _short(path):
    return str(path or "").rstrip("/").rpartition("/")[2] or str(path or "")


def _words(xs):
    return ", ".join(str(x) for x in xs)


def describe(kind, c):
    """(target, one plain line) for a proposal."""
    if kind == "tags":
        paths = c.get("paths") or []
        where = _short(paths[0]) if len(paths) == 1 else f"{len(paths)} items"
        bits = []
        if c.get("add"):
            bits.append(f"add tags {_words(c['add'])}")
        if c.get("remove"):
            bits.append(f"remove tags {_words(c['remove'])}")
        line = " and ".join(bits) + f" {'to' if c.get('add') and not c.get('remove') else 'on'} {where}"
        return (paths[0] if len(paths) == 1 else _words(paths)[:300]), line[:1].upper() + line[1:]
    if kind == "collection_add":
        return c["add"], f"Add {_short(c['add'])} to the collection {c.get('name') or c['collection']}"
    if kind == "queue_add":
        n = int(c.get("copies") or 1)
        return c["path"], f"Queue {_short(c['path'])}" + (f" ({n} copies)" if n > 1 else "")
    if kind == "note":
        if c.get("queue_item"):
            return c["queue_item"], f"Set the note on queue item {c.get('title') or c['queue_item']}"
        return c["catalog"], f"Set the notes of {c.get('title') or _short(c['catalog'])}"
    if kind == "description":
        return c["path"], f"Describe {_short(c['path'])}: “{c['text']}”"
    if kind == "file":
        where = (f"{c['category']} › {c['project']}" if c.get("project")
                 else f"a new project “{c['new']}” in {c['category']}" if c.get("new") else f"the {c['category']} library")
        return c["path"], f"File {c['path']} into {where}"
    if kind == "preset":
        name = (c.get("preset") or {}).get("name") or c.get("id")
        return c.get("id") or name, (f"Change the print preset {name}" if c.get("id") else f"Save a new print preset {name}")
    return "", kind


def _check(kind, c):
    if kind not in KINDS:
        raise ValidationError(f"There is no kind of change called “{kind}”.")
    if not isinstance(c, dict):
        raise ValidationError("A proposal needs what it changes.")
    need = {"tags": ("paths",), "collection_add": ("collection", "add"), "queue_add": ("path",), "preset": ("preset",),
            "description": ("path", "text"),
            "file": ("path", "category")}
    for k in need.get(kind, ()):
        if not c.get(k):
            raise ValidationError(f"A {kind} proposal needs {k}.")
    if kind == "tags" and not (c.get("add") or c.get("remove")):
        raise ValidationError("Give tags to add or remove.")
    if kind == "note" and not (c.get("queue_item") or c.get("catalog")):
        raise ValidationError("Say what the note is for: a queue item or a catalog.")


def _file(c, why):
    """File the upload, only while it is still the one asked about and the project named is still there."""
    from config import ROOT
    from library import upload_file
    full = os.path.join(ROOT, c["path"])
    if not os.path.isfile(full) or os.path.getsize(full) != c.get("size"):
        raise ValidationError("That upload is not waiting any more.")
    if c.get("project") and not os.path.isdir(os.path.join(ROOT, c["category"], c["project"])):
        raise ValidationError("That project is not there any more.")
    e = upload_file({"path": c["path"], "category": c["category"], "into": c.get("project") or "",
                     "name": "" if c.get("project") else c.get("new") or ""}, ai_why=why or "Suggested by AI")
    c["filed"] = e["id"]        # what Undo needs
    return f"Filed in {e['project']}."


def withdraw_filing(path):
    """The upload was filed some other way: its waiting suggestion is over."""
    with STORE.lock:
        d = STORE.load()
        hit = [p for p in d.get("items") or [] if p.get("kind") == "file" and p.get("state") == "pending"
               and p["change"].get("path") == path]
        for p in hit:
            p.update(state="denied", decided=_now(), message="The upload was filed another way.")
        if hit:
            STORE.save(d)


def _apply(kind, c, why=""):
    """Make the change with the page's own function; returns a plain message. Raises on failure."""
    import catalogs
    import descriptions
    import settings
    import tags
    from library import path_exists
    from queue_service import c_change, q_add, q_change
    if kind == "file":
        return _file(c, why)
    if kind == "tags":
        r = tags.change_tags({"paths": c["paths"], "add": c.get("add") or [], "remove": c.get("remove") or []}, path_exists)
        return r.get("message") or "Tags changed."
    if kind == "collection_add":
        if not any(x["id"] == c["collection"] for x in c_list()):
            raise ValidationError("That collection is not there any more.")
        c_change(c["collection"], {"add": c["add"]})
        return "Added to the collection."
    if kind == "queue_add":
        body = {k: c[k] for k in ("path", "copies", "list", "title", "note", "scale") if c.get(k) not in (None, "")}
        it = q_add(dict(body, by=str(c.get("by") or "proposal")))
        return f"Queued as {it['title']}."
    if kind == "note":
        if c.get("queue_item"):
            q_change(c["queue_item"], {"note": c.get("note") or ""})
        else:
            catalogs.change({"op": "notes", "id": c["catalog"], "notes": c.get("notes") or ""})
        return "Note saved."
    if kind == "description":
        descriptions.change({"path": c["path"], "text": c["text"]}, path_exists)
        return "Description saved."
    if kind == "preset":
        out = settings.save_preset(dict(c["preset"]), pid=c.get("id") or None)
        return f"Preset {out['preset']['name']} saved."
    raise ValidationError(f"There is no kind of change called “{kind}”.")


def c_list():
    from store import COLL_STORE
    return COLL_STORE.load()["collections"]


def _run(p):
    """Apply one proposal in place: approved with a message, or failed with a plain one. Never raises."""
    try:
        p["message"] = _apply(p["kind"], p["change"], p.get("reason", ""))
        p["state"] = "approved"
    except AppError as e:
        msg = str(e).strip()
        if type(e).__name__ == "NotFound" and " " not in msg:
            msg = "What it changes is not there any more."
        p["state"], p["message"] = "failed", msg[:300] or "It could not be done."
    except OSError as e:
        log(f"proposal {p['id']}: {e!r}"[:300])
        p["state"], p["message"] = "failed", "It could not be saved: this site can only read that part of the library."
    except Exception as e:
        traceback.print_exc()
        log(f"proposal {p['id']}: {e!r}"[:300])
        p["state"], p["message"] = "failed", "Something went wrong while making this change."
    p["decided"] = _now()
    return p


def _prune(items):
    decided = [i for i, p in enumerate(items) if p.get("state") != "pending"]
    drop = set(decided[:-KEEP_DECIDED]) if len(decided) > KEEP_DECIDED else set()
    return [p for i, p in enumerate(items) if i not in drop]


def add(kind, payload, source, reason="", by="", agent_id="", apply_now=False):
    """Record a proposed change and return it. apply_now (a trusted agent): made at once and recorded as approved,
    or failed with its message."""
    _check(kind, payload)
    target, summary = describe(kind, payload)
    p = {"id": secrets.token_hex(4), "kind": kind, "target": target, "change": payload, "summary": summary,
         "source": str(source or "")[:20] or "agent", "reason": " ".join(str(reason or "").split())[:500],
         "created": _now(), "state": "pending", "message": ""}
    if by:
        p["by"] = str(by)[:60]
    if agent_id:
        p["agent"] = str(agent_id)[:40]
    with _decide:
        if apply_now:
            _run(p)
        with STORE.lock:
            d = STORE.load()
            items = d.setdefault("items", [])
            if p["state"] == "pending" and sum(1 for x in items if x.get("state") == "pending") >= MAX_PENDING:
                raise ValidationError("There are too many changes waiting for approval. Ask a person to go through them first.")
            items.append(p)
            d["items"] = _prune(items)
            STORE.save(d)
    return p


def listing(state=""):
    """GET /api/proposals: newest first, optionally one state."""
    state = str(state or "").strip()
    if state and state not in STATES:
        raise ValidationError("State must be one of " + ", ".join(STATES) + ".")
    items = STORE.load().get("items") or []
    out = [p for p in reversed(items) if not state or p.get("state") == state]
    return {"proposals": out, "pending": sum(1 for p in items if p.get("state") == "pending")}


def decide(pid, approve):
    """POST /api/proposals/<id>/approve or /deny. A change that cannot be written ends failed, with its message."""
    with _decide:
        p = next((x for x in STORE.load().get("items") or [] if x.get("id") == pid), None)
        if p is None:
            raise ValidationError("That proposal is not there any more.")
        if p.get("state") != "pending":
            raise ValidationError(f"That proposal was already {p.get('state')}.")
        if approve:
            _run(p)
        else:
            p.update(state="denied", decided=_now(), message="Denied.")
        with STORE.lock:
            d = STORE.load()
            d["items"] = [p if x.get("id") == pid else x for x in d.get("items") or []]
            STORE.save(d)
    return p
