"""Assistants over MCP: the /mcp endpoint that lets an MCP app (a coding assistant, a chat app) read the library.

MCP Streamable HTTP without a stream: every request is one JSON-RPC 2.0 message sent with POST and answered with
one JSON object (application/json). Methods: initialize, ping, tools/list, tools/call; notifications get 202.

Who may call it is an agent made under Setup → Agents, with its token as "Authorization: Bearer sp_...". The
agent's record (settings.py) says what it may do:
  perms    the same permissions the rest of the site uses; reading needs none (as on the site).
  folders  library folders it can see (empty = all). Anything outside them does not exist for it: searches,
           folders, catalogs, the queue and the print history leave it out, and asking for it by path says
           "not found".
  mode     "propose" (default): a change it asks for waits for a person (proposals.py); "trusted": the change is
           made at once and recorded as approved. Either way it needs the permission that change needs on the site.

Never through MCP: deleting, moving or renaming files, Setup, or anything that sends to a printer.

Each tool works through the functions the pages use; nothing here computes a second copy of anything.
"""
import base64
import json
import os
import traceback

from config import AppError, NotFound, ext_of, log
import catalogs
import proposals
import credits
import descriptions
import profiles
import settings
import tags
from library import get_index, list_dir, path_exists, gcode_facts, resolve
from media import make_thumb
from queue_service import file_estimate, history_for, q_list, queue_totals
from store import COLL_STORE, FILAMENT_STORE, LOW_G, QUEUE_STORE

PROTOCOL = "2025-06-18"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")     # older clients get the same tools
SERVER = {"name": "Spooldog", "version": os.environ.get("SPOOLDOG_VERSION", "dev")}
INSTRUCTIONS = ("Spooldog is a home 3D-print library: folders of models (STL, 3MF, OBJ), packs (zip archives), "
                "catalogs, a print queue and the filament on the shelf. Paths are library paths like "
                "\"Category/Project/source/part.stl\". The get_, list_ and search_ tools only read. The propose_ tools ask "
                "for a change (tags, a collection, the queue, a note, a print preset) that usually waits for a person "
                "to approve it on the site. Nothing here prints, deletes, moves or renames files.")


class ToolError(Exception):
    """A plain message for the person behind the assistant; becomes an MCP tool error."""


# ------------------------------------------------------------------ what one agent can see
def _parts(p):
    return [x for x in str(p or "").strip("/").split("/") if x]


def _scope(agent):
    return [_parts(f) for f in (agent or {}).get("folders") or [] if _parts(f)]


def allowed(agent, path):
    """True when path is inside one of the agent's folders (or it has none)."""
    sc = _scope(agent)
    if not sc:
        return True
    p = _parts(path)
    return any(p[:len(f)] == f for f in sc)


def _leads_to(agent, path):
    """A folder above one of the agent's folders: it can open it to get there, and sees nothing else in it."""
    p = _parts(path)
    return any(len(f) > len(p) and f[:len(p)] == p for f in _scope(agent))


def _need(agent, path):
    path = str(path or "").strip().strip("/")
    if not path:
        raise ToolError("Give a path in the library.")
    if not allowed(agent, path):
        raise ToolError(f"There is nothing at “{path}”.")
    return path


def _catalog_visible(agent, cid):
    if not _scope(agent):
        return True
    c = catalogs.live().cats.get(cid)
    return bool(c) and any(allowed(agent, p) for p in c["parts"])


# ------------------------------------------------------------------ the tools
def _row(r):
    out = {k: r[k] for k in ("kind", "path", "name", "title", "part") if r.get(k)}
    if out.get("kind") != "catalog" and out.get("kind") != "folder":
        x = ext_of(out.get("path", ""))
        if x:
            out["format"] = x[1:].upper()
    if r.get("tags"):
        out["catalog_tags"] = r["tags"]
    if r.get("tagged"):
        out["tags"] = r["tagged"]
    if r.get("credit"):
        out["credit"] = r["credit"]
    c = r.get("catalog")
    if isinstance(c, dict):
        out["catalog"] = {k: c[k] for k in ("id", "name", "parts", "count") if c.get(k) not in (None, "")}
    if r.get("facts"):
        out["facts"] = r["facts"]
    return out


