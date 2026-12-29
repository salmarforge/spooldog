"""Backup and restore of what the site knows that is not in the library's files, and the file list export.

A backup is one zip a person can open:

  manifest.json   {"app": "spooldog", "format": 1, "version", "made", "made_ts", "reason", "pictures",
                   "files": [{"name", "size"}], "areas": [{"id", "label", "count"}], "left_out": [...]}
  data/<path>     the files of the data folder, under the names they have there

What goes in is decided by rule, not by a list of today's files: every JSON file in the data folder and, when
pictures are on, every small picture in it (print photos and the like). Left out, always:

  secrets         the token hashes of agents (settings.json) and any key that looks like a token, secret, password
                  or API key in any file. A restore keeps this site's agents and their tokens exactly as they are.
  notify.json     the address print messages go to, and the print being followed
  the backups     the backups folder itself, and this feature's own schedule (backup.json)
  the filing log  filer.json: the Undo list of uploads that were moved on disk. It describes the library's files as
                  they were at one moment, so bringing an old one back would offer Undo for moves that no longer fit
  caches          hidden files and folders, temp files, cache folders, old-format copies (*.v1.json)

Backups live in <data>/backups. Scheduled ones (off, daily, weekly; keep the last N) are made by backup_loop(),
a thread of the server like the index and the thumbnail warm-up. A restore checks the file, shows what it will
replace, backs up the present state first, and then replaces file by file (each one atomically, all rolled back
if one fails).

The file list (files_csv) is a CSV of every file under a folder, streamed from the index snapshot.
"""
import csv
import io
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import zipfile
import zlib

from config import DATA, IMAGE_EXT, AppError, ForbiddenError, NotFound, PayloadTooLarge, ValidationError, ext_of, log
from store import QUEUE_STORE, JsonStore, atomic_write_text

FORMAT = 1                      # raise when a backup of this version can no longer be read by an older one
APP = "spooldog"
BACKUP_DIR = os.path.join(DATA, "backups")
SCHEDULE_FILE = os.path.join(DATA, "backup.json")
EVERY = {"off": 0, "daily": 86400, "weekly": 7 * 86400}
KEEP_MIN, KEEP_MAX, KEEP_DEFAULT = 1, 60, 7

# The rule for what is backed up (relative paths in the data folder, "/" separated).
EXCLUDE_DIRS = frozenset({"backups", "cache", "thumbs", "tmp", "temp"})
# the schedule; the Undo lists of moved files; the secret address print messages go to
EXCLUDE_FILES = frozenset({"backup.json", "filer.json", "moves.json", "notify.json"})
EXCLUDE_FILE_RE = re.compile(r"(\.v\d+\.json|\.tmp|\.part)$", re.I)       # old-format copies, half-written files
SECRET_KEY_RE = re.compile(r"(token|secret|password|passwd|api[_-]?key|private[_-]?key)$", re.I)
SETTINGS_NAME = "settings.json"
# Objects whose keys are library paths, not names of settings: a folder called "Board Token" is no secret
PATH_KEYS = frozenset({"paths", "links", "packs", "fixes", "dismissed", "ignored", "asked", "uploads"})
AGENT_SECRETS = ("hash",)       # settings.json: agents[].hash is the hash of an agent's token

MAX_DEPTH = 4
MAX_JSON = 64 * 1024 * 1024
MAX_PICTURE = 32 * 1024 * 1024
MAX_ENTRIES = 20000
MAX_TOTAL = 2 * 1024 ** 3       # all files of one backup, unpacked
MAX_UPLOAD = 1024 ** 3          # an uploaded backup file
MAX_MANIFEST = 1024 * 1024
UPLOAD_TTL = 3600               # an uploaded file waits this long for its restore

_NAME_RE = re.compile(r"^spooldog-backup-\d{8}-\d{6}(-\d+)?\.zip$")
_TOKEN_RE = re.compile(r"^[0-9a-f]{16}$")
_MAGIC = ((b"\xff\xd8", (".jpg", ".jpeg")), (b"\x89PNG\r\n\x1a\n", (".png",)), (b"GIF8", (".gif",)), (b"RIFF", (".webp",)))

_lock = threading.RLock()       # one backup or restore at a time
SCHEDULE = JsonStore(SCHEDULE_FILE, lambda: {"version": 1, "every": "off", "keep": KEEP_DEFAULT, "pictures": True})


def version():
    return os.environ.get("SPOOLDOG_VERSION", "dev")


# ------------------------------------------------------------------ What belongs in a backup
def _kind(rel):
    """'json', 'picture' or None for a path in the data folder (by rule; see the module text)."""
    parts = rel.split("/")
    if len(parts) > MAX_DEPTH or any(p.startswith(".") for p in parts):
        return None
    if any(p.lower() in EXCLUDE_DIRS for p in parts[:-1]):
        return None
    name = parts[-1]
    if EXCLUDE_FILE_RE.search(name) or (len(parts) == 1 and name.lower() in EXCLUDE_FILES):
        return None
    x = ext_of(name)
    if x == ".json":
        return "json"
    if x in IMAGE_EXT:
        return "picture"
    return None


TIMELAPSES = "timelapses/"
PLATES = "nameplates/"


def data_files(pictures=True, timelapses=False):
    """[(rel, kind, size)] of the data folder's files that belong in a backup, sorted. Time-lapses (their facts
    and their pictures) only when asked for."""
    out = []
    for dirpath, dirnames, filenames in os.walk(DATA):
        rel_dir = os.path.relpath(dirpath, DATA).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        depth = rel_dir.count("/") + 1 if rel_dir else 0
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d.lower() not in EXCLUDE_DIRS
                             and depth + 1 < MAX_DEPTH and not os.path.islink(os.path.join(dirpath, d)))
        if not rel_dir and not timelapses:
            dirnames[:] = [d for d in dirnames if d != TIMELAPSES[:-1]]
        for fn in sorted(filenames):
            rel = f"{rel_dir}/{fn}".strip("/")
            kind = _kind(rel)
            if kind is None or (kind == "picture" and not pictures and not rel.startswith(TIMELAPSES)):
                continue
            full = os.path.join(dirpath, fn)
            try:
                if os.path.islink(full) or not os.path.isfile(full):
                    continue
                size = os.path.getsize(full)
            except OSError:
                continue
            if size > (MAX_JSON if kind == "json" else MAX_PICTURE):
                log(f"backup: {rel} is too big to back up, left out")
                continue
            out.append((rel, kind, size))
    return out


