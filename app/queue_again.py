"""Print again: a new item from one that was printed before."""
import json
import re
import secrets
import time

import plates
from config import HEX_RE, NotFound, ValidationError
from library import version_of
from printer import is_on_printer
from store import QUEUE_STORE
from queue_spools import _hexdist, _spool_for, spool_rows
from queue_fields import _apply_fields
from queue_history import _history_rows

# ---------- Print again

_AUTO_NOTE_RE = re.compile(r"^(Sent to the printer|Send to printer|Print again|Asked |U1 finished it|Printer \w+ it |Claude: sliced)")
_GONE = ("The file for this one is gone: it was moved, renamed or deleted. "
         "Find the model in the library and add it to the queue again.")
_PLATE_GONE = "That plate is not in the file any more. Open the file and queue it again."


def _last_time(it):
    """How the job came out: outcome, day, minutes, grams, the last photo and the person's last note."""
    rows = sorted(_history_rows([it]), key=lambda r: r["t"])
    logged = [r for r in rows if not r.get("by_hand")]      # the other copies' row has no numbers of its own
    if any(r["outcome"] == "printed" for r in logged):
        rows = logged
    log_ = it.get("log", [])
    photo = next((e for e in reversed(log_) if e.get("photo")), {})
    note = next((e["note"] for e in reversed(log_) if e.get("note") and not e.get("photo") and not e.get("outcome")
                 and not _AUTO_NOTE_RE.match(e["note"])), "") or photo.get("note", "")
    r = rows[-1] if rows else {}
    return {"outcome": r.get("outcome"), "date": r.get("date"), "minutes": r.get("minutes"), "grams": r.get("grams"),
            "photo": photo.get("photo"), "note": note}


def _again_source(qid):
    src = next((x for x in QUEUE_STORE.load()["items"] if x["id"] == qid), None)
    if src is None:
        raise NotFound("That is not there any more. Reload the page.")
    return src


def _file_now(rel):
    try:
        return version_of(rel)
    except (NotFound, OSError):
        return None


def _colour_spool(rows, c):
    """(the spool this colour would come off now or None, True when the only ones are used up)."""
    hx, mat = str(c.get("hex", "")), str(c.get("material") or "").strip().upper()
    if not HEX_RE.match(hx):
        return None, False
    near = [r for r in rows if not r.get("nocolour") and r.get("hex") not in (None, "rainbow")
            and _hexdist(r["hex"], hx) < 40 and (not mat or str(r.get("material") or "").strip().upper() == mat)]
    have = [r for r in near if not r.get("out") and (r.get("left_g") is None or r["left_g"] > 0)]
    if not have:
        return None, bool(near)
    sp = _spool_for(have, hx.upper(), mat or None) or min(have, key=lambda r: _hexdist(r["hex"], hx))
    return {"colour": re.sub(r"\s*\(.*?\)", "", sp.get("colour", "")).strip(), "hex": sp["hex"],
            "left_g": sp.get("left_g")}, False


def _gone(src):
    """Why this cannot be printed again, or "" when it can."""
    if not _file_now(src["path"]):
        return _GONE
    if src.get("plate"):
        try:
            if plates.pick(src["path"], src["plate"]):
                return ""
        except NotFound:
            pass
        return _PLATE_GONE
    return ""


def q_again(qid):
    """What the Print again sheet shows: the job as it will be queued, today's spools and last time."""
    src = _again_source(qid)
    rows = spool_rows()[0]
    colours = []
    for c in src.get("colours") or []:
        sp, used_up = _colour_spool(rows, c)
        colours.append(dict(c, spool=sp, used_up=used_up))
    last = _last_time(src)
    est = src.get("estimate") or {}
    whole = last if last["outcome"] == "printed" else {}      # a failed print's numbers are only part of one
    out = {k: src[k] for k in ("id", "path", "plate", "title", "scale", "size") if k in src}
    return dict(out, copies=int(src.get("copies", 1)), note=src.get("note", ""), colours=colours, last=last,
                grams=est.get("grams") or whole.get("grams"), minutes=est.get("minutes") or whole.get("minutes"),
                waiting=src.get("status") != "printed", missing=_gone(src))


def q_reprint(qid, body=None):
    src = _again_source(qid)
    why = _gone(src)
    if why:
        raise ValidationError(why)
    v = _file_now(src["path"])
    now_str = time.strftime("%Y-%m-%d %H:%M")
    item = {
        "id": secrets.token_hex(4),
        "added": now_str,
        "by": "site",
        "history": [],
        "status": "queued",
        "copies": 1,
        "copies_done": 0,
        "note": "",
        "info": "",
        "again_of": src["id"],
        "log": [{"t": now_str, "note": "Print again (was printed before)."}],
    }
    for k in ("path", "plate", "source", "title", "scale", "colours", "size", "estimate", "copies", "note", "list"):
        if k in src:
            item[k] = json.loads(json.dumps(src[k]))
    item["v"] = v
    if body and "copies" in body:
        _apply_fields(item, {"copies": body["copies"]})
    g = src.get("gcode")
    if g and is_on_printer(g):
        item.update(
            gcode=g,
            status="uploaded",
            info=f"On the printer as {g} (not started): the same job as last time, start it on the printer.",
        )
        item["history"].append({"t": item["added"], "status": "uploaded"})
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        q["items"].append(item)
        QUEUE_STORE.save(q)
    return item
