"""Your own picture for a file, folder or pack, in place of the drawn thumbnail.

The picture is a copy in <data>/ownthumbs, never beside the file, so it works for read-only libraries and inside
packs. <data>/ownthumbs.json says which path has which, and keeps the last KEEP_UNDO changes for Undo.

suffix(path) is what changes when a picture does: media.thumb_key() and every listing's "v" carry it, so neither the
server nor a browser shows an old one. A folder or pack gets one too when something under it has its own picture,
because its cover may be that file's thumbnail.
"""
import hashlib
import io
import os
import re
import secrets
import threading

from PIL import Image, ImageOps

import catalogs
import library
from config import DATA, IMAGE_EXT, MAX_PHOTO_BYTES, PHOTO_DIR, NotFound, PayloadTooLarge, ValidationError, ext_of
from names import path_fixer
from store import JsonStore

DIR = os.path.join(DATA, "ownthumbs")
STORE = JsonStore(os.path.join(DATA, "ownthumbs.json"), lambda: {"version": 1, "paths": {}, "undo": []})
KEEP_UNDO = 20
MAX_EDGE = 1280
MAX_PIXELS = 64_000_000
_FILE_RE = re.compile(r"^[0-9a-f]{16}\.webp$")      # the file may come from a restored backup
_PHOTO_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{6}(\.jpg)?$")
_STAMPED_RE = re.compile(r"\.[ou][0-9a-f]+$")
_memo = [None, {}]


def _records(doc):
    paths = doc.get("paths")
    return {p: f for p, f in paths.items() if isinstance(f, str) and _FILE_RE.match(f)} if isinstance(paths, dict) else {}


def _mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def suffixes():
    """{path: suffix} for every path with its own picture (".o…") and every folder or pack above one (".u…")."""
    with STORE.lock:
        sig = (_mtime(STORE.path), _mtime(DIR))
        if _memo[0] == sig:
            return _memo[1]
        records = {p: f for p, f in _records(STORE.load()).items() if os.path.isfile(os.path.join(DIR, f))}
        under = {}
        for p, f in sorted(records.items()):
            parts = p.split("/")
            for i in range(1, len(parts)):
                under.setdefault("/".join(parts[:i]), []).append(f"{p}:{f}")
        out = {p: ".u" + hashlib.sha1("|".join(v).encode()).hexdigest()[:12] for p, v in under.items()}
        out.update({p: ".o" + f[:-5] for p, f in records.items()})
        _memo[:] = [sig, out]
        return out


def suffix(rel):
    return suffixes().get((rel or "").strip("/"), "")


def picture(rel):
    """The file of this path's own picture, or None."""
    rel = (rel or "").strip("/")
    if not suffix(rel).startswith(".o"):
        return None
    return os.path.join(DIR, _records(STORE.load())[rel])


def mark(obj):
    """A JSON answer with own_thumb and the new "v" on every row whose picture differs. obj itself is not changed."""
    found = suffixes()
    if not found:
        return obj

    def walk(o):
        if isinstance(o, list):
            return [walk(x) for x in o]
        if not isinstance(o, dict):
            return o
        out = {k: walk(v) for k, v in o.items()}
        path = o.get("path")
        s = found.get(path) if isinstance(path, str) else None
        if s:
            if s.startswith(".o"):
                out["own_thumb"] = True
            if isinstance(o.get("v"), (str, int)):
                out["v"] = f"{o['v']}{s}"
        return out

    return walk(obj)


def current(rel, v):
    """True when a /thumb address with this v names the picture shown now, so a browser may keep it for good."""
    if not v:
        return False
    s = suffix(rel)
    return v.endswith(s) if s else not _STAMPED_RE.search(v)


def _version(rel):
    disk, inner = library.resolve(rel)
    base = str(int(os.stat(disk).st_mtime)) if inner is None and os.path.isdir(disk) else library.version_of(rel)
    return base + suffix(rel)


def _target(path):
    path = str(path or "").strip("/")
    if catalogs.is_id(path):
        raise ValidationError("A catalog has its own cover.")
    if not path or not library.path_exists(path):
        raise NotFound("That file or folder is not there any more. Reload the page.")
    return path


