"""Assistants over MCP: the /mcp endpoint that lets an MCP app (a coding assistant, a chat app) read the library.

MCP Streamable HTTP without a stream: every request is one JSON-RPC 2.0 message sent with POST and answered with
one JSON object (application/json). Methods: initialize, ping, tools/list, tools/call; notifications get 202.

Who may call it is an agent made under Setup → Agents, with its token as "Authorization: Bearer sp_...". The
agent's record (settings.py) says what it may do:
  perms    the same permissions the rest of the site uses; reading needs none (as on the site).
  folders  library folders it can see (empty = all). Anything outside them does not exist for it: searches,
           folders, catalogs, the queue and the print history leave it out, and asking for it by path says
           "not found".
  mode     "propose" (default) or "trusted"; for the tools that change things, which come later.

Never through MCP: deleting, moving or renaming files, Setup, or anything that sends to a printer.

Each tool works through the functions the pages use; nothing here computes a second copy of anything.
"""
import base64
import json
import os
import traceback

from config import AppError, NotFound, ext_of, log
import catalogs
import credits
import profiles
import settings
import tags
from library import get_index, list_dir, path_exists, gcode_facts
from media import make_thumb
from queue_service import file_estimate, history_for, q_list, queue_totals
from store import FILAMENT_STORE, LOW_G

PROTOCOL = "2025-06-18"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")     # older clients get the same tools
SERVER = {"name": "Spooldog", "version": os.environ.get("SPOOLDOG_VERSION", "dev")}
INSTRUCTIONS = ("Spooldog is a home 3D-print library: folders of models (STL, 3MF, OBJ), packs (zip archives), "
                "catalogs, a print queue and the filament on the shelf. Paths are library paths like "
                "\"Category/Project/source/part.stl\". These tools only read; nothing here prints or changes files.")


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
    tag_list = tags if isinstance(tags, list) else ([tags] if tags else [])
    q = " ".join([str(words or "")] + ["tag:" + "".join(str(t).split()) for t in tag_list if str(t).strip()]).strip()
    if not q:
        raise ToolError("Give some words or a tag to search for.")
    fmt = str(format or "").strip().lower().lstrip(".")
    try:
        limit = max(1, min(int(limit or 30), 100))
    except (TypeError, ValueError):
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


S = {"type": "string"}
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
]
_BY_NAME = {t[0]: t for t in TOOLS}


def tools_list():
    return [{"name": n, "title": title, "description": desc,
             "inputSchema": {"type": "object", "properties": props, **({"required": req} if req else {}),
                             "additionalProperties": False},
             "annotations": {"title": title, "readOnlyHint": True, "openWorldHint": False}}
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