def search_library(agent, words="", tags=None, format="", limit=30):
    tag_list = _strs(tags, "tags")
    q = " ".join([str(words or "")] + ["tag:" + "".join(str(t).split()) for t in tag_list if str(t).strip()]).strip()
    if not q:
        raise ToolError("Give some words or a tag to search for.")
    fmt = str(format or "").strip().lower().lstrip(".")
    try:
        limit = max(1, min(int(limit or 30), 100))
    except (TypeError, ValueError, OverflowError):
        limit = 30
    out = []
    for r in catalogs.search(q):
        if r["kind"] == "catalog":
            if fmt or not _catalog_visible(agent, r["path"]):
                continue
        elif not allowed(agent, r["path"]):
            continue
        elif fmt and ext_of(r["path"]) != "." + fmt:
            continue
        out.append(_row(r))
        if len(out) >= limit:
            break
    return {"query": q, "format": fmt.upper(), "results": out, "count": len(out),
            "indexed": len(get_index().entries)}


def _items(rows, keys=("name", "path", "size")):
    return [{k: r[k] for k in keys if k in r} for r in rows]


def list_folder(agent, path="", catalog=""):
    cid = str(catalog or "").strip()
    if cid:
        if catalogs.is_id(cid):
            if not _catalog_visible(agent, cid):
                raise ToolError("That catalog is not here.")
        else:
            cid = _need(agent, cid)
        try:
            c = catalogs.get_catalog(cid, False)
        except NotFound as e:
            raise ToolError(str(e) if " " in str(e) else "That catalog is not here.")
        parts = [x for x in c["parts"] if allowed(agent, x["path"])]
        return {"catalog": c["id"], "name": c["name"], "subtitle": c.get("subtitle") or "", "notes": c.get("notes") or "",
                "pack": c["pack"], "tags": c.get("tags") or {}, "badge": c.get("badge") or {},
                "parts": _items(parts, ("name", "path", "size", "dir")),
                "attachments": _items([a for a in c["attachments"] if allowed(agent, a["path"])], ("name", "path", "kind"))}
    path = str(path or "").strip().strip("/")
    if path and not allowed(agent, path) and not _leads_to(agent, path):
        raise ToolError(f"There is no folder “{path}”.")
    try:
        d = list_dir(path)
    except NotFound:
        raise ToolError(f"There is no folder “{path}”." if path else "The library is empty.")
    except AppError as e:
        raise ToolError(str(e))
    if not allowed(agent, d["path"]) and d["path"]:        # a folder on the way to the agent's own ones
        return {"path": d["path"], "folders": _items([f for f in d["folders"] if allowed(agent, f["path"]) or _leads_to(agent, f["path"])], ("name", "path"))}
    if not d["path"] and _scope(agent):
        d["folders"] = [f for f in d["folders"] if allowed(agent, f["path"]) or _leads_to(agent, f["path"])]
        for k in ("archives", "models", "gcode", "pictures", "files"):
            d[k] = [x for x in d[k] if allowed(agent, x["path"])]
    out = {"path": d["path"], "folders": _items(d["folders"], ("name", "path"))}
    if d.get("up") is not None:
        out["up"] = d["up"]
    for k in ("models", "archives", "gcode", "pictures", "files"):
        if d[k]:
            out["packs" if k == "archives" else k] = _items(d[k], ("name", "path", "size", "kind", "facts"))
    return out


_HISTORY_KEYS = ("id", "title", "status", "added", "copies", "done", "scale", "colours", "estimate", "log", "history", "list")


