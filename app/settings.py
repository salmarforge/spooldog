"""What one install sets up for itself: categories, read-only libraries, filing rules and agents.

Kept in <data>/settings.json and edited from the site's Setup page. With no file the site runs with plain
defaults: every top-level folder of the library is a category, nothing is read-only, uploads are filed by
hand and there is no agent.

  categories  [{"name", "short", "minis"}]   top-level folders that hold projects; "minis" picks the fine
                                             figure profile and the grey default colour. Empty = every folder.
  protected   [{"path", "label", "inbox", "projects", "catalog"}]
                                             a folder the site never changes. Uploads that belong to it go to
                                             <path>/<inbox>; a print made from it becomes a project under the
                                             category "projects". "catalog": true gives it a catalog page
                                             (catalog.py; rules in <data>/catalog.json).
  filing      [{"to", "match", "collection"?}]  first rule whose regex matches an upload's name decides where it
                                             goes: a category name or a protected library's label.
                                             "collection": the id of a collection it also adds the file to.
  filing_mode  "auto" (default): an upload with a sure suggestion is filed by itself; "ask": nothing is, every
               upload waits on Home with its suggestion first.
  agents      [{"id", "name", "hash", "perms", "folders", "mode"}]
                                             helpers that work through the API with a token. See PERMS.
                                             "folders": library folders it sees through MCP (empty = all);
                                             "mode": "propose" (default) or "trusted" (mcp.py).
  thumbs_all  true: after a scan that found changes, every missing thumbnail is drawn (media.draw_all).
  firstrunDismissed  true once the welcome for a first-time visitor has been closed.
  catalogAll  true: with no read-only library that has a catalog, the whole library gets one (set by the
              catalog starter, suggest_catalog()).
  spoolmanUrl  the address of a Spoolman (spool tracker) to read the spools from; "" = off. Until it is saved
               once, PRINTS_SPOOLMAN_URL presets it (spoolman.py).
  spoolmanTracksPrints  true: the printer tells Spoolman what it used, so the site takes nothing off.
  ai           {"on", "url", "model", "api_key", "daily_cap", "pictures", "auto"}: optional AI suggestions
              (aisuggest.py). The key is never sent to the page, is left out of backups and only goes to the
              address it was entered for.
  dupes_fast_shape  false: the duplicate finder signs large 3MF projects from all their triangles (slower);
                    on (the default, nothing stored) it uses part of them.
  filament_list     true: the site reads the shared public filament list (filamentdb.py) to fill in a new spool.
                    Off by default, and while it is off nothing is asked for anywhere.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import costs
from config import BED, CAMERA_URL, DATA, DEMO, DEMO_READONLY, PRINTER_KIND, PRINTER_NAME, PRINTER_URL, ROOT, SEND_DRY, SLICER_DOC_URL, WISH_PORT, WISH_URL, ForbiddenError, ValidationError, catalog
from names import odd_name
import profiles

FILE = os.path.join(DATA, "settings.json")
PERMS = {
    "ask": "Pick up requests from the Ask button and report the result",
    "queue": "Add and change queue items (file, title, status, notes, photos)",
    "send": "Slice a queue item and put it on the printer (never starts a print)",
    "files": "Add files and reference photos, rename projects, file new uploads",
    "delete": "Delete files (they stay in the trash for 30 days)",
    "lists": "Edit the filament list, collections, tags and print presets",
}
_lock = threading.RLock()
_cache = {"mtime": None, "data": None}
_NAME_RE = re.compile(r'[\\/:*?"<>|]')


def _blank():
    return {"categories": [], "protected": [], "filing": [], "agents": [], "presets": []}


def load():
    try:
        m = os.stat(FILE).st_mtime_ns
    except OSError:
        return _blank()
    with _lock:
        if _cache["mtime"] != m:
            try:
                with open(FILE, encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                d = {}
            out = _blank()
            for k in out:
                if isinstance(d.get(k), list):
                    out[k] = [x for x in d[k] if isinstance(x, dict)]
            for k in ("firstrunDismissed", "catalogAll", "pack_videos", "thumbs_all", "filament_list", "wishPage"):
                if d.get(k) is True:
                    out[k] = True
            if isinstance(d.get("siteUrl"), str):
                out["siteUrl"] = d["siteUrl"]
            if isinstance(d.get("spoolmanUrl"), str):
                out["spoolmanUrl"] = d["spoolmanUrl"]
            if d.get("spoolmanTracksPrints") is True:
                out["spoolmanTracksPrints"] = True
            if isinstance(d.get("currency"), str):
                out["currency"] = d["currency"]
            if isinstance(d.get("powerPerHour"), (int, float)):
                out["powerPerHour"] = d["powerPerHour"]
            if d.get("dupes_fast_shape") is False:
                out["dupes_fast_shape"] = False
            if d.get("filing_mode") in FILING_MODES:
                out["filing_mode"] = d["filing_mode"]
            if isinstance(d.get("ai"), dict):
                out["ai"] = d["ai"]
            if isinstance(d.get("priorityNames"), dict):
                out["priorityNames"] = {k: str(v) for k, v in d["priorityNames"].items() if k in PRIORITIES and v}
            _cache.update(mtime=m, data=out, rules=None)
        return _cache["data"]


PRIORITIES = ("urgent", "high", "normal", "low")
_PRIORITY_NAMES = {"urgent": "Urgent", "high": "High", "normal": "Normal", "low": "Low"}


def priorities():
    """The queue's priorities in order, with the names the site shows (renamable in Setup)."""
    names = load().get("priorityNames") or {}
    return [{"id": p, "name": names.get(p) or _PRIORITY_NAMES[p]} for p in PRIORITIES]