def scrub(obj):
    """A copy of a JSON value without anything that looks like a secret (keys ending in token, secret, …).
    The keys of an object stored under one of PATH_KEYS are library paths, not names of settings: those are all kept."""
    if isinstance(obj, dict):
        return {k: {p: scrub(x) for p, x in v.items()} if k in PATH_KEYS and isinstance(v, dict) else scrub(v)
                for k, v in obj.items() if not SECRET_KEY_RE.search(str(k))}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def _scrub_file(rel, obj):
    obj = scrub(obj)
    if rel == SETTINGS_NAME and isinstance(obj, dict) and isinstance(obj.get("agents"), list):
        obj["agents"] = [{k: v for k, v in a.items() if k not in AGENT_SECRETS} for a in obj["agents"] if isinstance(a, dict)]
    return obj


def keep_secrets(new, cur):
    """Put the secrets of what is here now (cur) back into what a backup brings (new), where both have the same
    place for them: the same keys of an object, and the entries of a list that share an "id"."""
    if isinstance(new, dict) and isinstance(cur, dict):
        for k, v in cur.items():
            if SECRET_KEY_RE.search(str(k)):
                new[k] = v
            elif k in PATH_KEYS and isinstance(v, dict) and isinstance(new.get(k), dict):
                for p in v.keys() & new[k].keys():      # library paths, whatever they end in
                    keep_secrets(new[k][p], v[p])
            elif k in new:
                keep_secrets(new[k], v)
    elif isinstance(new, list) and isinstance(cur, list):
        by_id = {c.get("id"): c for c in cur if isinstance(c, dict) and c.get("id") is not None}
        for n in new:
            if isinstance(n, dict) and n.get("id") in by_id:
                keep_secrets(n, by_id[n["id"]])
    return new


_PHOTO_NAME = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{6}\.jpg$")


def _plain_path(v):
    """True for a library path as the site writes them: relative, no "..", no hidden part, no backslash."""
    parts = str(v).split("/") if isinstance(v, str) else [""]
    return "\\" not in str(v) and all(p and p not in (".", "..") and not p.startswith(".") for p in parts)


def sanitise(rel, obj):
    """A backup is a file from outside. Before its contents are used, drop the few values that the site would
    later use as a file name on disk and that are not what the site itself would have written."""
    if rel == "queue.json" and isinstance(obj, dict):
        for it in obj.get("items") or []:
            for e in (it.get("log") or []) if isinstance(it, dict) else []:
                if isinstance(e, dict) and "photo" in e and not (isinstance(e["photo"], str) and _PHOTO_NAME.match(e["photo"])):
                    e.pop("photo")
    if rel == SETTINGS_NAME and isinstance(obj, dict):
        if isinstance(obj.get("protected"), list):
            obj["protected"] = [p for p in obj["protected"] if isinstance(p, dict) and _plain_path(p.get("path"))
                                and (not p.get("inbox") or _plain_path(p.get("inbox")))]
        if isinstance(obj.get("categories"), list):
            obj["categories"] = [c for c in obj["categories"] if isinstance(c, dict) and _plain_path(c.get("name"))
                                 and "/" not in c["name"]]
    return obj


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ What a backup holds, in a person's words
def _n(v):
    return len(v) if isinstance(v, (list, dict)) else 0


def _label(rel):
    stem = rel[:-len(".json")].replace("/", ": ").replace("_", " ").replace("-", " ").strip()
    return (stem[:1].upper() + stem[1:]) or rel


def _generic_count(d):
    if isinstance(d, list):
        return len(d)
    if isinstance(d, dict):
        inner = [len(v) for v in d.values() if isinstance(v, (list, dict))]
        return sum(inner) if inner else len(d)
    return 0


# file -> [(area id, label, count of that file's object)]; any other JSON file gets one line from its name
_AREAS = {
    "tags.json": [("tags", "Tagged files and folders", lambda d: _n(d.get("paths")))],
    "hidden.json": [("hidden", "Hidden items", lambda d: _n(d.get("paths")) + _n(d.get("collections")))],
    "collections.json": [
        ("collections", "Collections", lambda d: _n(d.get("collections"))),
        ("collection-items", "Things saved in collections",
         lambda d: sum(_n(c.get("items")) for c in d.get("collections") or [] if isinstance(c, dict))),
    ],
    "queue.json": [
        ("queue", "Queue and history items", lambda d: _n(d.get("items"))),
        ("lists", "Queue lists", lambda d: _n(d.get("lists")) or (1 if d.get("items") else 0)),
    ],
    "settings.json": [
        ("categories", "Categories", lambda d: _n(d.get("categories"))),
        ("libraries", "Read-only libraries", lambda d: _n(d.get("protected"))),
        ("filing", "Filing rules", lambda d: _n(d.get("filing"))),
    ],
    "ownthumbs.json": [("own-pictures", "Files and folders with your own picture", lambda d: _n(d.get("paths")))],
    "descriptions.json": [("descriptions", "Descriptions", lambda d: _n(d.get("paths")))],
    "versions.json": [("versions", "Links between originals and versions", lambda d: _n(d.get("links")))],
    "care.json": [("care", "Printer care reminders", lambda d: _n(d.get("tasks")))],
    "catalog.json": [("catalog-rules", "Catalog rules", lambda d: 1 if d else 0)],
    "filing.json": [("learned-filing", "Filing rules learned from you", lambda d: _n(d.get("rules")))],
    "sources.json": [("sources", "Extra library folders", lambda d: _n(d.get("sources")))],
    "scan_issues.json": [("scan-ignored", "Scan issues you ignored", lambda d: _n(d.get("ignored")))],
    "scan_state.json": [("scan-state", "Library scan pause setting", lambda d: 1)],
    "timelapse.json": [("timelapse-setup", "Time-lapse settings", lambda d: 1)],
    "aisuggest.json": [("ai-suggestions", "AI suggestions", lambda d: _n(d.get("asked")) + _n(d.get("uploads")))],
    "catalogs.json": [("catalogs", "Catalogs and packs", lambda d: _n(d.get("catalogs")) + _n(d.get("packs")))],
    "credits.json": [("credits", "Creator and licence notes", lambda d: _n(d.get("paths")) + _n(d.get("catalogs")))],
    "dupes.json": [("dupes", "Duplicate files found", lambda d: _n(d.get("groups")))],
    "filament-list.json": [("filament-list", "Filament list (downloaded copy)", lambda d: _n(d.get("items")))],
    "head_spools.json": [("head-spools", "Spools on the printer heads", _n)],
    "printer-jobs.json": [("printer-jobs", "Printer job log", lambda d: _n(d.get("jobs")))],
    "proposals.json": [("proposals", "Proposals waiting for approval", lambda d: _n(d.get("items")))],
    "wishes.json": [("wishes", "Wishes from the wish page", lambda d: _n(d.get("wishes")))],
}