def get_model(agent, path=""):
    path = _need(agent, path)
    if not path_exists(path):
        raise ToolError(f"There is nothing at “{path}”.")
    parent, _, name = path.rpartition("/")
    try:
        entry = next((x for k in ("models", "archives", "gcode", "pictures", "files")
                      for x in list_dir(parent)[k] if x["path"] == path), None)
    except (NotFound, AppError):
        entry = None
    if entry is None:
        raise ToolError(f"“{path}” is a folder; use list_folder for it.")
    snap = get_index()
    out = {"path": path, "name": name, "format": ext_of(name)[1:].upper(), "size_bytes": entry.get("size")}
    e = snap.catalog.get(path)
    if e:
        out["title"] = e.get("name")
    t = tags.tags_of(path, snap.catalog)
    out["tags"] = {"own": t["own"], "from_folders": [x["tag"] for x in t["inherited"]], "catalog": t["rule"]}
    if t.get("hidden"):
        out["hidden"] = True
    if descriptions.get(path):
        out["description"] = descriptions.get(path)
    cr = credits.credit_of(path)
    out["credit"] = cr.get("badge") or {}
    cid = catalogs.catalog_of(path)
    if cid and (not catalogs.is_id(cid) or _catalog_visible(agent, cid)):
        out["catalog"] = cid
    if ext_of(name) == ".gcode":
        out["gcode"] = gcode_facts(path)
    est = file_estimate(path)
    prints = history_for(path)
    saved = [dict(it["estimate"], scale=it.get("scale")) for it in prints if it.get("estimate")]
    out["estimates"] = {"from_file": est, "from_earlier_prints": saved[-3:]}
    out["printed"] = [{k: it[k] for k in _HISTORY_KEYS if k in it} for it in prints]
    return out


def get_thumbnail(agent, path=""):
    path = _need(agent, path)
    if not path_exists(path):
        raise ToolError(f"There is nothing at “{path}”.")
    try:
        p = make_thumb(path)
    except AppError as e:
        raise ToolError(str(e))
    except Exception:
        p = None
    if not p:
        raise ToolError(f"“{path}” has no picture.")
    with open(p, "rb") as f:
        data = f.read()
    return [{"type": "image", "data": base64.b64encode(data).decode(), "mimeType": "image/webp"},
            {"type": "text", "text": f"The card picture of {path} ({len(data) // 1024 + 1} KB)."}]


_QUEUE_KEYS = ("id", "path", "title", "status", "list", "copies", "done", "scale", "colours", "estimate", "priority",
               "note", "spool_warn", "added")


def get_queue(agent):
    q = q_list()
    items = [it for it in q["items"] if allowed(agent, it.get("path")) and (not it.get("source") or allowed(agent, it["source"]))]
    if len(items) != len(q["items"]):      # totals and ready-by over what this agent can see, worked out the same way
        q = dict(q, **queue_totals({"lists": [{k: v for k, v in lst.items() if k != "totals"} for lst in q["lists"]],
                                    "items": items}))
    return {"lists": q["lists"], "totals": q["totals"], "priorities": q.get("priorities"),
            "items": [{k: it[k] for k in _QUEUE_KEYS if k in it} for it in items]}


def get_filaments(agent):
    rows, _v = FILAMENT_STORE.parse()
    return {"spools": rows, "running_low": [r for r in rows if r.get("low") and not r.get("out")],
            "shopping_list": [r for r in rows if r.get("out") or r.get("low")],     # the page's Shopping list
            "running_low_below_g": LOW_G}


def list_presets(agent):
    return profiles.catalog(settings.presets())


# ------------------------------------------------------------------ the tools that ask for a change
def _strs(v, what, most=40):
    xs = v if isinstance(v, list) else ([v] if v not in (None, "") else [])
    if not all(isinstance(x, (str, int, float)) for x in xs):
        raise ToolError(f"Give the {what} as text.")
    xs = [" ".join(str(x).split()) for x in xs if str(x).strip()]
    if len(xs) > most:
        raise ToolError(f"At most {most} {what} at a time.")
    return xs


def _file(agent, path):
    path = _need(agent, path)
    if not path_exists(path):
        raise ToolError(f"There is nothing at “{path}”.")
    return path


def _propose(agent, kind, change, reason):
    """Record the change (a trusted agent's is made at once) and say what happened to it."""
    p = proposals.add(kind, change, "agent", reason, by=agent.get("name", ""), agent_id=agent.get("id", ""),
                      apply_now=settings.agent_mode(agent) == "trusted")
    if p["state"] == "failed":
        raise ToolError(f"{p['summary']}: {p['message']}")
    said = {"pending": "It waits for a person to approve it on the site.",
            "approved": "Done: this agent is trusted, so the change was made at once. " + p["message"]}[p["state"]]
    return {"proposal": p["id"], "state": p["state"], "summary": p["summary"], "message": said.strip()}