def pack_videos():
    """Whether videos inside packs play on the site (Setup; off by default: they can be large)."""
    return bool(load().get("pack_videos"))


def thumbs_all():
    """Whether every missing thumbnail is drawn after a scan that found changes (off by default)."""
    return bool(load().get("thumbs_all"))


def dupes_fast_shape():
    """Whether the duplicate finder compares large 3MF projects the fast way (Setup; on by default)."""
    return load().get("dupes_fast_shape") is not False


def filament_list():
    """Whether the shared public filament list is used (Setup; off by default, and nothing is asked for while off).
    The look-only demo never asks for it."""
    return bool(load().get("filament_list")) and not DEMO_READONLY


def _save(d):
    tmp = f"{FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, FILE)
    _cache["mtime"] = None


def power_per_hour():
    """What an hour of printing costs in electricity; 0 when not set."""
    return load().get("powerPerHour") or 0


def spoolman():
    """{"url", "tracks"}: the Spoolman address ("" = off; the env var until one is saved) and whether the
    printer reports its own usage to it. The look-only demo never asks another machine anything."""
    if DEMO_READONLY:
        return {"url": "", "tracks": False}
    d = load()
    u = d["spoolmanUrl"] if "spoolmanUrl" in d else os.environ.get("PRINTS_SPOOLMAN_URL", "")
    return {"url": str(u or "").strip().rstrip("/"), "tracks": bool(d.get("spoolmanTracksPrints"))}


def ai():
    """The AI settings with their defaults. "api_key" is empty unless it was entered for the current address."""
    d = load().get("ai") or {}
    url = str(d.get("url") or "")
    cap = d.get("daily_cap")
    return {"on": d.get("on") is True, "url": url, "model": str(d.get("model") or ""),
            "api_key": str(d.get("api_key") or "") if d.get("key_url_secret") == url else "",
            "daily_cap": cap if type(cap) is int and cap >= 0 else 50,
            "pictures": d.get("pictures") is not False, "auto": d.get("auto") is True}


def _ai_update(cur, new):
    if not isinstance(new, dict):
        raise ValidationError("The AI settings must be an object.")
    out = dict(cur)
    for k in ("on", "pictures", "auto"):
        if k in new:
            out[k] = new[k] is True
    if "url" in new:
        u = str(new["url"] or "").strip().rstrip("/")[:300]
        if u and not re.match(r"^https?://[^\s/]+", u, re.I):
            raise ValidationError("The AI address starts with http:// or https://.")
        out["url"] = u
    if "model" in new:
        out["model"] = str(new["model"] or "").strip()[:200]
    if "daily_cap" in new:
        cap = new["daily_cap"]
        if type(cap) is not int or not 0 <= cap <= 10000:
            raise ValidationError("The daily limit is a whole number from 0 to 10000.")
        out["daily_cap"] = cap
    if "api_key" in new:
        key = str(new["api_key"] or "").strip()[:500]
        if key and not (key.isascii() and key.isprintable()):
            raise ValidationError("That key has characters a key can't have.")
        out["api_key"], out["key_url_secret"] = key, out.get("url", "")
    return out


