"""Files new uploads: STL/3MF/OBJ/AMF and packs (zip/7z/rar/tar/tgz) dropped in the top level of the library go to
<category>/<project>/source/<clean name>.<ext>.

Where a file goes is decided by the install's filing rules (settings.py): an ordered list of (target, regex),
first match wins. A target is a category, or the inbox folder of a read-only library, where files keep their
own name. When no rule matches the file stays put and the site offers category buttons. Every move is logged in DATA/filer.json and can be undone.
"""
import json
import os
import re
import threading
import time
import zipfile

UPLOAD_EXT = {".stl", ".3mf", ".obj", ".amf", ".zip", ".7z", ".rar", ".tar", ".tgz", ".tar.gz"}
PACK_EXT = (".zip", ".7z", ".rar", ".tar", ".tgz", ".tar.gz")
SETTLE_S = 120            # a file must be this old and unchanged before it is moved (upload finished)

_lock = threading.Lock()
_seen = {}                # path -> (size, mtime, first seen)


def _split(name):
    """(stem, lower-case extension); '.tar.gz' counts as one extension."""
    if name.lower().endswith(".tar.gz"):
        return name[:-7], ".tar.gz"
    stem, ext = os.path.splitext(name)
    return stem, ext.lower()


PACK_SUFFIX = r"[-_ ]?(model|print|other)[-_ ]files$"      # Printables: one project, up to three zips


def pack_kind(raw):
    m = re.search(PACK_SUFFIX, _split(raw)[0], flags=re.I)
    return m.group(1).lower() if m else ""


def clean_name(raw):
    n = _split(raw)[0]
    n = re.sub(PACK_SUFFIX, "", n, flags=re.I)
    n = re.sub(r"\d{8}-\d+-[0-9a-z]{4,8}$", "", n, flags=re.I)              # thingiverse-style timestamps
    n = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", n, flags=re.I)
    n = re.sub(r"\b[0-9a-f]{16,}\b", "", n, flags=re.I)                     # hashes
    n = re.sub(r"^\d{4,}[-_ ]+", "", n)                                      # leading site ids
    n = n.replace("+", " ").replace("_", " ")
    n = re.sub(r"(?<=\w)-(?=\w)", " ", n)
    n = re.sub(r"\s+", " ", n).strip(" -.")
    if n and n == n.lower():
        n = " ".join(w[:1].upper() + w[1:] for w in n.split(" "))
    n = re.sub(r'[\\/:*?"<>|]', "", n)[:80].strip()
    return n


def latinish(s):
    return bool(s) and sum(ch.isascii() for ch in s) >= 0.8 * len(s)


def title_3mf(path):
    """Title and designer from a Bambu/Orca/MakerWorld 3MF (3D/3dmodel.model metadata)."""
    try:
        with zipfile.ZipFile(path) as z:
            head = z.read("3D/3dmodel.model")[:20000].decode("utf8", "replace")
    except Exception:
        return "", ""
    meta = dict(re.findall(r'<metadata name="([^"]+)">([^<]*)</metadata>', head))
    import html
    t = html.unescape(meta.get("Title", "")).strip()
    d = html.unescape(meta.get("Designer", "")).strip()
    return t, d


def suggest(path, inner_names=(), rules=()):
    """-> {"name", "category" or None, "designer"} for an upload at the top level."""
    base = os.path.basename(path)
    title, designer = title_3mf(path) if base.lower().endswith(".3mf") else ("", "")
    name = clean_name(title) if latinish(title) else ""
    if not name:
        cn = clean_name(base)
        name = cn if latinish(cn) else ""
    text = " ".join(x for x in (title, base.replace("+", " ").replace("_", " "), name) if x)
    cat = None
    for c, rx in rules:
        if rx.search(text):
            cat = c
            break
    if cat is None and inner_names:
        inner = " ".join(os.path.basename(n).replace("_", " ") for n in list(inner_names)[:40])
        for c, rx in rules:
            if rx.search(inner):
                cat = c
                break
    return {"name": name, "category": cat, "designer": designer}


def _load(data_dir):
    p = os.path.join(data_dir, "filer.json")
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return {"log": [], "ignore": []}


def _save(data_dir, d):
    p = os.path.join(data_dir, "filer.json")
    tmp = f"{p}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def _free(path):
    if not os.path.exists(path):
        return path
    stem, ext = _split(path)
    for i in range(2, 100):
        p = f"{stem} ({i}){ext}"
        if not os.path.exists(p):
            return p
    raise ValueError("no free name")


def _mkdirs(p):
    if not os.path.isdir(p):
        os.makedirs(p, exist_ok=True)
        try:
            os.chmod(p, 0o777)
        except OSError:
            pass