def _source(src):
    """The bytes of the picture named by {"file": library picture} or {"photo": print photo name}."""
    if not isinstance(src, dict):
        raise ValidationError("Choose a picture.")
    if src.get("photo"):
        name = str(src["photo"])
        if not _PHOTO_RE.match(name):
            raise NotFound("That print photo is not there any more.")
        try:
            with open(os.path.join(PHOTO_DIR, name.removesuffix(".jpg") + ".jpg"), "rb") as f:
                return f.read()
        except OSError:
            raise NotFound("That print photo is not there any more.")
    rel = str(src.get("file") or "").strip("/")
    if ext_of(rel) not in IMAGE_EXT:
        raise ValidationError("That file is not a picture (use JPG, PNG or WebP).")
    return library.read_bytes(rel)


def _store(raw):
    """Keep a copy of a picture in the data folder -> its file name."""
    if not raw:
        raise ValidationError("That picture file is empty.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise PayloadTooLarge("That picture is too big (over 25 MB).")
    try:
        im = Image.open(io.BytesIO(raw))
        im.draft("RGB", (MAX_EDGE, MAX_EDGE))       # a large JPEG is read at a fraction of its size
        if im.width * im.height > MAX_PIXELS:
            raise Image.DecompressionBombError
        im = ImageOps.exif_transpose(im).convert("RGBA")
    except Image.DecompressionBombError:
        raise ValidationError("That picture has too many pixels (over 64 megapixels). Save a smaller copy and try again.")
    except Exception:
        raise ValidationError("That file is not a picture the site can read (use JPG, PNG or WebP).")
    im.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
    os.makedirs(DIR, exist_ok=True)
    name = secrets.token_hex(8) + ".webp"
    tmp = os.path.join(DIR, f".{name}.{threading.get_ident()}.tmp")
    try:
        im.save(tmp, "WEBP", quality=90)
        os.replace(tmp, os.path.join(DIR, name))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return name


def _change(doc, path, name):
    """Give path the picture name (None: the drawn one) and remember what it had -> the undo id."""
    paths = doc["paths"] = _records(doc)
    uid = secrets.token_hex(8)
    log = doc.get("undo") if isinstance(doc.get("undo"), list) else []
    log.append({"id": uid, "path": path, "was": paths.get(path)})
    doc["undo"], dropped = log[-KEEP_UNDO:], log[:-KEEP_UNDO]
    if name:
        paths[path] = name
    else:
        paths.pop(path, None)
    used = set(paths.values()) | {e.get("was") for e in doc["undo"]}
    for old in {e.get("was") for e in dropped} - used:
        if old and _FILE_RE.match(old):
            try:
                os.remove(os.path.join(DIR, old))
            except OSError:
                pass
    return uid


def _done(path, uid):
    try:
        v = _version(path)
    except (NotFound, OSError):
        v = ""
    return {"ok": True, "v": v, "undo": uid}


def upload(path, raw):
    path = _target(path)
    name = _store(raw)
    return _done(path, STORE.mutate(lambda doc: _change(doc, path, name)))


def change(body):
    """POST /api/thumb/own with JSON: {"path", "from"}, {"path", "clear": true} or {"undo": id}."""
    if body.get("undo"):
        def back(doc):
            e = next((e for e in doc.get("undo") or [] if e.get("id") == body["undo"]), None)
            if e is None:
                raise ValidationError("That change can't be undone any more.")
            was = e.get("was")
            return e["path"], _change(doc, e["path"], was if was and _FILE_RE.match(was) else None)

        with STORE.lock:            # a refusal must not save
            doc = STORE.load()
            path, uid = back(doc)
            STORE.save(doc)
        return _done(path, uid)
    path = _target(body.get("path"))
    name = None if body.get("clear") is True else _store(_source(body.get("from")))
    return _done(path, STORE.mutate(lambda doc: _change(doc, path, name)))


def repath(old, new=None):
    """A move or rename: pictures and Undo follow (see library.repath)."""
    fix = path_fixer(old, new)
    with STORE.lock:
        doc = STORE.load()
        paths, log = _records(doc), doc.get("undo") or []
        if not any(fix(p) != p for p in list(paths) + [e.get("path", "") for e in log]):
            return
        doc["paths"] = {fix(p): f for p, f in paths.items()}
        for e in log:
            e["path"] = fix(e.get("path", ""))
        STORE.save(doc)