# ------------------------------------------------------------------ Categories
def _folders():
    try:
        return sorted(e.name for e in os.scandir(ROOT) if e.is_dir() and not e.name.startswith(".") and not odd_name(e.name)
                      and e.name != "Archive")
    except OSError:
        return []


def categories():
    """[{"name", "short", "minis"}]: the configured ones, or every top-level folder."""
    cs = load()["categories"]
    if cs:
        return [{"name": c["name"], "short": c.get("short") or c["name"], "minis": bool(c.get("minis"))} for c in cs if c.get("name")]
    return [{"name": n, "short": n, "minis": False} for n in _folders()]


def category_names():
    return [c["name"] for c in categories()]


def category_of(path):
    top = (path or "").strip("/").split("/", 1)[0]
    return next((c for c in categories() if c["name"] == top), None)


def is_filed(path):
    """True when the file sits inside a category (not loose at the top of the library)."""
    return "/" in (path or "").strip("/") and category_of(path) is not None


def is_minis(path):
    c = category_of(path)
    return bool(c and c["minis"])


# ------------------------------------------------------------------ Read-only libraries
def protected():
    out = []
    for p in load()["protected"]:
        path = str(p.get("path", "")).strip("/")
        if not path:
            continue
        out.append({
            "path": path,
            "label": p.get("label") or path.rsplit("/", 1)[-1],
            "short": p.get("short") or p.get("label") or path.rsplit("/", 1)[-1],
            "inbox": str(p.get("inbox", "")).strip("/"),
            "projects": p.get("projects") or "",
            "catalog": bool(p.get("catalog")),
        })
    return out


def protected_for(rel):
    rel = (rel or "").strip("/")
    return next((p for p in protected() if rel == p["path"] or rel.startswith(p["path"] + "/")), None)


def projects_category(lib):
    """Category that holds projects made from a read-only library."""
    names = category_names()
    if lib.get("projects") in names:
        return lib["projects"]
    top = lib["path"].split("/", 1)[0]
    return top if top in names else next((c["name"] for c in categories() if c["minis"]), names[0] if names else top)


WHOLE_LIBRARY = {"path": "", "label": "Library", "short": "Library", "inbox": "", "projects": "", "catalog": True}


def catalog_lib():
    """The read-only library that has a catalog; else the whole library once the catalog starter turned it on."""
    lib = next((p for p in protected() if p["catalog"]), None)
    return lib or (WHOLE_LIBRARY if load().get("catalogAll") else None)


def catalog_rules_file():
    return os.path.join(DATA, "catalog.json")


def suggest_catalog(replace=False):
    """Write a first <data>/catalog.json from the folder names. Never overwrites one unless `replace`; never
    touches a file in the library. -> {"ok", "groups", "subgroups"}; {"exists": True} when there is one already."""
    if catalog is None:
        raise ValidationError("The catalog is not available on this install.")
    with _lock:
        path = catalog_rules_file()
        if os.path.exists(path) and not replace:
            return {"exists": True}
        lib = catalog_lib()
        if lib is None or not lib["path"]:      # the whole library: the categories (or the top folders) are the groups
            base, tops = ROOT, category_names()
        else:
            base, tops = os.path.join(ROOT, lib["path"]), None
        d, n_groups, n_subs = catalog.suggest(base, tops)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1, ensure_ascii=False)
        os.replace(tmp, path)
        if lib is None:
            s = json.loads(json.dumps(load()))
            s["catalogAll"] = True
            _save(s)
        return {"ok": True, "groups": n_groups, "subgroups": n_subs}


# ------------------------------------------------------------------ Filing rules
def filing_targets():
    """{name: folder or None}: where an upload can be filed. None = a category (gets its own project folder)."""
    out = {n: None for n in category_names()}
    for p in protected():
        if p["inbox"]:
            out[p["label"]] = p["path"] + "/" + p["inbox"]
    return out


FILING_MODES = ("auto", "ask")


def filing_mode():
    """"auto": sure suggestions are filed by themselves; "ask": every upload waits on Home."""
    return load().get("filing_mode") or "auto"


def filing_rules():
    with _lock:
        d = load()
        if _cache.get("rules") is None or _cache.get("rules_for") is not d:
            rules = []
            for r in d["filing"]:
                try:
                    rules.append((str(r["to"]), re.compile(str(r["match"]), re.I), str(r.get("collection") or "")))
                except (KeyError, re.error):
                    continue
            _cache.update(rules=rules, rules_for=d)
        ok = filing_targets()
        return [r for r in _cache["rules"] if r[0] in ok]