def file_one(root, data_dir, rel, category, name=None, auto=False, targets=None):
    targets = targets or {}
    """Move a top-level upload into place. Returns the log entry."""
    rel = rel.strip("/")
    if "/" in rel or rel.startswith("."):
        raise ValueError("only files in the top folder can be filed")
    src = os.path.join(root, rel)
    if not os.path.isfile(src) or _split(rel)[1] not in UPLOAD_EXT:
        raise ValueError("not an upload")
    if category not in targets:
        raise ValueError("unknown category")
    ext = _split(rel)[1]
    with _lock:
        if targets[category]:      # a read-only library's inbox: the file keeps its name
            dst_dir = os.path.join(root, targets[category])
            dst = _free(os.path.join(dst_dir, rel))
            project = targets[category]
        else:
            name = (name or "").strip() or clean_name(rel) or _split(rel)[0]
            name = re.sub(r'[\\/:*?"<>|]', "", name)[:80].strip().lstrip(".") or "Upload"
            project = f"{category}/{name}"
            dst_dir = os.path.join(root, project, "source")
            kind = pack_kind(rel)       # "x-print_files.zip" joins project x as "x - print files.zip"
            dst = _free(os.path.join(dst_dir, name + (f" - {kind} files" if kind in ("print", "other") else "") + ext))
        _mkdirs(dst_dir)
        os.rename(src, dst)
        d = _load(data_dir)
        entry = {"id": f"{int(time.time()*1000):x}", "t": time.strftime("%Y-%m-%d %H:%M"), "src": rel,
                 "dst": os.path.relpath(dst, root).replace(os.sep, "/"), "project": project,
                 "category": category, "auto": auto,
                 "size": os.path.getsize(dst)}
        d["log"].append(entry)
        d["log"] = d["log"][-500:]
        _save(data_dir, d)
        return entry


def repath(data_dir, old, new):
    """A project folder was renamed: the filing log follows, so Undo still finds the file."""
    with _lock:
        d = _load(data_dir)
        hit = False
        for e in d["log"]:
            for k in ("dst", "project"):
                v = e.get(k) or ""
                if v == old or v.startswith(old + "/"):
                    e[k] = new + v[len(old):]
                    hit = True
        if hit:
            _save(data_dir, d)


def undo(root, data_dir, eid):
    with _lock:
        d = _load(data_dir)
        e = next((x for x in d["log"] if x["id"] == eid), None)
        if e is None or e.get("undone"):
            raise ValueError("nothing to undo")
        cur = os.path.join(root, e["dst"])
        back = _free(os.path.join(root, e["src"]))
        if not os.path.isfile(cur):
            raise ValueError("the filed copy has moved since")
        os.rename(cur, back)
        for sub in (os.path.dirname(cur), os.path.dirname(os.path.dirname(cur))):   # drop the empty folders it made
            try:
                if sub.startswith(root + os.sep) and os.path.relpath(sub, root).count(os.sep) >= 1:
                    os.rmdir(sub)
            except OSError:
                pass
        e["undone"] = time.strftime("%Y-%m-%d %H:%M")
        e["back"] = os.path.relpath(back, root).replace(os.sep, "/")
        d["ignore"] = (d.get("ignore", []) + [[os.path.basename(back), e.get("size")]])[-200:]
        _save(data_dir, d)
        return e


def pending(root, data_dir, inner_fn=None, rules=()):
    """Top-level uploads not filed yet, each with a suggestion."""
    d = _load(data_dir)
    ignore = {tuple(x) for x in d.get("ignore", [])}
    out = []
    for e in sorted(os.scandir(root), key=lambda e: e.name.lower()):
        if not e.is_file() or e.name.startswith(".") or _split(e.name)[1] not in UPLOAD_EXT:
            continue
        try:
            st = e.stat()
        except OSError:
            continue
        inner = ()
        if inner_fn and _split(e.name)[1] in PACK_EXT:
            try:
                inner = inner_fn(e.path)
            except Exception:
                inner = ()
        s = suggest(e.path, inner, rules)
        out.append({"path": e.name, "name": e.name, "size": st.st_size, "v": f"{int(st.st_mtime)}-{st.st_size}",
                    "mtime": st.st_mtime, "suggest": s, "ignored": (e.name, st.st_size) in ignore})
    return out


def auto_pass(root, data_dir, targets, rules, inner_fn=None, log=print):
    """File every settled upload that has a clear category and a usable name. Returns the entries made."""
    if not os.access(root, os.W_OK):
        return []
    made = []
    now = time.time()
    for p in pending(root, data_dir, inner_fn, rules):
        key = p["path"]
        prev = _seen.get(key)
        _seen[key] = (p["size"], p["mtime"], prev[2] if prev and prev[:2] == (p["size"], p["mtime"]) else now)
        if p["ignored"] or now - p["mtime"] < SETTLE_S or now - _seen[key][2] < 50:
            continue
        s = p["suggest"]
        if s["category"] not in targets or (not targets[s["category"]] and not s["name"]):
            continue
        try:
            e = file_one(root, data_dir, key, s["category"], s["name"], auto=True, targets=targets)
            log(f"filed {e['src']} -> {e['dst']}")
            made.append(e)
        except Exception as ex:
            log(f"could not file {key}: {ex}")
    return made


def recent_log(data_dir, days=7):
    d = _load(data_dir)
    cut = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - days * 86400))
    return [e for e in reversed(d["log"]) if e["t"] >= cut][:20]
