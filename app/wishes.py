"""The wish list: others at home ask for a print on a page of its own; a wish waits for an OK before it is queued.

wishes.json {"version": 1, "wishes": [{id, path, title, who, colour, added, state: asked|ok|no, qid, made, photo}]}
"""
import os
import secrets
import time

import settings
import spoolmatch
import tags
from config import CAD_EXT, DATA, NotFound, PHOTO_DIR, ValidationError, ext_of
from library import get_index
from names import fold, path_fixer
from printer import printer_status
from queue_service import _file_filaments, q_add, spool_rows
from store import QUEUE_STORE, JsonStore

WISH_STORE = JsonStore(os.path.join(DATA, "wishes.json"), lambda: {"version": 1, "wishes": []})
MAX_WAITING = 30        # wishes not yet answered: a stuck button or a small child cannot fill the disk
MAX_KEPT = 150
PAGE = 48

_shown = [(None, None, None)]       # (snapshot, overlay, {path: (mtime, version)})


def is_on():
    return bool(settings.load().get("wishPage"))


def shown():
    """The models the wish page may show and be asked for: not hidden, not archived, printable here."""
    snap = get_index()
    ov = tags.overlay(snap)
    s, o, out = _shown[0]
    if s is snap and o is ov:
        return out
    out = {}
    for kind, p, _name, _low, _hay, v, _own in snap.entries:
        if kind == "model" and p not in ov.hidden and p.split("/")[0] != "Archive" and ext_of(p) not in CAD_EXT:
            out[p] = ((snap.stats.get(p) or (0, 0, 0))[1], v)
    _shown[0] = (snap, ov, out)
    return out


def _title(path):
    return os.path.splitext(path.rsplit("/", 1)[-1])[0].replace("_", " ")


def _folder(path):
    """The project a file is in, for under its name (not its "source" folder)."""
    parts = [x for x in path.split("/")[:-1] if x.lower() != "source"]
    return parts[-1] if parts else ""


def models(q="", offset=0):
    words = fold(q).split()[:8]
    found = shown()
    hits = [p for p in found if all(w in fold(p).replace("_", " ") for w in words)]
    hits.sort(key=lambda p: (-found[p][0], p.lower()))
    offset = max(0, offset)
    return {"total": len(hits), "models": [
        {"path": p, "title": _title(p), "folder": _folder(p), "v": found[p][1]}
        for p in hits[offset:offset + PAGE]]}


def colours():
    """The colours at hand: one of each name and hex among the spools that could be printed with."""
    out = {}
    for r in spool_rows()[0]:
        name, hx = str(r.get("colour") or "").strip()[:120], str(r.get("hex") or "")
        if name and hx.startswith("#") and len(hx) == 7 and spoolmatch.usable(r):
            out.setdefault((name.lower(), hx.upper()), {"name": name, "hex": hx.upper()})
    return sorted(out.values(), key=lambda c: c["name"].lower())[:40]


def add(body):
    path = str(body.get("path") or "")
    if path not in shown():
        raise ValidationError("That model is not on the list any more. Reload the page.")
    who = " ".join(str(body.get("who") or "").split())[:30]
    if not who:
        raise ValidationError("Add your name, so it is clear who asked.")
    colour = None
    want = body.get("colour")
    if want:
        colour = next((c for c in colours() if isinstance(want, dict) and c["name"] == want.get("name")
                       and c["hex"] == want.get("hex")), None)
        if colour is None:
            raise ValidationError("That colour is not here any more. Pick another one.")
    with WISH_STORE.lock:
        data = WISH_STORE.load()
        rows = data["wishes"]
        if any(w["state"] == "asked" and w["path"] == path and w["who"].lower() == who.lower() and w["colour"] == colour
               for w in rows):
            return          # asked already: the same wish sent again is one wish
        if sum(w["state"] == "asked" for w in rows) >= MAX_WAITING:
            raise ValidationError("There are a lot of wishes waiting already. Ask again when some are answered.")
        rows.append({"id": secrets.token_hex(4), "path": path, "title": _title(path), "who": who, "colour": colour,
                     "added": time.strftime("%Y-%m-%d %H:%M"), "state": "asked"})
        while len(rows) > MAX_KEPT:
            old = next((w for w in rows if w["state"] != "asked"), None)
            if old is None:
                break
            rows.remove(old)
        WISH_STORE.save(data)


def repath(old, new=None):
    """A model that was moved or renamed keeps its wishes, so a waiting one can still be queued."""
    fix = path_fixer(old, new)
    with WISH_STORE.lock:
        data = WISH_STORE.load()
        if any(fix(w["path"]) != w["path"] for w in data["wishes"]):
            for w in data["wishes"]:
                w["path"] = fix(w["path"])
            WISH_STORE.save(data)


def _running():
    try:
        st = printer_status()
    except Exception:
        return None
    return st.get("queue_id") if st.get("state") in ("printing", "paused") else None


def listing():
    """Every wish, newest first, with where it stands: asked, ok, printing, done (with its photo) or no."""
    with WISH_STORE.lock:
        data = WISH_STORE.load()
        items = {it["id"]: it for it in QUEUE_STORE.load()["items"]}
        running = _running() if any(w["state"] == "ok" for w in data["wishes"]) else None
        out, changed = [], False
        for w in reversed(data["wishes"]):
            state, photo = w["state"], None
            if state == "ok":
                it = items.get(w.get("qid"))
                if it:
                    photo = next((e["photo"] for e in reversed(it.get("log", [])) if e.get("photo")), None)
                    made = it.get("status") == "printed" or int(it.get("copies_done", 0)) > 0
                    if made != bool(w.get("made")) or photo != w.get("photo"):
                        w.update(made=made, photo=photo)
                        changed = True
                    state = "done" if made else "printing" if it["id"] == running or it.get("sending") else "ok"
                else:       # taken off the queue: what was made stays made
                    state = "done" if w.get("made") else "no"
                    photo = w.get("photo")
            has_photo = bool(state == "done" and photo and os.path.isfile(os.path.join(PHOTO_DIR, photo)))
            out.append({k: w.get(k) for k in ("id", "path", "title", "who", "colour", "added")}
                       | {"state": state, "photo": photo if has_photo else None})
        if changed:
            WISH_STORE.save(data)
    return out


def decide(wid, do):
    """A person on the main site answers a wish: ok (onto the queue), no, or remove (off the list)."""
    with WISH_STORE.lock:
        data = WISH_STORE.load()
        w = next((x for x in data["wishes"] if x["id"] == wid), None)
        if w is None:
            raise NotFound("That wish is not there any more. Reload the page.")
        if do == "remove":
            data["wishes"].remove(w)
        elif w["state"] != "asked":
            raise ValidationError("That wish is answered already.")
        elif do == "no":
            w["state"] = "no"
        elif do == "ok":
            c = w.get("colour")
            item = {"path": w["path"], "by": "wish",
                    "note": f"Wish from {w['who']}" + (f", in {c['name']}" if c else "")}
            # a file with several colours of its own keeps them; the wished one is only in the note
            if c and len(_file_filaments(w["path"]) or []) < 2:
                item["colours"] = [{"slot": 0, "hex": c["hex"], "colour": c["name"]}]
            w.update(state="ok", qid=q_add(item)["id"])
        else:
            raise ValidationError("Answer a wish with ok, no or remove.")
        WISH_STORE.save(data)
    return {"ok": True}