# ------------------------------------------------------------------ Agents
def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def agents():
    return [a for a in load()["agents"] if a.get("id") and a.get("hash")]


def agent_for(token):
    """The agent a token belongs to. A token that matches nothing is refused, it never falls back to the owner."""
    h = _hash(token)
    for a in agents():
        if hmac.compare_digest(a["hash"], h):
            return a
    raise ForbiddenError("This agent token is not known to the site. Add the agent again under Setup.", status=401, code="bad_token")


MODES = {
    "propose": "Changes it asks for wait on the Approvals page",
    "trusted": "Changes it is allowed to make happen at once",
}


def agent_mode(agent):
    return agent.get("mode") if agent.get("mode") in MODES else "propose"


def may(agent, perm):
    """agent None = the person using the site."""
    return agent is None or perm in (agent.get("perms") or [])


def need(agent, perm):
    if not may(agent, perm):
        raise ForbiddenError(f"{agent.get('name', 'This agent')} is not allowed to do that here (needs “{perm}”: {PERMS.get(perm, perm).lower()}).",
                             code="agent_not_allowed")


def _catalog_public():
    c = catalog_lib()
    if c is None or catalog is None:
        return None
    return dict({"path": c["path"], "label": c["label"], "short": c["short"]}, **catalog.load_definition(DATA).meta())


def configured():
    """True once anything has been set up: categories, an agent, a read-only library, filing rules or a catalog."""
    d = load()
    return bool(d["categories"] or d["agents"] or d["protected"] or d["filing"]
                or os.path.isfile(os.path.join(DATA, "catalog.json")))


def _filer_on():
    """Are new uploads filed by themselves (PRINTS_FILER=1)?"""
    try:
        from config import FILER_ON
        return bool(FILER_ON)
    except Exception:
        return False


def _slicer():
    """Is the OrcaSlicer helper set up, and answering now?"""
    try:
        from config import estimate
        if not (estimate and estimate.configured()):
            return {"configured": False, "alive": False}
        return {
            "configured": True,
            "alive": bool(estimate.available()),
            "send": bool(estimate.supports_send()),
            **({"trial": True} if SEND_DRY else {}),      # a test site: a Send only slices
        }
    except Exception:
        return {"configured": False, "alive": False}


def _printer_label():
    if not PRINTER_URL:
        return ""
    import printers
    return printers.label() or PRINTER_KIND


def presets():
    """User/agent-saved dynamic print presets from settings.json."""
    out = []
    for raw in load().get("presets") or []:
        c = profiles.clean_preset(raw)
        if c and c["id"]:
            out.append(c)
    return out


def save_preset(body, pid=None):
    """Create or update one print preset (partial updates merge onto an existing preset).
    Accessible to both people and agents with the 'lists' permission via /api/presets."""
    if not isinstance(body, dict):
        raise ValidationError("Expected a preset object.")
    with _lock:
        d = json.loads(json.dumps(load()))
        cur_list = [c for c in (profiles.clean_preset(x) for x in d.get("presets") or []) if c and c["id"]]
        want_id = str(pid or body.get("id") or "").strip().lower()
        cur = next((x for x in cur_list if x["id"] == want_id), None) if want_id else None
        if pid and cur is None:
            raise ValidationError("That preset is no longer there.")
        if cur is not None:
            merged = dict(cur)
            merged.update(body)
            # Allow clearing optional numeric fields by passing null or ""
            for pkey, *_ in profiles.OPTIONAL_NUMBERS:
                if pkey in body and body[pkey] in (None, ""):
                    merged.pop(pkey, None)
            if "notes" in body and not str(body["notes"] or "").strip():
                merged.pop("notes", None)
            if "extra" in body and isinstance(body["extra"], dict):
                ex = dict(cur.get("extra") or {})
                for k, v in body["extra"].items():
                    if v in (None, ""):
                        ex.pop(k, None)
                    else:
                        ex[k] = v
                merged["extra"] = ex
            cleaned = profiles.clean_preset(merged, existing_id=cur["id"])
        else:
            if len(cur_list) >= 40:
                raise ValidationError("Forty saved presets is the most. Remove one first.")
            cleaned = profiles.clean_preset(body, existing_id=secrets.token_hex(4))
        if not cleaned:
            raise ValidationError("Give the preset a name.")
        if cur is not None:
            cur_list = [cleaned if x["id"] == cur["id"] else x for x in cur_list]
        else:
            cur_list.append(cleaned)
        d["presets"] = cur_list
        _save(d)
    return {"preset": cleaned, "resolved": profiles.resolve(cleaned["id"], saved_presets=cur_list), "profiles": profiles.catalog(cur_list)}