def areas(names, get_json, pictures):
    """[{"id", "label", "count"}] for a set of JSON files (names; get_json(name) -> object or None) and a number
    of pictures (None = pictures are not part of it)."""
    out = []
    lapses = sum(1 for n in names if n.startswith(TIMELAPSES))
    plates = sum(1 for n in names if n.startswith(PLATES))
    names = {n for n in names if not n.startswith((TIMELAPSES, PLATES))}
    if lapses:
        out.append({"id": "timelapses", "label": "Time-lapses", "count": lapses})
    if plates:
        out.append({"id": "nameplates", "label": "Nameplates", "count": plates})
    for name, rows in _AREAS.items():
        d = get_json(name) if name in names else None
        for aid, label, fn in rows:
            try:
                out.append({"id": aid, "label": label, "count": int(fn(d)) if isinstance(d, dict) else None})
            except Exception:
                out.append({"id": aid, "label": label, "count": None})
    for name in sorted(names - set(_AREAS)):
        out.append({"id": name, "label": _label(name), "count": _generic_count(get_json(name))})
    out.append({"id": "pictures", "label": "Pictures (print photos)", "count": pictures})
    return out


def areas_now(pictures=True):
    files = data_files(pictures=True, timelapses=True)
    names = [rel for rel, kind, _s in files if kind == "json"]
    pics = sum(1 for r, kind, _s in files if kind == "picture" and not r.startswith(TIMELAPSES))
    return areas(names, lambda n: _read_json(os.path.join(DATA, n)), pics if pictures else None)


# ------------------------------------------------------------------ Schedule (Setup)
def schedule():
    d = SCHEDULE.load()
    every = d.get("every") if d.get("every") in EVERY else "off"
    try:
        keep = max(KEEP_MIN, min(int(d.get("keep", KEEP_DEFAULT)), KEEP_MAX))
    except (TypeError, ValueError):
        keep = KEEP_DEFAULT
    return {"every": every, "keep": keep, "pictures": d.get("pictures", True) is not False,
            "timelapses": d.get("timelapses") is True}


def set_schedule(body):
    cur = schedule()
    if "every" in body:
        if body["every"] not in EVERY:
            raise ValidationError("Choose off, daily or weekly.")
        cur["every"] = body["every"]
    if "keep" in body:
        try:
            keep = int(body["keep"])
        except (TypeError, ValueError):
            raise ValidationError("How many backups to keep must be a number.")
        if not KEEP_MIN <= keep <= KEEP_MAX:
            raise ValidationError(f"Keep between {KEEP_MIN} and {KEEP_MAX} backups.")
        cur["keep"] = keep
    if "pictures" in body:
        cur["pictures"] = bool(body["pictures"])
    if "timelapses" in body:
        cur["timelapses"] = bool(body["timelapses"])
    SCHEDULE.save(dict(cur, version=1))
    if "keep" in body:
        with _lock:
            prune(cur["keep"])
    return status()


# ------------------------------------------------------------------ Making a backup
def _free_name(ts):
    base = "spooldog-backup-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(ts))
    name, i = base + ".zip", 1
    while os.path.exists(os.path.join(BACKUP_DIR, name)):
        i += 1
        name = f"{base}-{i}.zip"
    return name