def propose_tags(agent, paths=None, add=None, remove=None, reason=""):
    settings.need(agent, "lists")
    ps = _strs(paths, "paths", tags.MAX_PATHS)
    if not ps:
        raise ToolError("Give the paths to tag.")
    ps = list(dict.fromkeys(_file(agent, p) for p in ps))
    a = [t for t in (tags.clean_tag(x) for x in _strs(add, "tags")) if t]
    r = [t for t in (tags.clean_tag(x) for x in _strs(remove, "tags")) if t]
    if not a and not r:
        raise ToolError("Give tags to add or remove.")
    return _propose(agent, "tags", {"paths": ps, "add": a, "remove": r}, reason)


def propose_collection_add(agent, collection="", path="", reason=""):
    settings.need(agent, "lists")
    want = " ".join(str(collection or "").split())
    cols = COLL_STORE.load()["collections"]
    col = next((c for c in cols if c["id"] == want), None) or next((c for c in cols if c["name"].lower() == want.lower()), None)
    if col is None:
        raise ToolError(f"There is no collection “{want}”. The collections are: {', '.join(c['name'] for c in cols)}.")
    if col.get("smart"):
        raise ToolError(f"{col['name']} is a smart collection: it fills itself from its rule.")
    p = str(path or "").strip().strip("/")
    if catalogs.is_id(p):
        if not (catalogs.exists(p) and _catalog_visible(agent, p)):
            raise ToolError("That catalog is not here.")
    else:
        p = _file(agent, p)
    if p in col["items"]:
        raise ToolError(f"{p} is in {col['name']} already.")
    return _propose(agent, "collection_add", {"collection": col["id"], "name": col["name"], "add": p}, reason)


def propose_queue_add(agent, path="", copies=1, list="", title="", note="", reason=""):
    settings.need(agent, "queue")
    p = _file(agent, path)
    disk, inner = resolve(p)
    if inner is None and os.path.isdir(disk):
        raise ToolError(f"“{p}” is a folder; queue the models in it one by one.")
    try:
        n = 1 if copies in (None, "") else int(str(copies))      # not 2.7 as 2, nor 0 as 1
    except ValueError:
        raise ToolError("Copies must be a whole number.")
    if not 1 <= n <= 100:
        raise ToolError("Copies must be between 1 and 100.")
    change = {"path": p, "copies": n, "by": str(agent.get("name") or "agent")[:20]}
    lid = str(list or "").strip()
    if lid:
        lists = QUEUE_STORE.load()["lists"]
        lst = next((x for x in lists if x["id"] == lid), None) or next((x for x in lists if x["name"].lower() == lid.lower()), None)
        if lst is None:
            raise ToolError(f"There is no queue list “{lid}”. The lists are: {', '.join(x['name'] for x in lists)}.")
        change["list"] = lst["id"]
    if str(title or "").strip():
        change["title"] = str(title).strip()[:200]
    if str(note or "").strip():
        change["note"] = str(note).strip()[:2000]
    return _propose(agent, "queue_add", change, reason)


def propose_note(agent, note=None, queue_item="", catalog="", reason=""):
    qid, cid = str(queue_item or "").strip(), str(catalog or "").strip().strip("/")
    if bool(qid) == bool(cid):
        raise ToolError("Give either a queue_item id or a catalog (an id or a pack path), not both.")
    if not isinstance(note, str):      # left out is not "empty it"
        raise ToolError("Give the new note as text (\"\" empties it).")
    text = note.strip()
    if qid:
        settings.need(agent, "queue")
        it = next((x for x in QUEUE_STORE.load()["items"] if x["id"] == qid), None)
        if it is None or not allowed(agent, it.get("path")) or (it.get("source") and not allowed(agent, it["source"])):
            raise ToolError("There is no such queue item.")
        return _propose(agent, "note", {"queue_item": qid, "title": it.get("title") or "", "note": text[:2000]}, reason)
    settings.need(agent, "lists")
    if catalogs.is_id(cid):
        if not (catalogs.exists(cid) and _catalog_visible(agent, cid)):
            raise ToolError("That catalog is not here.")
        name = (catalogs.live().cats.get(cid) or {}).get("name") or cid
    else:
        cid = _file(agent, cid)
        name = cid.rpartition("/")[2]
    return _propose(agent, "note", {"catalog": cid, "title": name, "notes": text}, reason)