def delete_preset(pid):
    """Delete one saved print preset by id."""
    want = str(pid or "").strip().lower()
    with _lock:
        d = json.loads(json.dumps(load()))
        cur_list = [c for c in (profiles.clean_preset(x) for x in d.get("presets") or []) if c and c["id"]]
        if not any(x["id"] == want for x in cur_list):
            raise ValidationError("That preset is no longer there.")
        cur_list = [x for x in cur_list if x["id"] != want]
        d["presets"] = cur_list
        _save(d)
    return {"ok": True, "profiles": profiles.catalog(cur_list)}


def site_url():
    """The address people open this site on, for the codes on spool labels; "" until it is saved."""
    return load().get("siteUrl") or ""


def public():
    """What the page gets: no token hashes."""
    return {
        "categories": categories(),
        "categories_set": bool(load()["categories"]),
        "folders": _folders(),
        "protected": protected(),
        "catalog": _catalog_public(),
        "filing": [{"to": str(r.get("to", "")), "match": str(r.get("match", "")), "collection": str(r.get("collection") or "")}
                   for r in load()["filing"]],
        "agents": [{"id": a["id"], "name": a.get("name", "Agent"), "perms": a.get("perms") or [], "made": a.get("made", ""),
                    "folders": a.get("folders") or [], "mode": agent_mode(a)} for a in agents()],
        "modes": MODES,
        "perms": PERMS,
        "version": os.environ.get("SPOOLDOG_VERSION", "dev"),
        "demo": DEMO,
        "demoReadOnly": DEMO_READONLY,
        "firstrunDismissed": bool(load().get("firstrunDismissed")),
        "printer": {"configured": bool(PRINTER_URL), "kind": PRINTER_KIND if PRINTER_URL else "",
                    "label": _printer_label(), "name": PRINTER_NAME, "camera": "own address" if CAMERA_URL else "",
                    "bed": BED},
        "slicer": _slicer(),
        "slicer_doc": SLICER_DOC_URL,
        "profiles": profiles.catalog(presets()),
        "filer": _filer_on(),
        "filing_mode": filing_mode(),
        "priorities": priorities(),
        "currency": str(load().get("currency") or ""),
        "powerPerHour": power_per_hour(),
        "siteUrl": site_url(),
        "spoolmanUrl": spoolman()["url"],
        "spoolmanTracksPrints": spoolman()["tracks"],
        "pack_videos": pack_videos(),
        "wishPage": bool(load().get("wishPage")),
        "wishPort": WISH_PORT,
        "wishUrl": WISH_URL,
        "thumbs_all": thumbs_all(),
        "dupes_fast_shape": dupes_fast_shape(),
        "filament_list": filament_list(),
        "ai": _ai_public(),
    }


def _ai_public():
    a = ai()
    key = a.pop("api_key")
    return dict(a, has_key=bool(key))


def _clean_name(s, n=60):
    return _NAME_RE.sub("", str(s or "")).strip().lstrip(".")[:n].strip()


def _rel(s):
    parts = [x for x in str(s or "").replace("\\", "/").split("/") if x and x not in (".", "..")]
    return "/".join(_clean_name(x, 80) for x in parts if _clean_name(x, 80))


def _as_list(v, what):
    """The list the Setup page (or a script) sent for one of the settings' list fields: a plain 400 when it
    is not a list, so odd bodies never reach the loops below as characters or crash them."""
    if v is None:
        return []
    if not isinstance(v, list):
        raise ValidationError(f"{what} must be a list.")
    return v


def _as_entries(v, what):
    """_as_list for the fields whose entries are objects."""
    v = _as_list(v, what)
    if not all(isinstance(x, dict) for x in v):
        raise ValidationError(f"{what} must be a list of entries.")
    return v


