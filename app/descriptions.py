"""Descriptions: a few words about a file, folder or pack, kept in the data folder (never next to the files).

descriptions.json  {"version": 1, "paths": {path: text}, "orphaned": [{"path", "text", "since"}]}

Written by hand (POST /api/description) or by approving a proposal; search finds them.
"""
import os
import re
import time
import unicodedata

from config import DATA, ValidationError
from names import path_fixer
from store import JsonStore
from tags import clean_path

FILE = os.path.join(DATA, "descriptions.json")
STORE = JsonStore(FILE, lambda: {"version": 1, "paths": {}, "orphaned": []})
MAX_TEXT = 1000         # characters in a hand-written one; suggested ones are held to less (aisuggest.py)
_lower = [None, {}]     # file signature, {path: lowercase text}


def clean_text(text):
    text = "".join(" " if c.isspace() else c for c in str(text or "") if c.isspace() or unicodedata.category(c)[0] != "C")
    return re.sub(r" +", " ", text).strip()[:MAX_TEXT]


def get(path):
    return STORE.load().get("paths", {}).get(str(path or "").strip("/"), "")


def lower_map():
    sig = STORE._stat_sig()
    if sig != _lower[0]:
        _lower[:] = [sig, {p: t.lower() for p, t in STORE.load().get("paths", {}).items()}]
    return _lower[1]


def change(body, exists):
    """{"path", "text"} -> {"path", "text"}. An empty text removes the description."""
    path = clean_path(body.get("path"))
    if not isinstance(body.get("text"), str):
        raise ValidationError("Give the text of the description (empty to remove it).")
    text = clean_text(body["text"])
    if text and not exists(path):
        raise ValidationError(f"Not in the library: {path}")

    def fn(d):
        m = d.setdefault("paths", {})
        if text:
            m[path] = text
        else:
            m.pop(path, None)

    STORE.mutate(fn)
    return {"path": path, "text": text}


def repath(old, new=None):
    fix = path_fixer(old, new)
    with STORE.lock:
        d = STORE.load()
        m = d.get("paths", {})
        if any(fix(p) != p for p in m):
            d["paths"] = {fix(p): t for p, t in m.items()}
            STORE.save(d)


def sweep(exists):
    """Index pass, as tags.sweep: a description whose path is gone waits in "orphaned" and returns with it."""
    with STORE.lock:
        d = STORE.load()
        m, orph = d.setdefault("paths", {}), d.setdefault("orphaned", [])
        gone = [p for p in m if not exists(p)]
        back = [o for o in orph if exists(o.get("path", ""))]
        if not gone and not back:
            return
        for o in back:
            orph.remove(o)
            m.setdefault(o["path"], o.get("text", ""))
        for p in gone:
            orph.append({"path": p, "text": m.pop(p), "since": int(time.time())})
        STORE.save(d)