def propose_preset(agent, preset=None, id="", reason=""):
    settings.need(agent, "lists")
    if not isinstance(preset, dict) or not preset:
        raise ToolError("Give the preset's settings (at least a name for a new one).")
    pid = str(id or "").strip().lower()
    if pid:
        cur = next((x for x in settings.presets() if x["id"] == pid), None)
        if cur is None:
            raise ToolError(f"There is no saved preset “{pid}”. list_presets shows them.")
        preset = dict(preset, name=preset.get("name") or cur["name"])
    elif not profiles.clean_preset(preset):
        raise ToolError("Give the new preset a name.")
    preset = {k: v for k, v in preset.items() if k != "id"}
    return _propose(agent, "preset", dict({"preset": preset}, **({"id": pid} if pid else {})), reason)


S = {"type": "string"}
WHY = dict(S, description="Why, in a sentence, for the person who approves it.")
TOOLS = [
    ("search_library", search_library, "Search the library",
     "Find models, packs, folders and catalogs by words in their names, paths, tags, notes and creator. "
     "Add tags to only get things with those tags, and a format (stl, 3mf, obj, gcode, zip) to only get those files. "
     "Words can also be creator:<name> or licence:<name>.",
     {"words": dict(S, description="Words to look for, e.g. \"dragon\" or \"cable clip\"."),
      "tags": {"type": "array", "items": S, "description": "Tags every result must have."},
      "format": dict(S, description="Only files of this kind: stl, 3mf, obj, gcode, zip…"),
      "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "At most this many results (30 if left out)."}}, []),
    ("list_folder", list_folder, "List a folder, pack or catalog",
     "What is in one folder of the library (sub-folders, models, packs, sliced files, pictures), what is inside a "
     "pack (a zip file's path), or a catalog's parts (its id from a search, or a pack's path). No path: the top of the library.",
     {"path": dict(S, description="A folder or pack path; empty for the top of the library."),
      "catalog": dict(S, description="A catalog id or a pack path, to get its parts.")}, []),
    ("get_model", get_model, "Facts about one model",
     "Everything the site knows about one file: format, file size, tags, creator and licence, print-time and "
     "filament estimates, and each time it was queued or printed (with notes and colours).",
     {"path": dict(S, description="The file's library path.")}, ["path"]),
    ("get_thumbnail", get_thumbnail, "A model's picture",
     "The small picture the site shows on a model's, folder's or pack's card.",
     {"path": dict(S, description="A file, folder or pack path.")}, ["path"]),
    ("get_queue", get_queue, "The print queue",
     "What is waiting to print: the queue's lists with their due dates, totals of time and filament, when each list "
     "is ready by, and each item with its status, copies and estimate.", {}, []),
    ("get_filaments", get_filaments, "Filament on the shelf",
     "Every spool: colour, material, brand, grams left and status; which are running low; and the shopping list "
     "(spools used up or running low).", {}, []),
    ("list_presets", list_presets, "Print presets",
     "The print profiles and the saved print presets (layer height, walls, infill, supports…) that queue items "
     "and estimates use.", {}, []),
    ("propose_tags", propose_tags, "Propose tags",
     "Ask to add or remove tags on models, packs or folders (needs the lists permission). It waits for a person to "
     "approve it, unless this agent is trusted.",
     {"paths": {"type": "array", "items": S, "description": "Library paths to tag."},
      "add": {"type": "array", "items": S, "description": "Tags to add, e.g. [\"painted\", \"gift\"]."},
      "remove": {"type": "array", "items": S, "description": "Tags to take off."},
      "reason": WHY}, ["paths"]),
    ("propose_collection_add", propose_collection_add, "Propose adding to a collection",
     "Ask to add a model, pack, folder or catalog to one of the collections (needs the lists permission).",
     {"collection": dict(S, description="The collection's name or id."),
      "path": dict(S, description="A library path or a catalog id."), "reason": WHY}, ["collection", "path"]),
    ("propose_queue_add", propose_queue_add, "Propose queueing a model",
     "Ask to put a model on the print queue (needs the queue permission). It is only queued: nothing is sent "
     "to the printer.",
     {"path": dict(S, description="The file's library path."),
      "copies": {"type": "integer", "minimum": 1, "maximum": 100, "description": "How many (1 if left out)."},
      "list": dict(S, description="A queue list's name or id (the first list if left out)."),
      "title": dict(S, description="A title for the queue item."),
      "note": dict(S, description="A note on the queue item."), "reason": WHY}, ["path"]),
    ("propose_note", propose_note, "Propose a note",
     "Ask to set the note of a queue item (needs the queue permission) or the notes of a catalog or pack (needs "
     "the lists permission). The new text replaces the old one.",
     {"note": dict(S, description="The whole new note."),
      "queue_item": dict(S, description="A queue item's id (from get_queue)."),
      "catalog": dict(S, description="A catalog id or a pack path."), "reason": WHY}, ["note"]),
    ("propose_preset", propose_preset, "Propose a print preset",
     "Ask to save a new print preset, or change a saved one by its id (needs the lists permission). Settings are "
     "the ones list_presets shows: name, base, nozzle, layer_height, infill, walls, supports and the rest.",
     {"preset": {"type": "object", "description": "The preset's settings; a new one needs a name."},
      "id": dict(S, description="A saved preset's id, to change it; leave out for a new preset."),
      "reason": WHY}, ["preset"]),
]
_BY_NAME = {t[0]: t for t in TOOLS}


def tools_list():
    return [{"name": n, "title": title, "description": desc,
             "inputSchema": {"type": "object", "properties": props, **({"required": req} if req else {}),
                             "additionalProperties": False},
             "annotations": {"title": title, "readOnlyHint": not n.startswith("propose_"), "openWorldHint": False,
                             **({"destructiveHint": False} if n.startswith("propose_") else {})}}
            for n, _fn, title, desc, props, req in TOOLS]


def _text(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def call_tool(agent, name, args):
    t = _BY_NAME.get(name)
    if t is None:
        return None
    _n, fn, _title, _desc, props, _req = t
    args = args if isinstance(args, dict) else {}
    extra = sorted(set(args) - set(props))
    try:
        if extra:
            raise ToolError(f"{name} does not take {', '.join(extra)}.")
        out = fn(agent, **args)
    except ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except AppError as e:
        return {"content": [{"type": "text", "text": str(e)[:300]}], "isError": True}
    except Exception as e:
        traceback.print_exc()
        log(f"mcp {name}: {e!r}"[:300])
        return {"content": [{"type": "text", "text": "Something went wrong on the server."}], "isError": True}
    if isinstance(out, list):
        return {"content": out}
    return {"content": [{"type": "text", "text": _text(out)}], "structuredContent": out}


# ------------------------------------------------------------------ JSON-RPC
def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle(agent, msg):
    """One JSON-RPC message in, its answer out (None for a notification or a response)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Not a JSON-RPC 2.0 message.")
    if "method" not in msg:
        return None                     # a response to something we asked: we never ask
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if "id" not in msg:
        return None                     # notifications (initialized, cancelled): nothing to answer
    if not isinstance(params, dict):
        return _error(mid, -32602, "params must be an object.")
    if method == "initialize":
        want = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want if want in PROTOCOLS else PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER, "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": tools_list()}}
    if method == "tools/call":
        res = call_tool(agent, params.get("name"), params.get("arguments"))
        if res is None:
            return _error(mid, -32602, f"There is no tool called “{params.get('name')}”.")
        return {"jsonrpc": "2.0", "id": mid, "result": res}
    return _error(mid, -32601, f"Spooldog does not do “{method}”.")


def handle_body(agent, raw):
    """(HTTP status, answer or None) for one POST body."""
    try:
        msg = json.loads(raw or b"")
    except ValueError:
        return 400, _error(None, -32700, "The body is not valid JSON.")
    if isinstance(msg, list):
        return 400, _error(None, -32600, "Send one message per request (no batches).")
    out = handle(agent, msg)
    return (202, None) if out is None else (200, out)