def create(reason="manual", pictures=None, timelapses=None, protect=()):
    """Write one backup into the backups folder and drop the oldest beyond "keep" (never one named in protect).
    -> its entry (see list_backups)."""
    with _lock:
        sch = schedule()
        pictures = sch["pictures"] if pictures is None else bool(pictures)
        timelapses = sch["timelapses"] if timelapses is None else bool(timelapses)
        os.makedirs(BACKUP_DIR, exist_ok=True)
        ts = time.time()
        name = _free_name(ts)
        dst = os.path.join(BACKUP_DIR, name)
        tmp = os.path.join(BACKUP_DIR, f".{name}.{os.getpid()}.{threading.get_ident()}.tmp")
        listed, objs, pics, total = [], {}, 0, 0
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                for rel, kind, size in data_files(pictures, timelapses):
                    full = os.path.join(DATA, rel)
                    if total + size > MAX_TOTAL or len(listed) >= MAX_ENTRIES - 1:
                        log(f"backup: too much to back up, stopped before {rel}")
                        break
                    if kind == "json":
                        obj = _read_json(full)
                        if not isinstance(obj, (dict, list)):
                            log(f"backup: {rel} is not readable JSON, left out")
                            continue
                        obj = _scrub_file(rel, obj)
                        raw = json.dumps(obj, indent=1, ensure_ascii=False).encode("utf-8")
                        z.writestr("data/" + rel, raw)
                        objs[rel] = obj
                        size = len(raw)
                    else:
                        try:
                            z.write(full, "data/" + rel, compress_type=zipfile.ZIP_STORED)
                        except OSError:
                            continue
                        pics += not rel.startswith(TIMELAPSES)
                    total += size
                    listed.append({"name": rel, "size": size})
                manifest = {
                    "app": APP, "format": FORMAT, "version": version(),
                    "made": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)), "made_ts": int(ts),
                    "reason": reason, "pictures": pictures, "files": listed,
                    "areas": areas(objs, objs.get, pics if pictures else None),
                    "left_out": ["Agent tokens (a restore keeps this site's agents as they are)", "The backup schedule",
                                 "The address print messages go to",
                                 "The library's own files", "Thumbnails and other caches"],
                }
                z.writestr("manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False))
            with open(tmp, "rb") as f:
                os.fsync(f.fileno())
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        log(f"backup: {name} ({reason}, {len(listed)} files)")
        prune(sch["keep"], keep_names=(name, *protect))
        return _entry(name)


def _manifest_of(path):
    """A backup file's manifest, checked: ours, and of a format this version reads."""
    try:
        if os.path.getsize(path) > MAX_UPLOAD:
            raise PayloadTooLarge("That backup file is too big to read here (over 1 GB).")
        with zipfile.ZipFile(path) as z:
            try:
                info = z.getinfo("manifest.json")
            except KeyError:
                raise ValidationError("That file is not a Spooldog backup (it has no manifest).")
            if info.file_size > MAX_MANIFEST:
                raise ValidationError("That file is not a Spooldog backup.")
            with z.open(info) as f:
                m = json.loads(f.read(MAX_MANIFEST + 1).decode("utf-8"))
    except AppError:
        raise
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error):
        raise ValidationError("That file is not a Spooldog backup, or it is damaged.")
    if not isinstance(m, dict) or m.get("app") != APP or isinstance(m.get("format"), bool) or not isinstance(m.get("format"), int):
        raise ValidationError("That file is not a Spooldog backup.")
    if m["format"] > FORMAT:
        raise ValidationError(f"This backup was made by a newer Spooldog ({str(m.get('version', '?'))[:40]}). "
                              "Update Spooldog first, then restore it.", code="backup_too_new")
    if m["format"] < 1:
        raise ValidationError("That file is not a Spooldog backup.")
    return m


def _made_ts(manifest):
    """When a backup was made, in Unix seconds, which the page shows in its own zone; None when it doesn't say."""
    ts = manifest.get("made_ts")
    return ts if isinstance(ts, int) else None


_entries = {}       # name -> ((mtime_ns, size), entry): manifests are read once per file


def _entry(name):
    path = os.path.join(BACKUP_DIR, name)
    st = os.stat(path)
    sig = (st.st_mtime_ns, st.st_size)
    hit = _entries.get(name)
    if hit and hit[0] == sig:
        return dict(hit[1])
    e = {"name": name, "size": st.st_size, "made_ts": int(st.st_mtime), "made": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
         "reason": "", "version": "", "pictures": False, "ok": True, "written_ns": st.st_mtime_ns}
    try:
        m = _manifest_of(path)
        e.update(made=str(m.get("made") or e["made"])[:19], reason=str(m.get("reason", ""))[:20],
                 version=str(m.get("version", ""))[:40], pictures=bool(m.get("pictures")))
        if isinstance(m.get("made_ts"), int):
            e["made_ts"] = m["made_ts"]
    except AppError as err:
        e.update(ok=False, error=str(err))
    _entries[name] = (sig, e)
    return dict(e)


def list_backups():
    """Newest first: [{"name", "size", "made", "made_ts", "reason", "version", "pictures", "ok"}]."""
    try:
        names = [n for n in os.listdir(BACKUP_DIR) if _NAME_RE.match(n)]
    except OSError:
        return []
    out = []
    for n in names:
        try:
            out.append(_entry(n))
        except OSError:
            continue
    for gone in set(_entries) - set(names):
        _entries.pop(gone, None)
    return sorted(out, key=lambda e: (e["made_ts"], e["written_ns"], e["name"]), reverse=True)     # two in one second: by when written


def prune(keep, keep_names=()):
    """Remove the oldest backups beyond the newest `keep` (the one just made, and one being restored, always stay)."""
    for e in list_backups()[max(KEEP_MIN, int(keep)):]:
        if e["name"] in keep_names:
            continue
        try:
            os.remove(os.path.join(BACKUP_DIR, e["name"]))
            log(f"backup: removed old {e['name']}")
        except OSError:
            pass


def backup_path(name):
    """The file of one backup in the backups folder, by its exact name."""
    name = str(name or "")
    if not _NAME_RE.match(name):
        raise NotFound("No such backup.")
    p = os.path.join(BACKUP_DIR, name)
    if not os.path.isfile(p) or os.path.islink(p):
        raise NotFound("That backup is no longer there.")
    return p


def status():
    """What Setup shows: the schedule, the backups there are, and when the next scheduled one is due."""
    sch, lst = schedule(), list_backups()
    nxt = None
    if EVERY[sch["every"]]:
        last = next((e["made_ts"] for e in lst if e["reason"] != "before-restore"), None)
        nxt = int(time.time()) if last is None else last + EVERY[sch["every"]]
    return {"schedule": sch, "backups": lst, "next_ts": nxt, "keep_range": [KEEP_MIN, KEEP_MAX]}


def tick(now=None):
    """Make the scheduled backup when it is due. -> the new backup's entry, or None."""
    sch = schedule()
    span = EVERY[sch["every"]]
    if not span:
        return None
    now = time.time() if now is None else now
    last = next((e["made_ts"] for e in list_backups() if e["reason"] != "before-restore"), None)
    if last is not None and now - last < span - 300:
        return None
    return create("scheduled")


def backup_loop():
    """Server thread: scheduled backups and clearing uploads nobody restored."""
    time.sleep(90)
    while True:
        try:
            tick()
            _sweep_uploads()
        except Exception:
            traceback.print_exc()
        time.sleep(900)


