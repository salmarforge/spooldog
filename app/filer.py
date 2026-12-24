"""Files new uploads: STL/3MF/OBJ/AMF and packs (zip/7z/rar/tar/tgz) dropped in the top level of the library go to
<category>/<project>/source/<clean name>.<ext>.

Where a file goes is decided by the suggesters in SUGGESTERS, tried in order, first answer wins: the install's
word rules (settings.py, an ordered list of (target, regex)), then the rules learned from the user's own choices
(DATA/filing.json: "files with these words in the name go here", saved from the offer on the home page), then the
library itself (an upload named like files already in a project joins that project). A target is a category, or the
inbox folder of a read-only library, where files keep their own name. Rules are always sure; a library match is sure
only when it is clear, and only sure suggestions are filed by themselves. When no rule matches the file stays put and the site offers category buttons. Every move is logged in DATA/filer.json and can be undone.
"""
import json
import os
import re
import threading
import time
import zipfile

from names import clip_name, odd_name, path_fixer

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
    n = re.sub(r'[\\/:*?"<>|]', "", n)
    return clip_name(n, 80).strip()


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


# ------------------------------------------------------------------ Words and learned rules
LEARNED_FILE = "filing.json"
_STOP = {"the", "and", "for", "with", "from", "of", "a", "an", "to", "in", "on", "by", "my", "v", "mm", "cm",
         "inch", "part", "parts", "file", "files", "model", "models", "print", "prints", "printable", "stl", "3mf",
         "obj", "final", "fixed", "new", "remix", "remixed", "copy", "version", "rev", "edit", "test", "small",
         "medium", "large", "xl", "xs", "mini", "tiny", "big", "huge", "presupported", "supported", "supports", "zip", "pack", "set"}


def _norm(w):
    """One word as rules compare it: lower case, a plural 's' dropped ('hooks' finds 'hook')."""
    w = w.lower()
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _tokens(text):
    return {_norm(w) for w in re.findall(r"[^\W_]+", text or "")}


def rule_words(raw, most=4):
    """The words the site would learn from an upload's name, cleaned as clean_name does: no numbers, sizes,
    versions or filler words. -> ["wall", "hook"]"""
    out = []
    for w in re.findall(r"[^\W_]+", clean_name(raw).lower()):
        if any(ch.isdigit() for ch in w) or len(w) < 3 or w in _STOP or _norm(w) in out:
            continue
        out.append(_norm(w))
    return out[:most]