def update(body):
    """Change settings from the Setup page. Returns public(), plus "token" once when an agent is made."""
    out = {}
    with _lock:
        d = json.loads(json.dumps(load()))
        if "categories" in body:
            cats, seen = [], set()
            for c in _as_entries(body.get("categories"), "Categories")[:40]:
                name = _clean_name(c.get("name"))
                if not name or name.lower() in seen or "/" in name:
                    continue
                seen.add(name.lower())
                cats.append({"name": name, "short": _clean_name(c.get("short"), 16) or name, "minis": bool(c.get("minis"))})
            for c in cats:      # a new category gets its folder
                p = os.path.join(ROOT, c["name"])
                if not os.path.isdir(p):
                    try:
                        os.makedirs(p, exist_ok=True)
                        os.chmod(p, 0o777)
                    except OSError:
                        raise ValidationError(f"Could not make the folder “{c['name']}” in the library (is it read-only?).")
            d["categories"] = cats
        if "protected" in body:
            libs = []
            for p in _as_entries(body.get("protected"), "Protected folders")[:10]:
                path = _rel(p.get("path"))
                if not path:
                    continue
                if not os.path.isdir(os.path.join(ROOT, path)):
                    raise ValidationError(f"There is no folder “{path}” in the library.")
                libs.append({
                    "path": path, "label": _clean_name(p.get("label")) or path.rsplit("/", 1)[-1],
                    "short": _clean_name(p.get("short"), 16),
                    "inbox": _rel(p.get("inbox")), "projects": _clean_name(p.get("projects")),
                    "catalog": bool(p.get("catalog")),
                })
            if sum(1 for x in libs if x["catalog"]) > 1:
                raise ValidationError("Only one library can have a catalog.")
            d["protected"] = libs
        if "filing" in body:
            rules = []
            for r in _as_entries(body.get("filing"), "Filing rules")[:60]:
                to, rx = _clean_name(r.get("to")), str(r.get("match", "")).strip()[:2000]
                if not to or not rx:
                    continue
                try:
                    re.compile(rx)
                except re.error as e:
                    raise ValidationError(f"The words for “{to}” are not a valid pattern: {e}")
                rule = {"to": to, "match": rx}
                coll = str(r.get("collection") or "").strip()
                if re.fullmatch(r"[0-9a-z]{3,16}", coll):      # also add what it files to this collection
                    rule["collection"] = coll
                rules.append(rule)
            d["filing"] = rules
        if "filing_mode" in body:
            if body["filing_mode"] not in FILING_MODES:
                raise ValidationError("Filing is either “auto” (files by itself when sure) or “ask” (always asks).")
            d["filing_mode"] = body["filing_mode"]
        if isinstance(body.get("priorityNames"), dict):
            names = dict(d.get("priorityNames") or {})
            for k, v in body["priorityNames"].items():
                if k in PRIORITIES:
                    v = " ".join(str(v or "").split())[:24]
                    if v:
                        names[k] = v
                    else:
                        names.pop(k, None)      # empty: back to the default name
            d["priorityNames"] = names
        if "siteUrl" in body:
            u = str(body["siteUrl"] or "").strip().split("#")[0].rstrip("/")
            if u and not re.fullmatch(r"https?://[^\s/?]+(/[^\s?]*)?", u, re.I):
                raise ValidationError("The site's address starts with http:// or https://, like http://spooldog.local:8080")
            if len(u) > 80:
                raise ValidationError("That address is too long for a code on a label (80 characters at most).")
            d["siteUrl"] = u
        if "spoolmanUrl" in body:
            u = str(body["spoolmanUrl"] or "").strip().rstrip("/")[:300]
            if u and not re.match(r"^https?://[^\s/]+", u, re.I):
                raise ValidationError("Spoolman's address starts with http:// or https://, like http://spoolman.local:7912")
            d["spoolmanUrl"] = u
        if "spoolmanTracksPrints" in body:
            if body["spoolmanTracksPrints"] is True:
                d["spoolmanTracksPrints"] = True
            else:
                d.pop("spoolmanTracksPrints", None)
        if "currency" in body:
            d["currency"] = re.sub(r"[\x00-\x1f<>]", "", str(body["currency"] or "")).strip()[:5]
        if "powerPerHour" in body:
            v = body["powerPerHour"]
            n = costs.money(v)
            if v not in (None, "") and (n is None or str(v).strip().startswith("-")):
                raise ValidationError("Electricity per hour is a number, like 0.05, or empty.")
            if n:
                d["powerPerHour"] = n
            else:
                d.pop("powerPerHour", None)
        if "ai" in body:
            d["ai"] = _ai_update(d.get("ai") or {}, body["ai"])
        if body.get("firstrunDismissed") is True:
            d["firstrunDismissed"] = True
        if "thumbs_all" in body:
            if body["thumbs_all"] is True:
                d["thumbs_all"] = True
            else:
                d.pop("thumbs_all", None)
        if "wishPage" in body:
            if body["wishPage"] is True:
                d["wishPage"] = True
            else:
                d.pop("wishPage", None)
        if "pack_videos" in body:
            if body["pack_videos"] is True:
                d["pack_videos"] = True
            else:
                d.pop("pack_videos", None)
        if "dupes_fast_shape" in body:
            if body["dupes_fast_shape"] is False:
                d["dupes_fast_shape"] = False
            else:
                d.pop("dupes_fast_shape", None)
        if "filament_list" in body:
            if body["filament_list"] is True:
                d["filament_list"] = True
            else:
                d.pop("filament_list", None)
        if "catalogAll" in body:
            if body["catalogAll"] is True:
                d["catalogAll"] = True
            else:
                d.pop("catalogAll", None)
        if "presets" in body:
            saved, seen = [], set()
            for raw in _as_entries(body.get("presets"), "Presets")[:40]:
                c = profiles.clean_preset(raw)
                if not c:
                    continue
                if not c["id"] or c["id"] in seen:
                    c["id"] = secrets.token_hex(4)
                seen.add(c["id"])
                saved.append(c)
            d["presets"] = saved
        pr = body.get("preset")
        if isinstance(pr, dict):
            cur_list = [c for c in (profiles.clean_preset(x) for x in d.get("presets") or []) if c and c["id"]]
            pid = str(pr.get("id") or "").strip().lower()
            cur = next((x for x in cur_list if x["id"] == pid), None) if pid else None
            if pr.get("remove"):
                if cur is None:
                    raise ValidationError("That preset is no longer there.")
                cur_list = [x for x in cur_list if x["id"] != cur["id"]]
            else:
                if cur is None and len(cur_list) >= 40:
                    raise ValidationError("Forty saved presets is the most. Remove one first.")
                cleaned = profiles.clean_preset(pr, existing_id=cur["id"] if cur else secrets.token_hex(4))
                if not cleaned:
                    raise ValidationError("Give the preset a name.")
                if cur is not None:
                    cur_list = [cleaned if x["id"] == cur["id"] else x for x in cur_list]
                else:
                    cur_list.append(cleaned)
                out["preset_id"] = cleaned["id"]
            d["presets"] = cur_list
        a = body.get("agent")
        if isinstance(a, dict):
            perms = [p for p in PERMS if p in (a.get("perms") or [])]
            cur = next((x for x in d["agents"] if x.get("id") == a.get("id")), None) if a.get("id") else None
            if a.get("id") and cur is None:
                raise ValidationError("That agent is no longer there.")
            if a.get("remove"):
                d["agents"] = [x for x in d["agents"] if x is not cur]
            else:
                name = _clean_name(a.get("name"), 24) or (cur or {}).get("name") or ""
                if not name:
                    raise ValidationError("Give the agent a name. The button on a queue item reads “Ask <name>”.")
                if cur is None:
                    if len(d["agents"]) >= 8:
                        raise ValidationError("Eight agents is the most. Remove one first.")
                    cur = {"id": secrets.token_hex(3), "made": time.strftime("%Y-%m-%d")}
                    d["agents"].append(cur)
                    a = dict(a, token=True)
                cur["name"] = name
                if "perms" in a or "hash" not in cur:
                    cur["perms"] = perms
                if "folders" in a:
                    folders = []
                    for f in _as_list(a.get("folders"), "Folders")[:20]:
                        f = _rel(f)
                        if not f or f in folders:
                            continue
                        if not os.path.isdir(os.path.join(ROOT, f)):
                            raise ValidationError(f"There is no folder “{f}” in the library.")
                        folders.append(f)
                    cur["folders"] = folders
                if "mode" in a:
                    if a["mode"] not in MODES:
                        raise ValidationError("An agent's mode is “propose” or “trusted”.")
                    cur["mode"] = a["mode"]
                if a.get("token"):      # a new token replaces the old one; it is shown once and only its hash is kept
                    out["token"] = "sp_" + secrets.token_urlsafe(32)
                    cur["hash"] = _hash(out["token"])
                out["agent"] = cur["id"]
        _save(d)
    return dict(public(), **out)