# ------------------------------------------------------------------ Checking a backup file
def _safe_rel(name):
    """The data-folder path of a zip entry 'data/<path>', or a refusal. Nothing may point outside the data folder."""
    bad = ValidationError("That file is not a Spooldog backup: it holds a file that does not belong in one "
                          f"({name[:80]!r}).", code="backup_unexpected_entry")
    if not name.startswith("data/") or "\\" in name or "\x00" in name or ":" in name or len(name) > 300:
        raise bad
    rel = name[len("data/"):]
    parts = rel.split("/")
    if (not rel or len(parts) > MAX_DEPTH or any(p in ("", ".", "..") or p.startswith(".") or p != p.strip() for p in parts)
            or any(ord(c) < 32 for c in rel)):
        raise bad
    if any(p.lower() in EXCLUDE_DIRS for p in parts[:-1]) or ext_of(parts[-1]) not in IMAGE_EXT | {".json"}:
        raise bad
    return rel


def inspect(path):
    """Check a backup file without unpacking it to disk. -> (manifest, [(ZipInfo, rel, kind)]).

    Refused: not a zip, no or a foreign manifest, a newer format, encrypted or linked entries, an entry outside
    data/, with an unsafe path or an unexpected type, a duplicate, too many or too big entries, and JSON that does
    not parse. Files this version leaves out of a backup anyway (the schedule, old-format copies) are skipped."""
    m = _manifest_of(path)
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        raise ValidationError("That file is not a Spooldog backup, or it is damaged.")
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValidationError("That backup holds too many files to restore here.")
        seen, out, total = set(), [], 0
        for info in infos:
            name = info.filename
            if name == "manifest.json":
                if name in seen:
                    raise ValidationError("That file is not a Spooldog backup (it has two manifests).")
                seen.add(name)
                continue
            if info.is_dir():
                if not (name == "data/" or _safe_dir(name)):
                    raise ValidationError("That file is not a Spooldog backup: it holds a folder that does not belong in one.",
                                          code="backup_unexpected_entry")
                continue
            if info.flag_bits & 0x1:
                raise ValidationError("That backup is password-protected. Spooldog backups are not; this file was changed.")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValidationError("That file is not a Spooldog backup: it holds a link.", code="backup_unexpected_entry")
            rel = _safe_rel(name)
            if rel.lower() in seen:
                raise ValidationError("That file is not a Spooldog backup: it holds the same file twice.", code="backup_unexpected_entry")
            seen.add(rel.lower())
            kind = _kind(rel)
            if kind is None:        # ours to leave out (the schedule, old-format copies)
                continue
            cap = MAX_JSON if kind == "json" else MAX_PICTURE
            total += info.file_size
            if info.file_size > cap or total > MAX_TOTAL:
                raise PayloadTooLarge("That backup holds more than Spooldog restores (a file in it is too big).")
            out.append((info, rel, kind))
        try:
            for info, rel, kind in out:
                if kind == "json":
                    obj = json.loads(_read_entry(z, info, MAX_JSON).decode("utf-8"))
                    if not isinstance(obj, (dict, list)):
                        raise ValueError(rel)
        except AppError:
            raise
        except (ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, zlib.error):
            raise ValidationError("That backup is damaged: a file in it cannot be read.")
    return m, out


def _safe_dir(name):
    try:
        parts = name.rstrip("/").split("/")
        return parts[0] == "data" and len(parts) <= MAX_DEPTH and all(p not in ("", ".", "..") and not p.startswith(".") for p in parts) \
            and "\\" not in name and ":" not in name
    except Exception:
        return False


def _read_entry(z, info, cap):
    """An entry's bytes, never more than cap (the size a zip declares is not trusted)."""
    with z.open(info) as f:
        raw = f.read(cap + 1)
    if len(raw) > cap:
        raise PayloadTooLarge("That backup holds more than Spooldog restores (a file in it is too big).")
    return raw


def _zip_areas(path, entries, manifest):
    names = [rel for _i, rel, kind in entries if kind == "json"]
    by = {rel: info for info, rel, kind in entries if kind == "json"}
    pics = sum(1 for _i, r, kind in entries if kind == "picture" and not r.startswith(TIMELAPSES))
    with zipfile.ZipFile(path) as z:
        def get(name):
            try:
                return json.loads(_read_entry(z, by[name], MAX_JSON).decode("utf-8"))
            except Exception:
                return None
        return areas(names, get, pics if (manifest.get("pictures") or pics) else None)


# ------------------------------------------------------------------ Uploads waiting for their restore
def _upload_path(token):
    if not _TOKEN_RE.match(str(token or "")):
        raise NotFound("That upload is no longer there. Choose the backup file again.")
    return os.path.join(BACKUP_DIR, f".upload-{token}.zip")


def _sweep_uploads():
    try:
        names = os.listdir(BACKUP_DIR)
    except OSError:
        return
    now = time.time()
    for n in names:
        p = os.path.join(BACKUP_DIR, n)
        try:
            if n.startswith(".") and (n.endswith(".zip") or n.endswith(".tmp")) and now - os.stat(p).st_mtime > UPLOAD_TTL:
                os.remove(p)
        except OSError:
            pass
    try:
        for n in os.listdir(DATA):
            p = os.path.join(DATA, n)
            if n.startswith(".restore-") and now - os.stat(p).st_mtime > UPLOAD_TTL:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def receive(rfile, n):
    """Keep an uploaded backup file for a restore. -> its token. The file is checked by preview()."""
    if n <= 0:
        raise ValidationError("Choose a backup file first.")
    if n > MAX_UPLOAD:
        raise PayloadTooLarge("That backup file is too big to read here (over 1 GB).")
    os.makedirs(BACKUP_DIR, exist_ok=True)
    _sweep_uploads()
    token = secrets.token_hex(8)
    path = _upload_path(token)
    left = n
    try:
        with open(path, "wb") as f:
            while left > 0:
                chunk = rfile.read(min(left, 1 << 20))
                if not chunk:
                    raise ValidationError("The upload ended before all of the file arrived.")
                f.write(chunk)
                left -= len(chunk)
    except BaseException:
        _remove(path)
        raise
    return token


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _source(body):
    """The backup file a preview or restore is about: an upload's token, or the name of one in the backups folder."""
    if body.get("token"):
        p = _upload_path(body["token"])
        if not os.path.isfile(p):
            raise NotFound("That upload is no longer there. Choose the backup file again.")
        return p
    return backup_path(body.get("name"))