def _load_learned(data_dir):
    try:
        with open(os.path.join(data_dir, LEARNED_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return [r for r in d.get("rules", []) if isinstance(r, dict) and r.get("id") and r.get("words") and r.get("to")]
    except Exception:
        return []


def _save_learned(data_dir, rules):
    p = os.path.join(data_dir, LEARNED_FILE)
    tmp = f"{p}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"rules": rules}, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def learned(data_dir, targets=None):
    """The learned rules, oldest first; with `targets`, only those whose place still exists."""
    return [r for r in _load_learned(data_dir) if targets is None or r["to"] in targets]


def learn(data_dir, words, to, project="", targets=None, collection=""):
    """Save "files with these words go to <to> (<project>)", and also into `collection` (an id) when one was picked.
    The same words for the same place replace the old rule."""
    ws = []
    for w in list(words or [])[:8]:
        for t in re.findall(r"[^\W_]+", str(w)):
            if not any(ch.isdigit() for ch in t) and _norm(t) not in ws:
                ws.append(_norm(t))
    if not ws:
        raise ValueError("Keep at least one word.")
    if targets is not None and to not in targets:
        raise ValueError("unknown category")
    project = clip_name(re.sub(r'[\\/:*?"<>|]', "", str(project or "")), 80).strip().lstrip(".")
    if targets and targets.get(to):        # a read-only library's inbox has no projects
        project = ""
    with _lock:
        rules = _load_learned(data_dir)
        old = next((r for r in rules if sorted(r["words"]) == sorted(ws) and r["to"] == to), None)
        rule = {"id": old["id"] if old else f"{int(time.time()*1000):x}", "words": ws, "to": to, "project": project,
                "made": time.strftime("%Y-%m-%d"), "filed": old["filed"] if old else 0}
        collection = str(collection or "").strip()
        if re.fullmatch(r"[0-9a-z]{3,16}", collection):
            rule["collection"] = collection
        rules = [r for r in rules if r is not old] + [rule]
        _save_learned(data_dir, rules[-200:])
        return rule


def forget(data_dir, rid):
    with _lock:
        rules = _load_learned(data_dir)
        if not any(r["id"] == rid for r in rules):
            raise ValueError("That rule is no longer there.")
        _save_learned(data_dir, [r for r in rules if r["id"] != rid])


def _count(data_dir, rid, delta):
    rules = _load_learned(data_dir)
    for r in rules:
        if r["id"] == rid:
            r["filed"] = max(0, int(r.get("filed") or 0) + delta)
            _save_learned(data_dir, rules)


# ------------------------------------------------------------------ Suggesters
# Each takes the upload's facts and answers {"category", "project", "rule", "why", "sure"} or None. They are tried
# in order and the first answer wins, so a user's own word rule beats a learned one, and both beat the library.
def _by_word_rules(f):
    for text, where in ((f["text"], "the name has"), (f["inner"], "a file inside has")):
        if text:
            for c, rx, *more in f["rules"]:
                m = rx.search(text)
                if m:
                    word = m.group(0).strip()[:40]
                    return {"category": c, "rule": "words", "sure": True, "collection": (more or [""])[0] or "",
                            "why": f"Your filing rule for {c}" + (f": {where} {word}" if word else "")}
    return None


def _by_learned(f):
    have = _tokens(f["text"])
    targets = f.get("targets")
    for r in reversed(f["learned"]):           # the newest choice first
        if targets is not None and r["to"] not in targets:
            continue                           # its category is gone: an older rule may still apply
        if all(w in have for w in r["words"]):
            place = r["to"] + (f" › {r['project']}" if r.get("project") else "")
            return {"category": r["to"], "project": r.get("project") or "", "rule": r["id"],
                    "collection": r.get("collection") or "",
                    "why": "Files with " + ", ".join(r["words"]) + f" in the name go to {place}", "sure": True}
    return None


# ------------------------------------------------------------------ The library's own names
def _sig(stem):
    """(significant words, lead word) of a name: the words rules would learn and the first of them. Numbers and
    part marks drop out, so 'ring_4' and 'Ring 0' both lead with 'ring'."""
    ws = []
    for w in re.findall(r"[^\W_]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem).lower()):
        if any(ch.isdigit() for ch in w) or len(w) < 3 or w in _STOP:
            continue
        if _norm(w) not in ws:
            ws.append(_norm(w))
    return frozenset(ws), (ws[0] if ws else "")


def library_index(paths, targets, skip=()):
    """Build once per pass: {(category, project): {"name": words of the project's name, "files": [(words, lead)]}}
    from the library's file paths ('Cat/Project/source/x.stl'). Only projects of a category: nothing under `skip`
    (the read-only libraries' folders) or a read-only library's inbox is ever offered as a place."""
    cats = {c for c, v in (targets or {}).items() if not v}
    skip = tuple(x.strip("/") + "/" for x in skip if x) + tuple(
        os.path.dirname(v.strip("/")) + "/" for v in (targets or {}).values() if v)
    idx = {}
    for rel in paths:
        parts = rel.split("/")
        if len(parts) < 3 or parts[0] not in cats or _split(parts[-1])[1] not in UPLOAD_EXT or rel.startswith(skip):
            continue
        key = (parts[0], parts[1])
        p = idx.get(key)
        if p is None:
            p = idx[key] = {"name": _sig(parts[1])[0], "joined": "".join(re.findall(r"[^\W_]+", parts[1].lower())),
                            "files": []}
        ws, lead = _sig(_split(parts[-1])[0])
        if ws:
            p["files"].append((ws, lead))
    return idx


def _close(a, b):
    """Two word sets name the same thing: one holds the other and covers at least half of it."""
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return small <= big and 2 * len(small) >= len(big)


def _by_library(f):
    idx = f.get("library")
    ws, lead = _sig(f["name"] or "")
    if not idx or not ws:
        return None
    scores = []
    for (cat, proj), p in idx.items():
        n = sum(1 for fw, fl in p["files"] if _close(ws, fw) or (lead and fl == lead))
        same = sum(1 for fw, fl in p["files"] if fw == ws or (_close(ws, fw) and len(fw & ws) >= 2))
        named = bool(p["name"]) and p["name"] <= ws and 2 * len(p["name"]) >= len(ws)
        # one shared word ('box_lid' beside 'box_a', 'box_b') is only sure where the project is named by it
        lead_named = bool(lead) and (lead in p["name"] or _norm(p.get("joined", "")) == lead)
        if n or named:
            scores.append((n + (2 if named else 0), n, named, cat, proj, same >= 2 or (n >= 2 and lead_named)))
    if not scores:
        return None
    scores.sort(key=lambda x: (-x[0], -x[1], x[3].lower(), x[4].lower()))
    score, n, named, cat, proj, alike = scores[0]
    runner = scores[1][0] if len(scores) > 1 else 0
    sure = (alike or named) and 2 * runner < score
    place = f"{cat} › {proj}"
    files = f"{n} file{'s' if n != 1 else ''} with this name {'are' if n != 1 else 'is'}"
    if named:
        why = f"Named like the project {place}" + (f", where {files}" if n else "")
    else:
        why = f"{files} in {place}"
    return {"category": cat, "project": proj, "rule": "library", "why": why, "sure": sure}


def _sig_words(text):
    """The words of a name that say what it is: no numbers or filler words."""
    return {_norm(w) for w in re.findall(r"[^\W_]+", (text or "").lower())
            if len(w) > 1 and not any(ch.isdigit() for ch in w) and w not in _STOP}


def _readme_title(text):
    """A readme's title: a "Title:" or "Name:" line, else its first short line."""
    if "<" in text and re.search(r"<(html|body|p|div|br|h1)\b", text, re.I):
        text = re.sub(r"<[^>]{0,300}>", "\n", text)
    m = re.search(r"^[ \t>*#-]*(?:title|name|model)[ \t]*[:=][ \t]*(.{2,80})$", text, re.I | re.M)
    if m:
        return m.group(1).strip()
    for line in text.splitlines()[:10]:
        t = line.strip(" \t#*=_>-")
        if t:
            return t if len(t.split()) <= 8 else ""
    return ""


def _about(f):
    """What the upload says about itself: (designer, [titles]). Only the 3MF's metadata, the name and one readme
    are read, through credits.py's readers."""
    try:
        import credits
    except Exception:
        return "", []
    base = os.path.basename(f["path"])
    designer, titles = "", [f["title"]] if latinish(f["title"]) else []
    if base.lower().endswith(".3mf") and f.get("ondisk", True):
        designer = credits.read_3mf(f["path"]).get("creator", "")
    designer = designer or credits.creator_from_name(base)
    lib = f.get("about") or {}
    if _split(base)[1] in PACK_EXT and lib.get("note") and f.get("ondisk", True):
        try:
            text = lib["note"](f["path"]) or ""
        except Exception:
            text = ""
        if text:
            designer = designer or credits.read_note(text).get("creator", "")
            t = _readme_title(text)
            if latinish(t):
                titles.append(t)
    return designer, titles


def _by_file(f):
    """A place the upload's own designer or title points at: the project (or category) whose files are by the same
    designer, or the project whose name is the 3MF's or the readme's title. `sure` only when one place clearly wins."""
    lib = f.get("about") or {}
    if not lib.get("places"):
        return None
    designer, titles = _about(f)
    if not designer and not titles:
        return None
    places = lib["places"]()           # {"Category/Project": {"designers": {lower name: [name, count]}}}
    found = []
    if designer:
        hits = {p: v["designers"][designer.lower()][1] for p, v in places.items()
                if designer.lower() in v.get("designers", {})}
        if hits:
            ranked = sorted(hits.items(), key=lambda x: (-x[1], x[0].lower()))
            (top, n), total = ranked[0], sum(hits.values())
            cats = {p.split("/", 1)[0] for p in hits}
            who = f"The file says it is by {designer}, like {total} file{'s' if total != 1 else ''} in "
            if len(hits) == 1 or (n >= 3 and n >= 2 * ranked[1][1]):
                cat, proj = top.split("/", 1)
                found.append({"category": cat, "project": proj, "sure": True,
                              "why": f"The file says it is by {designer}, like {n} file{'s' if n != 1 else ''} in {cat} › {proj}"})
            elif len(cats) == 1:
                cat = cats.pop()
                found.append({"category": cat, "project": "", "sure": True, "why": who + cat})
            else:
                cat, proj = top.split("/", 1)
                found.append({"category": cat, "project": proj, "sure": False,
                              "why": f"The file says it is by {designer}; most of their files are in {cat} › {proj}"})
    for t in titles:
        want = _sig_words(t)
        if not want:
            continue
        hits = []
        for p in sorted(places):
            have = _sig_words(p.split("/", 1)[1])      # the project's name, all of it in the title
            if have and (have == want or len(have) >= 2 and have <= want):
                hits.append(p)
        if hits:
            cat, proj = hits[0].split("/", 1)
            found.append({"category": cat, "project": proj, "sure": len(hits) == 1,
                          "why": f"The file is called {t}, like the project {cat} › {proj}"})
            break
    if not found:
        return None
    hit = next((h for h in found if h["sure"]), found[0])
    return dict(hit, rule="file")


SUGGESTERS = [_by_word_rules, _by_learned, _by_library, _by_file]


def suggest(path, inner_names=(), rules=(), learned_rules=(), targets=None, library=None, about=None, ondisk=True):
    """-> {"name", "category" or None, "project", "rule", "why", "sure", "words", "designer"} for an upload at the top
    level. `targets`: the places that exist (learned rules for a gone place are skipped); `library`: library_index();
    `about`: {"places": fn() -> the projects and their files' designers,
    "note": fn(pack) -> its readme}, for what the upload says about itself. `ondisk` False: only the name is
    known (Setup's "try a file name"), nothing is read."""
    base = os.path.basename(path)
    title, designer = title_3mf(path) if ondisk and base.lower().endswith(".3mf") else ("", "")
    name = clean_name(title) if latinish(title) else ""
    if not name:
        cn = clean_name(base)
        name = cn if latinish(cn) else ""
    text = " ".join(x for x in (title, base.replace("+", " ").replace("_", " "), name) if x)
    inner = " ".join(os.path.basename(n).replace("_", " ") for n in list(inner_names)[:40])
    facts = {"path": path, "name": name, "title": title, "text": text, "inner": inner,
             "rules": rules, "learned": list(learned_rules), "targets": targets, "library": library, "about": about,
             "ondisk": ondisk}
    out = {"name": name, "category": None, "project": "", "rule": None, "why": "", "sure": False, "designer": designer,
           "collection": "",
           "words": rule_words(title if latinish(title) and rule_words(title) else base)}
    first = None
    for fn in SUGGESTERS:                     # first answer wins; one that is not sure gives way to a later sure one
        hit = fn(facts)
        if hit and hit.get("category"):
            hit = dict(hit, sure=hit.get("sure", True))       # word and learned rules are the user's own: sure
            if hit["sure"]:
                first = hit
                break
            first = first or hit
    if first:
        out.update(first)
    return out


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


def _dest(root, rel, category, name, into, targets):
    """(folder, path, project) a top-level upload `rel` gets when filed into `category`. Nothing is changed."""
    if targets[category]:      # a read-only library's inbox: the file keeps its name
        dst_dir = os.path.join(root, targets[category])
        return dst_dir, _free(os.path.join(dst_dir, rel)), targets[category]
    ext = _split(rel)[1]
    name = (name or "").strip() or clean_name(rel) or _split(rel)[0]
    name = clip_name(re.sub(r'[\\/:*?"<>|]', "", name), 80).strip().lstrip(".") or "Upload"
    into = clip_name(re.sub(r'[\\/:*?"<>|]', "", into or ""), 80).strip().lstrip(".")
    project = f"{category}/{into or name}"
    dst_dir = os.path.join(root, project, "source")
    kind = pack_kind(rel)       # "x-print_files.zip" joins project x as "x - print files.zip"
    return dst_dir, _free(os.path.join(dst_dir, name + (f" - {kind} files" if kind in ("print", "other") else "") + ext)), project


def would_go(root, name, s, targets):
    """Where an upload called `name` with suggestion `s` would be filed, relative to the library, or None."""
    if not s.get("category") or s["category"] not in targets or (not targets[s["category"]] and not s.get("name")):
        return None
    _, dst, _ = _dest(root, name, s["category"], s.get("name"), s.get("project") or None, targets)
    return os.path.relpath(dst, root).replace(os.sep, "/")


def file_one(root, data_dir, rel, category, name=None, auto=False, targets=None, into=None, rule=None, why="", how=None,
             collection=None):
    """Move a top-level upload into place. `into`: a project of the category it joins (the file keeps `name`);
    `rule`: the learned rule that filed it (its count goes up, and down again on Undo); `why` and `how`: the
    suggestion's reason and the suggester that gave it ("words", "library", "file" or a learned rule's id), kept
    with the entry so Home can still say why once the file has moved; `collection`: the collection the caller adds
    the filed file to, kept so Undo takes it out again. Returns the log entry."""
    targets = targets or {}
    rel = rel.strip("/")
    if "/" in rel or rel.startswith("."):
        raise ValueError("only files in the top folder can be filed")
    src = os.path.join(root, rel)
    if category not in targets:
        raise ValueError("unknown category")
    with _lock:
        if not os.path.isfile(src) or _split(rel)[1] not in UPLOAD_EXT:     # inside the lock: two may file it at once
            raise ValueError("not an upload")
        dst_dir, dst, project = _dest(root, rel, category, name, into, targets)
        _mkdirs(dst_dir)
        os.rename(src, dst)
        d = _load(data_dir)
        ms, used = int(time.time() * 1000), {x.get("id") for x in d["log"]}
        while f"{ms:x}" in used:          # one pass can file several uploads within a millisecond: Undo needs each apart
            ms += 1
        entry = {"id": f"{ms:x}", "t": time.strftime("%Y-%m-%d %H:%M"), "src": rel,
                 "dst": os.path.relpath(dst, root).replace(os.sep, "/"), "project": project,
                 "category": category, "auto": auto,
                 "size": os.path.getsize(dst)}
        if rule:
            entry["rule"] = rule
            _count(data_dir, rule, 1)
        if collection:
            entry["collection"] = str(collection)[:16]
        if why:
            entry["why"] = str(why)[:300]
            if how:
                entry["how"] = str(how)[:40]
        d["log"].append(entry)
        d["log"] = d["log"][-500:]
        _save(data_dir, d)
        return entry


def repath(data_dir, old, new=None):
    """A project folder was renamed, or files and folders moved ({old: new}): the filing log follows, so Undo still
    finds the file and Home names the project it is in now."""
    fix = path_fixer(old, new)
    with _lock:
        d = _load(data_dir)
        hit = False
        for e in d["log"]:
            was, project = e.get("dst") or "", e.get("project") or ""
            dst, now = fix(was), fix(project)
            if was.startswith(project + "/") and not dst.startswith(now + "/"):     # moved out of its project
                now = "/".join(dst.split("/")[:-1][:2])
            if (dst, now) != (was, project):
                e.update(dst=dst, project=now)
                if e.get("category") == was.split("/")[0]:
                    e["category"] = dst.split("/")[0]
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
        if e.get("rule"):
            _count(data_dir, e["rule"], -1)
        e["undone"] = time.strftime("%Y-%m-%d %H:%M")
        e["back"] = os.path.relpath(back, root).replace(os.sep, "/")
        d["ignore"] = (d.get("ignore", []) + [[os.path.basename(back), e.get("size")]])[-200:]
        _save(data_dir, d)
        return e


def pending(root, data_dir, inner_fn=None, rules=(), targets=None, library=None, about=None):
    """Top-level uploads not filed yet, each with a suggestion. `library`: library_index() of this pass, or None."""
    d = _load(data_dir)
    ignore = {tuple(x) for x in d.get("ignore", [])}
    taught = learned(data_dir)
    out = []
    for e in sorted(os.scandir(root), key=lambda e: e.name.lower()):
        if not e.is_file() or e.name.startswith(".") or odd_name(e.name) or _split(e.name)[1] not in UPLOAD_EXT:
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
        s = suggest(e.path, inner, rules, taught, targets, library, about)
        out.append({"path": e.name, "name": e.name, "size": st.st_size, "v": f"{int(st.st_mtime)}-{st.st_size}",
                    "mtime": st.st_mtime, "suggest": s, "ignored": (e.name, st.st_size) in ignore})
    return out


def auto_pass(root, data_dir, targets, rules, inner_fn=None, log=print, library=None, about=None, mode="auto",
              collections=()):
    """File every settled upload that has a sure suggestion and a usable name. Returns the entries made.
    `mode` "ask" (Setup's "always ask"): nothing is filed by itself, everything waits on Home. `collections`: the
    ids a suggestion's collection may be (not smart, not deleted); the entry names it, the caller adds the file."""
    if mode == "ask" or not os.access(root, os.W_OK):
        return []
    made = []
    now = time.time()
    for p in pending(root, data_dir, inner_fn, rules, targets, library, about):
        key = p["path"]
        prev = _seen.get(key)
        _seen[key] = (p["size"], p["mtime"], prev[2] if prev and prev[:2] == (p["size"], p["mtime"]) else now)
        if p["ignored"] or now - p["mtime"] < SETTLE_S or now - _seen[key][2] < 50:
            continue
        s = p["suggest"]
        if not s.get("sure") or s["category"] not in targets or (not targets[s["category"]] and not s["name"]):
            continue
        try:
            lr = s["rule"] if s.get("rule") not in (None, "words", "library", "file") else None
            e = file_one(root, data_dir, key, s["category"], s["name"], auto=True, targets=targets,
                         into=s.get("project") or None, rule=lr, why=s.get("why") or "", how=s.get("rule"),
                         collection=s.get("collection") if s.get("collection") in collections else None)
            log(f"filed {e['src']} -> {e['dst']}")
            made.append(e)
        except Exception as ex:
            log(f"could not file {key}: {ex}")
    return made


def recent_log(data_dir, days=7):
    d = _load(data_dir)
    cut = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - days * 86400))
    return [dict(e, why=e.get("why") or "") for e in reversed(d["log"]) if e["t"] >= cut][:20]   # older entries: no reason