def preview(body):
    """What a restore of this backup would replace: per area, how many there are now and in the backup."""
    path = _source(body)
    try:
        manifest, entries = inspect(path)
    except AppError:
        if body.get("token"):
            _remove(path)
        raise
    now = {a["id"]: a for a in areas_now()}
    then = _zip_areas(path, entries, manifest)
    rows, seen = [], set()
    for a in then:
        seen.add(a["id"])
        rows.append({"id": a["id"], "label": a["label"], "now": (now.get(a["id"]) or {}).get("count"), "backup": a["count"]})
    for a in now.values():
        if a["id"] not in seen:
            rows.append({"id": a["id"], "label": a["label"], "now": a["count"], "backup": None})
    rows = [r for r in rows if r["now"] is not None or r["backup"] is not None]
    cur_agents = _agents_now()
    was = _zip_agent_names(path, entries)
    missing = [n for i, n in was if i not in {a.get("id") for a in cur_agents}]
    notes = ["Before anything is replaced, a backup of how things are now is made, so a restore can be taken back."]
    if not manifest.get("pictures") and not any(k == "picture" for _i, _r, k in entries):
        notes.append("This backup was made without pictures. The print photos here now stay as they are.")
    else:
        notes.append("Pictures in the backup are put back. Pictures here now that are not in it stay.")
    if "timelapses" in now:
        notes.append("Time-lapses here now stay, also those that are not in the backup.")
    notes.append("Agents and their tokens are never in a backup: the agents this site has now stay exactly as they are.")
    if missing:
        notes.append("When this backup was made there " + ("was an agent" if len(missing) == 1 else "were agents")
                     + " that this site does not have now (" + ", ".join(missing[:8]) + "). Add again under Agents if you need "
                     + ("it." if len(missing) == 1 else "them."))
    notes.append("Your library's files are not touched.")
    return {
        "source": {"token": body["token"]} if body.get("token") else {"name": os.path.basename(path)},
        "made": str(manifest.get("made", ""))[:19], "made_ts": _made_ts(manifest), "version": str(manifest.get("version", ""))[:40],
        "reason": str(manifest.get("reason", ""))[:20], "format": manifest["format"],
        "size": os.path.getsize(path), "areas": rows, "notes": notes,
    }


def _agents_now():
    d = _read_json(os.path.join(DATA, SETTINGS_NAME))
    return [a for a in (d or {}).get("agents", []) if isinstance(a, dict)] if isinstance(d, dict) else []


def _zip_agent_names(path, entries):
    info = next((i for i, rel, _k in entries if rel == SETTINGS_NAME), None)
    if info is None:
        return []
    try:
        with zipfile.ZipFile(path) as z:
            d = json.loads(_read_entry(z, info, MAX_JSON).decode("utf-8"))
        return [(a.get("id"), str(a.get("name", "Agent"))[:24]) for a in d.get("agents", []) if isinstance(a, dict)]
    except Exception:
        return []


# ------------------------------------------------------------------ Restore
def _stores():
    """Every JsonStore the running site holds (in any module), so a restore can lock them and drop their caches."""
    out, seen = [], set()
    for mod in list(sys.modules.values()):
        try:
            vals = list(vars(mod).values())
        except TypeError:
            continue
        for v in vals:
            if isinstance(v, JsonStore) and id(v) not in seen:
                seen.add(id(v))
                out.append(v)
    return sorted(out, key=lambda s: s.path)


def _other_locks():
    """Locks of the modules that keep their own JSON file and cache (settings.py, sources.py)."""
    out = []
    for name in ("settings", "sources"):
        mod = sys.modules.get(name)
        lk = getattr(mod, "_lock", None)
        if lk is not None and hasattr(lk, "acquire"):
            out.append(lk)
    return out


def forget_caches():
    """Make every in-memory copy of the data folder's files stale, so the next read comes from disk."""
    for st in _stores():
        with st.lock:
            st._sig = None
            st._cache = None
    s = sys.modules.get("settings")
    if s is not None and isinstance(getattr(s, "_cache", None), dict):
        s._cache.update(mtime=None, data=None, rules=None)
    t = sys.modules.get("tags")
    if t is not None and isinstance(getattr(t, "_ov", None), list):
        with t._ov_lock:
            t._ov[:] = [None, None, None]
    for name in ("sources", "scanner"):     # the extra library folders; the scan's pause and ignored issues
        mod = sys.modules.get(name)
        if mod is not None:
            mod.reload()
    lib = sys.modules.get("library")
    if lib is not None:
        try:
            lib.INDEX_WAKE.set()        # catalog rules, categories and orphaned tags are worked out by the index
        except Exception:
            pass


def _check_picture(rel, head):
    x = ext_of(rel)
    if not any(head.startswith(magic) and x in exts for magic, exts in _MAGIC):
        raise ValidationError(f"That backup is damaged: {rel.rsplit('/', 1)[-1][:60]} is not a picture.")


def _stage(path, entries, stage):
    """Unpack the checked entries into a folder beside the data (same disk), secrets of this site put back."""
    new = os.path.join(stage, "new")
    staged = []
    with zipfile.ZipFile(path) as z:
        for info, rel, kind in entries:
            dst = os.path.join(new, *rel.split("/"))
            if not os.path.realpath(dst).startswith(os.path.realpath(new) + os.sep):
                raise ValidationError("That file is not a Spooldog backup.")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if kind == "json":
                obj = sanitise(rel, _scrub_file(rel, json.loads(_read_entry(z, info, MAX_JSON).decode("utf-8"))))
                cur = _read_json(os.path.join(DATA, *rel.split("/")))
                if rel == SETTINGS_NAME and isinstance(obj, dict):
                    if isinstance(cur, dict):
                        if isinstance(cur.get("ai"), dict):     # its key stays, for the address it was entered for
                            obj.setdefault("ai", {})
                        keep_secrets(obj, {k: v for k, v in cur.items() if k != "agents"})
                    obj["agents"] = _agents_now()           # who may do what never changes through a restore
                elif cur is not None:
                    keep_secrets(obj, cur)
                atomic_write_text(dst, json.dumps(obj, indent=1, ensure_ascii=False))
            else:
                left, first = MAX_PICTURE, True
                with z.open(info) as src, open(dst, "wb") as out:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        if first:
                            _check_picture(rel, chunk[:16])
                            first = False
                        left -= len(chunk)
                        if left < 0:
                            raise PayloadTooLarge("That backup holds more than Spooldog restores (a file in it is too big).")
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if first:
                    raise ValidationError(f"That backup is damaged: {rel.rsplit('/', 1)[-1][:60]} is empty.")
            staged.append((rel, kind))
    return staged


def _swap(stage, staged):
    """Put the staged files in place, each with one atomic rename; JSON files the backup does not have go away.
    The files replaced are kept in the stage folder until all is done, and put back if anything fails."""
    new, old = os.path.join(stage, "new"), os.path.join(stage, "old")
    in_backup = {rel for rel, _k in staged}
    agents = _agents_now()
    done = []       # (rel, had a file before)
    try:
        for rel, _kind in staged:
            dst = os.path.join(DATA, *rel.split("/"))
            had = os.path.isfile(dst)
            if had:
                keep = os.path.join(old, *rel.split("/"))
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.copy2(dst, keep)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            done.append((rel, had))
            os.replace(os.path.join(new, *rel.split("/")), dst)
        for rel, kind, _size in data_files(pictures=False):
            if kind != "json" or rel in in_backup:
                continue
            dst = os.path.join(DATA, *rel.split("/"))
            keep = os.path.join(old, *rel.split("/"))
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            shutil.copy2(dst, keep)
            done.append((rel, True))
            if rel == SETTINGS_NAME and agents:     # a backup without settings: back to plain defaults, agents stay
                atomic_write_text(dst, json.dumps({"agents": agents}, indent=1, ensure_ascii=False))
            else:
                os.remove(dst)
    except BaseException:
        for rel, had in reversed(done):
            dst = os.path.join(DATA, *rel.split("/"))
            try:
                if had:
                    os.replace(os.path.join(old, *rel.split("/")), dst)
                elif os.path.exists(dst):
                    os.remove(dst)
            except OSError:
                traceback.print_exc()
        raise


def restore(body):
    """Replace what the site knows with a backup's contents. The present state is backed up first.
    -> {"ok", "before": name of that backup, "made", "areas": what there is now}."""
    with _lock:
        path = _source(body)
        try:
            manifest, entries = inspect(path)
        except AppError:
            if body.get("token"):
                _remove(path)
            raise
        # what this backup writes over must be in the one that takes it back, whatever the schedule leaves out
        lapses = any(rel.startswith(TIMELAPSES) for _i, rel, _k in entries)
        pictures = any(kind == "picture" and not rel.startswith(TIMELAPSES) for _i, rel, kind in entries)
        before = create("before-restore", pictures or None, lapses or None, protect=(os.path.basename(path),))
        stage = os.path.join(DATA, f".restore-{secrets.token_hex(6)}")
        held = []
        try:
            try:
                staged = _stage(path, entries, stage)
            except (ValidationError, PayloadTooLarge, zipfile.BadZipFile, ValueError, EOFError, RuntimeError, zlib.error) as e:
                if body.get("token"):           # this file can never be restored: do not keep it
                    _remove(path)
                if isinstance(e, AppError):
                    raise
                raise ValidationError("That backup is damaged: a file in it cannot be read. Nothing was changed.")
            for lk in [s.lock for s in _stores()] + _other_locks():
                if not lk.acquire(timeout=10):
                    raise AppError("The site is busy saving something. Try the restore again in a moment.", status=503, code="busy")
                held.append(lk)
            try:
                _swap(stage, staged)
            finally:
                # caches are dropped while the stores are still locked: nobody saves an old copy over the new files
                forget_caches()
        finally:
            for lk in reversed(held):
                lk.release()
            shutil.rmtree(stage, ignore_errors=True)
        if body.get("token"):
            _remove(path)
        log(f"backup: restored {os.path.basename(path)} (made {manifest.get('made')}); state before it is in {before['name']}")
        return {"ok": True, "before": before["name"], "made": str(manifest.get("made", ""))[:19],
                "made_ts": _made_ts(manifest), "areas": areas_now(),
                "backups": list_backups()}


# ------------------------------------------------------------------ File list (CSV)
CSV_HEADER = ("path", "name", "kind", "format", "size (bytes)", "modified", "tags", "catalog", "licence", "printed")
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def csv_catalog_of(path, snap):
    """The catalog a file is in, for the file list's "catalog" column: its name, or "" for a file in none. A file
    is in one catalog at most; a pack that is a catalog names itself and the files inside it."""
    import catalogs
    try:
        return catalogs.name_of(path)
    except Exception:
        return ""


def csv_licence_of(path, snap):
    """The licence a file carries, for the file list's "licence" column: its own, its catalog's or its folder's,
    or what the file itself says when nobody has set one."""
    import credits
    try:
        return (credits.resolve(path).get("licence") or {}).get("label", "")
    except Exception:
        return ""


def csv_cell(v):
    """One value, safe in a spreadsheet: text that would be read as a formula gets a leading apostrophe."""
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        return v
    s = str(v).replace("\x00", "")
    return "'" + s if s.startswith(_FORMULA) else s


def printed_counts():
    """{library path: copies printed} from the queue and its history (a job counts for its file and its original)."""
    out = {}
    for it in QUEUE_STORE.load().get("items", []):
        try:
            copies = int(it.get("copies", 1))
            n = copies if it.get("status") == "printed" else min(int(it.get("copies_done", 0)), copies)
        except (TypeError, ValueError):
            continue
        if n <= 0:
            continue
        for p in {it.get("path"), it.get("source")} - {None, ""}:
            out[p] = out.get(p, 0) + n
    return out


def files_csv(path="", show_hidden=False):
    """(file name, chunks): a CSV of every file under a folder of the library ("" = everything), from the index.

    Chunks are bytes of a few hundred rows each, so a big library is never held as one string and the disk is not
    walked. A file inside a pack has no size of its own in the index: its size is left empty and its date is the
    pack's."""
    import tags
    from library import get_index, resolve
    path = "/".join(p for p in str(path or "").replace("\\", "/").split("/") if p not in ("", "."))
    snap = get_index()
    if not snap.built:
        raise AppError("The library is still being read. Try again in a moment.", status=503, code="indexing")
    if path:
        disk, inner = resolve(path)             # refuses anything outside the library
        if inner is None and not os.path.isdir(disk):
            raise ValidationError("Choose a folder to list.")
    ov = tags.overlay(snap)
    printed = printed_counts()
    prefix = path + "/"
    base = re.sub(r"[^A-Za-z0-9 _-]+", "", path.rsplit("/", 1)[-1]).strip() if path else ""
    fname = f"file-list-{base}.csv" if base else "file-list.csv"

    def rows():
        for kind, p, name, _nl, _hay, v, _own in snap.entries:
            if kind == "folder" or (path and not p.startswith(prefix)):
                continue
            if not show_hidden and ov.is_hidden(p):
                continue
            inside = kind != "archive" and _in_pack(p)
            size, mod = "", ""
            mt, _, sz = (v or "").partition("-")
            if mt.isdigit():
                mod = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(mt)))
            if sz.isdigit() and not inside:
                size = int(sz)
            fmt = ext_of(name)[1:].upper()
            yield (p, name, "pack" if kind == "archive" else kind, fmt, size, mod,
                   ", ".join(ov.tags.get(p) or ()), csv_catalog_of(p, snap), csv_licence_of(p, snap), printed.get(p, 0))

    def chunks():
        buf = io.StringIO()
        w = csv.writer(buf)
        buf.write("﻿")                     # the mark lets spreadsheet apps read it as UTF-8
        w.writerow(CSV_HEADER)
        n = 0
        for r in rows():
            w.writerow([csv_cell(x) for x in r])
            n += 1
            if n % 500 == 0:
                yield buf.getvalue().encode("utf-8")
                buf.seek(0)
                buf.truncate()
        if buf.tell():
            yield buf.getvalue().encode("utf-8")

    return fname, chunks()


_PACK_IN_PATH = re.compile(r"\.(zip|7z|rar|tar|tgz|tar\.gz)/", re.I)


def _in_pack(p):
    return bool(_PACK_IN_PATH.search(p))


# ------------------------------------------------------------------ HTTP (called from server.py's routes)
def send_stream(handler, chunks, ctype, headers):
    """Send a body of unknown length piece by piece (chunked), with the site's usual headers."""
    old = handler.request_version == "HTTP/1.0"
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Cache-Control", "no-store")
    for k, v in headers.items():
        handler.send_header(k, v)
    if old:
        handler.close_connection = True
    else:
        handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    if handler.command == "HEAD":
        return
    try:
        for c in chunks:
            if c:
                handler.wfile.write(c if old else b"%x\r\n%s\r\n" % (len(c), c))
        if not old:
            handler.wfile.write(b"0\r\n\r\n")
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        handler.close_connection = True
    except Exception:           # the headers are out: all that is left is to cut the answer short
        traceback.print_exc()
        handler.close_connection = True


def _no_agents(handler):
    if handler.agent() is not None:
        raise ForbiddenError("Setup is changed by a person on the site, not by an agent.", code="agent_not_allowed")


def handle_get(handler, path, q, security_headers, heavy):
    """GET /api/files.csv, /api/backup, /api/backup/file. -> True when the path was one of these."""
    if path == "/api/files.csv":
        heavy()
        fname, chunks = files_csv(q("path"), q("hidden") == "1")
        send_stream(handler, chunks, "text/csv; charset=utf-8", dict(
            security_headers, **{"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(fname)}))
        return True
    if path == "/api/backup":
        _no_agents(handler)
        handler.send_json(status())
        return True
    if path == "/api/backup/file":
        _no_agents(handler)
        p = backup_path(q("name"))
        handler.send_file(p, "application/zip", {"Content-Disposition": f"attachment; filename={os.path.basename(p)}"})
        return True
    return False


def handle_post(handler, path, heavy):
    """POST /api/backup (schedule), /api/backup/now, /preview (an upload, or {"name"}), /restore, /delete.
    -> True when the path was one of these. Agents never get here: server.allow() refuses them first."""
    _no_agents(handler)
    if path == "/api/backup":
        handler.send_json(set_schedule(handler.body_json()))
    elif path == "/api/backup/now":
        heavy()
        body = handler.body_json()          # what is ticked on the page, saved or not
        made = create("manual", body.get("pictures"), body.get("timelapses"))
        handler.send_json(dict(status(), made=made))
    elif path == "/api/backup/preview":
        heavy()
        ctype = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype == "application/json":
            body = handler.body_json()
        else:
            n = handler._content_length(MAX_UPLOAD)
            body = {"token": receive(handler.rfile, n)}
        handler.send_json(preview(body))
    elif path == "/api/backup/restore":
        heavy()
        handler.send_json(restore(handler.body_json()))
    elif path == "/api/backup/delete":
        p = backup_path(handler.body_json().get("name"))
        with _lock:
            _remove(p)
        handler.send_json(status())
    else:
        return False
    return True
