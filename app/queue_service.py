"""Print queue, collections, print log photos, slice estimates, Ask <agent> state, and Send-to-printer orchestration."""
import csv
import io
import json
import os
import re
import secrets
import threading
import time
import traceback
import zipfile

import numpy as np
from PIL import Image, ImageOps

import catalogs
import config
import meshio
import profiles
import settings
import sources
import costs
import spoolman
import headspool
import spoolmatch
from config import (
    EST_ID_RE, HEX_RE, MAX_PHOTO_BYTES,
    BED, CAD_EXT, CAD_REFUSED, MODEL_EXT, PHOTO_DIR, PRINTER_URL, ROOT, SLICER_DOC_URL, STATUSES, NotFound, PayloadTooLarge,
    ValidationError, estimate, ext_of, log, stem_of,
)
from library import GRID_PRINTED, INDEX_WAKE, gcode_facts, grid, read_bytes, resolve, version_of
import membudget
from printer import is_on_printer, printer_loaded, printer_status
from store import COLL_STORE, FILAMENT_STORE, QUEUE_STORE

ASK = {"seen": {}}      # agent id -> when its helper last checked in
SENDS = {}
send_lock = threading.Lock()

SPOOL_PRESET = [
    (r"petg", "Generic PETG @U1"),
    (r"tpu", "Snapmaker TPU 90A @U1"),
    (r"silk", "Snapmaker PLA Silk @U1"),
    (r"matte", "Snapmaker PLA Matte @U1"),
    (r"snapspeed", "Snapmaker PLA SnapSpeed @U1"),
    (r"pla", "Snapmaker PLA SnapSpeed @U1"),
]


PROFILE_LABEL = {
    "standard": "0.20 mm standard",
    "minis": "0.12 mm fine, supports",
    "minis02": "0.08 mm on the 0.2 mm nozzle, supports",
}


def _fine_nozzle(head=None):
    """True when that head (or, with no head given, any head) carries a 0.2 mm nozzle."""
    heads = printer_loaded().get("heads") or []
    return any(abs(h.get("nozzle", 0.4) - 0.2) < 0.01 for h in heads if head is None or h["head"] == head)


def touch_ask_heartbeat(agent):
    """A helper that holds an agent's token and may answer the Ask button says it is running."""
    if agent is not None and settings.may(agent, "ask"):
        ASK["seen"][agent["id"]] = time.time()


def ask_agents():
    """Agents that can take a request from the Ask button, with whether their helper is running now."""
    now = time.time()
    return [{"id": a["id"], "name": a.get("name", "Agent"), "alive": now - ASK["seen"].get(a["id"], 0) < 120}
            for a in settings.agents() if settings.may(a, "ask")]


def _ask_hint():
    a = ask_agents()
    return f" Use Ask {a[0]['name']}." if a else ""


# ------------------------------------------------------------------ Queue helpers & CRUD
def _clean_colours(cs):
    if cs is None:
        cs = []
    if not isinstance(cs, list):
        raise ValidationError("Colours must be a list.")
    out = []
    for c in cs[:16]:
        if not isinstance(c, dict):
            continue
        hx = str(c.get("hex", ""))
        if hx != "rainbow" and not HEX_RE.match(hx):
            continue
        try:
            slot = int(c.get("slot", 0) or 0)
        except (TypeError, ValueError):
            slot = 0
        out.append({
            "slot": slot,
            "hex": hx.upper() if hx != "rainbow" else hx,
            "colour": str(c.get("colour", ""))[:60],
            "finish": str(c.get("finish", ""))[:30],
            "brand": str(c.get("brand", ""))[:80],
            "material": str(c.get("material", ""))[:20],
        })
    return out


def _file_filaments(rel):
    """[(filament number, '#RRGGBB')] for the filaments a 3MF or AMF actually uses, by its own numbers; None when
    the file has no filament colours (one colour, STL, OBJ) or can't be read right now."""
    if ext_of(rel) not in (".3mf", ".amf"):
        return None
    try:
        with membudget.HEAVY.take(membudget.guess_peak(rel), f"colours {rel}", wait=5):
            data = read_bytes(rel)
            _, slots, palette = meshio.read_mesh(data, ext_of(rel))
            del data
    except Exception as e:
        log(f"queue: could not read the filaments of {rel}: {e}")
        return None
    if slots is None:
        return None
    out = []
    for s in sorted(int(s) for s in np.unique(slots)):
        if s >= 1:
            out.append((s, palette[s - 1] if s - 1 < len(palette) else "#B0B6BE"))
    return out or None


def _colours_for_file(old, fils):
    """The colours list for a new file: one entry per filament it uses, numbered as in the file. A colour the user
    picked for the same hex is kept (name, finish, brand, material); otherwise the file's own colour."""
    out = []
    for slot, hx in fils:
        hx = hx.upper()
        mine = next((c for c in old or [] if str(c.get("hex", "")).upper() == hx), None)
        if mine:
            out.append({**mine, "slot": slot, "hex": hx})
        else:
            out.append({"slot": slot, "hex": hx, "colour": "file colour", "finish": "", "brand": "", "material": ""})
    return out


def _apply_fields(item, body, agent=None, new_fils=None):
    """new_fils: (path, filaments) read before the queue lock was taken, so a swapped file isn't parsed under it."""
    if body.get("path") and "id" in item:
        p = str(body["path"]).strip("/")
        resolve(p)
        if item.get("path") and item["path"] != p and not item.get("source") and "source" not in body:
            item["source"] = item["path"]      # the file it started from (library original) stays linked
        if item.get("path") != p and "scale" not in body:
            item["scale"] = 100.0       # a new file (a prepared project) is made at its final size: don't scale it again
        if item.get("path") != p and "colours" not in body:
            # the old colours are numbered for the old file: rebuild them for the new one (a file with no filament
            # colours keeps the list)
            if new_fils is None or new_fils[0] != p:
                new_fils = (p, _file_filaments(p))
            if new_fils[1]:
                item["colours"] = _colours_for_file(item.get("colours"), new_fils[1])
        item["path"] = p
        if "size" not in body:
            item.pop("size", None)      # the old file's measurements: a re-scaled version is another size
        INDEX_WAKE.set()
        try:
            item["v"] = version_of(p)
        except Exception:
            pass
    if "source" in body:                    # the original model this job was made from
        src = str(body["source"] or "").strip("/")
        if src:
            if not catalogs.is_id(src):     # a job made from a catalog links to it
                resolve(src)
            item["source"] = src
        else:
            item.pop("source", None)
    if "title" in body:
        item["title"] = str(body["title"])[:200]
    if "note" in body:
        item["note"] = str(body["note"])[:2000]
    if "info" in body:
        item["info"] = str(body["info"])[:4000]
    if "scale" in body:
        try:
            item["scale"] = round(max(1.0, min(float(body["scale"]), 2000.0)), 1)
        except (TypeError, ValueError):
            raise ValidationError("Scale must be a number between 1 and 2000.")
    if "colours" in body:
        item["colours"] = _clean_colours(body["colours"])
    if "size" in body:
        try:
            item["size"] = [round(max(0.0, min(float(v), 100000.0)), 1) for v in list(body["size"])[:3]]
        except (TypeError, ValueError):
            pass
    if "gcode" in body:
        item["gcode"] = str(body["gcode"])[:200]
    if "priority" in body:
        if body["priority"] not in settings.PRIORITIES:
            raise ValidationError("Priority must be one of " + ", ".join(settings.PRIORITIES) + ".")
        item["priority"] = body["priority"]
    if "wont_print" in body:            # parked: stays on its list, out of the totals and ready-by
        if body["wont_print"]:
            item["wont_print"] = True
        else:
            item.pop("wont_print", None)
    if "outcome" in body:
        _outcome(item, body)
    elif body.get("log"):
        item.setdefault("log", []).append({"t": time.strftime("%Y-%m-%d %H:%M"), "note": str(body["log"])[:1000]})
    if "estimate" in body and isinstance(body["estimate"], dict):
        item["estimate"] = {
            k: body["estimate"][k]
            for k in ("grams", "minutes", "profile", "colours", "plates")
            if k in body["estimate"]
        }
    if isinstance(body.get("ask"), dict) and item.get("ask"):
        st = body["ask"].get("state")
        if agent is not None:       # an agent answers only what it may, and only what was asked of it
            settings.need(agent, "ask")
            if item["ask"].get("agent") not in (None, agent["id"]):
                raise ValidationError("That request was sent to another agent.")
        if st in ("working", "done", "failed"):
            item["ask"]["state"] = st
            item["ask"]["msg"] = str(body["ask"].get("msg", ""))[:600]
            item["ask"]["t1"] = time.strftime("%Y-%m-%d %H:%M")
    if "copies" in body:
        try:
            item["copies"] = max(1, min(int(body["copies"]), 100))
        except (TypeError, ValueError, OverflowError):
            raise ValidationError("Copies must be a whole number between 1 and 100.")
    if "copies_done" in body or "done" in body:     # copies printed so far: set, or +1 / -1 by hand
        try:
            n = int(body["copies_done"]) if "copies_done" in body else int(item.get("copies_done", 0)) + int(body["done"])
        except (TypeError, ValueError, OverflowError):
            raise ValidationError("Copies done must be a whole number.")
        item["copies_done"] = n
    if "copies" in body or "copies_done" in body or "done" in body:
        item["copies_done"] = max(0, min(int(item.get("copies_done", 0)), int(item.get("copies", 1))))
    if "status" in body:
        if body["status"] not in STATUSES:
            raise ValidationError("Status must be one of " + ", ".join(STATUSES) + ".")
        _set_status(item, body["status"])


def _set_status(item, st):
    if st != item.get("status"):
        item.setdefault("history", []).append({"t": time.strftime("%Y-%m-%d %H:%M"), "status": st})
    item["status"] = st


# ---------- Outcomes: each print of an item ends printed, failed or cancelled; only printed counts as a copy done

OUTCOMES = ("printed", "failed", "cancelled")
_BY_HAND = {"printed": "Printed (marked by hand).", "failed": "Failed (marked by hand).",
            "cancelled": "Cancelled (marked by hand)."}


def _num(v):
    try:
        return round(float(v), 1) if v not in (None, "") and float(v) >= 0 else None
    except (TypeError, ValueError):
        return None


def _tick(item, n):
    """Copies done +n (or -n); the item is Printed when all its copies are, and no longer Printed when one is taken back."""
    copies = int(item.get("copies", 1))
    item["copies_done"] = max(0, min(int(item.get("copies_done", 0)) + n, copies))
    if item["copies_done"] >= copies:
        _set_status(item, "printed")
    elif item.get("status") == "printed":
        _set_status(item, "uploaded" if item.get("gcode") else "queued")


def _outcome(item, body):
    """One print's outcome: from the printer's job history (with its job id, counted once) or by hand.
    With relabel, by hand: the last outcome was wrong (a job the printer completed came out bad) and is changed."""
    o = body["outcome"]
    if o not in OUTCOMES:
        raise ValidationError("Outcome must be one of " + ", ".join(OUTCOMES) + ".")
    log_ = item.setdefault("log", [])
    if body.get("relabel"):
        last = next((e for e in reversed(log_) if e.get("outcome")), None)
        if last is None:
            raise ValidationError("There is no print outcome to change yet.")
        if last["outcome"] != o:
            _tick(item, (o == "printed") - (last["outcome"] == "printed"))
            if last["outcome"] == "printed":    # it came off the printer whole: all of its filament was used
                g = last.get("grams") or (item.get("estimate") or {}).get("grams")
                if g:
                    last["used_g"] = g
            if o == "printed" and not last.get("spool"):
                _use_spool(item, last)
            elif last["outcome"] == "printed" and last.get("spool"):
                _give_back(last)
            last["outcome"] = o
            last["note"] = (last.get("note", "") + f" Changed to {o} by hand.")[:1000]
        item["outcome"] = o
        return
    job = str(body.get("job") or "")[:64]
    if job and job in item.get("jobs", []):
        return                                  # this job is counted already
    try:
        t = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(body["end"]))) if body.get("end") else None
    except (TypeError, ValueError, OverflowError):
        t = None
    entry = {"t": t or time.strftime("%Y-%m-%d %H:%M"), "note": str(body.get("log") or _BY_HAND[o])[:1000], "outcome": o}
    for k in ("minutes", "grams", "used_g"):
        if _num(body.get(k)) is not None:
            entry[k] = _num(body[k])
    if job:
        entry["job"] = job
        item["jobs"] = (item.get("jobs") or [])[-49:] + [job]
    if o == "printed":
        _use_spool(item, entry)     # a failed or cancelled print used an unknown amount: nothing is taken off
    log_.append(entry)
    item["outcome"] = o
    if o == "printed":
        _tick(item, 1)


# ---------- Spools: grams left (the filament list's Left (g) column), taken off by printed jobs

def _job_hex(item):
    """The one colour a job was sent with, else the one it was queued with; None for several colours or none."""
    hx = str(item.get("sent_hex") or "")
    if HEX_RE.match(hx):
        return hx.upper()
    cols = {str(c.get("hex", "")).upper() for c in item.get("colours") or [] if c.get("hex")}
    return cols.pop() if len(cols) == 1 and "RAINBOW" not in cols else None


def _job_material(item):
    """The one material a job's colours name ('PETG'), else None (none named, or several)."""
    mats = {str(c.get("material") or "").strip().upper() for c in item.get("colours") or [] if isinstance(c, dict)}
    mats.discard("")
    return mats.pop() if len(mats) == 1 else None


def _spool_for(rows, hx, mat=None):
    """The usable spool with a known amount nearest that colour (the same closeness as _spool_row), an open one
    before a sealed one; of two as near, the one with less left. mat (the job's material, when it names one)
    keeps only spools of that material."""
    near = [r for r in rows if r.get("left_g") is not None and not r.get("out") and not r.get("nocolour")
            and r.get("hex") not in (None, "rainbow") and _hexdist(r["hex"], hx) < 40
            and (not mat or str(r.get("material") or "").strip().upper() == mat)]
    return min(near, key=lambda r: (not spoolmatch.is_open(r), round(_hexdist(r["hex"], hx), 3), r["left_g"]),
               default=None)


def _book_spool(rows, item, hx):
    """The spool a printed job's grams come off: when it went out through Send, the spool the person said was on
    that head, else the spool matched to the head's report then (finish, open, brand, colour; the same pick the
    Filaments page shows), else the nearest colour of the job's material."""
    sp = spoolmatch.find_spool(item.get("sent_spool"), rows) if item.get("sent_spool") else None
    if sp is not None and sp.get("left_g") is not None:
        return sp
    head = item.get("sent_head")
    if isinstance(head, dict) and head.get("type") and head.get("hex"):
        m = spoolmatch.rank(head, [r for r in rows if r.get("left_g") is not None])
        if m:
            return m[0][2]
    return _spool_for(rows, hx, _job_material(item))


def _use_spool(item, entry):
    """A printed copy takes its grams (the printer's figure for that job, else the estimate) off its spool. The
    log entry keeps which spool and how much, so it is counted once and can be given back."""
    hx = _job_hex(item)
    try:
        g = float(entry.get("grams") or (item.get("estimate") or {}).get("grams") or 0)
    except (TypeError, ValueError):
        g = 0
    if not hx or g <= 0:
        return
    if spoolman.url():      # Spoolman keeps the spools: the grams go there (or the printer told it already)
        if spoolman.tracks_prints():
            return
        rows, msg = spoolman.spools()
        sp = _book_spool(rows or [], item, hx)
        if not sp:      # use() logs its own failures; this is the one case that would pass silently
            log(f"spool not updated: {int(round(g))} g dropped, " + ("Spoolman didn't answer" if rows is None else f"no Spoolman spool near {hx}"))
        elif spoolman.use(sp["spoolman_id"], round(g)):
            entry["spool"] = {"colour": sp.get("colour", ""), "hex": sp["hex"], "g": int(round(g)),
                              "took": int(round(g)), "spoolman_id": sp["spoolman_id"]}
        return
    try:
        got = FILAMENT_STORE.take(lambda rows: _book_spool(rows, item, hx), g)
    except Exception as e:      # the outcome counts even when the filament list can't be written
        log(f"spool not updated: {e}")
        return
    if got:
        row, took, left = got
        entry["spool"] = {"colour": row.get("colour", ""), "hex": row["hex"], "g": int(round(g)), "took": took}


def _same_spool_row(rows, day):
    """One row out of several that mean the same spool - the one that was used up and the one bought to replace it,
    both with the same colour name and hex. The print's day decides: a used-up row whose day it ran out is on or
    after the print's day (the earliest such day first), else a row still in stock, else the first of them."""
    if len(rows) == 1:
        return rows[0]
    if day:
        out = sorted((r for r in rows if r.get("out") and str(r.get("out_on") or "") >= day),
                     key=lambda r: (str(r.get("out_on")), int(r.get("line") or 0)))
        if out:
            return out[0]
    return next((r for r in rows if not r.get("out")), rows[0])


def _recorded_row(rows, sp, day=None):
    """The filament row a print's spool record means: the row with its colour name and hex, else (the hex was
    fixed since, say from a photo) the row with its colour name nearest the recorded hex. None when no row has
    that name. Where more than one row means the same spool, the print's day says which one it came off."""
    if sp.get("spoolman_id") is not None:      # a Spoolman spool: the id the record carries says it exactly
        return next((r for r in rows if r.get("spoolman_id") == sp["spoolman_id"]), None)
    hx, name = str(sp.get("hex", "")).upper(), sp.get("colour", "")
    named = [r for r in rows if r.get("colour", "") == name and r.get("hex") not in (None, "rainbow")]
    same = [r for r in named if r["hex"].upper() == hx]
    if same:
        return _same_spool_row(same, day)
    near = min(named, key=lambda r: _hexdist(r["hex"].upper(), hx), default=None)
    if near is None:
        return None
    d = _hexdist(near["hex"].upper(), hx)
    return _same_spool_row([r for r in named if _hexdist(r["hex"].upper(), hx) == d], day)


def _give_back(entry):
    """A print changed from printed to failed or cancelled: what it took goes back on the same spool."""
    sp = entry.pop("spool")
    if sp.get("spoolman_id") is not None:      # taken off in Spoolman: given back there
        if not spoolman.use(sp["spoolman_id"], -int(sp.get("took") or 0)):
            entry["spool"] = sp     # not given back: kept, so the next change can try again
        return
    pick = lambda rows: _recorded_row(rows, sp, str(entry.get("t") or "")[:10] or None)  # noqa: E731
    try:
        FILAMENT_STORE.take(pick, -int(sp.get("took") or 0))
    except Exception as e:
        log(f"spool not updated: {e}")


def spool_rows():
    """(rows, source, spoolman status or None): the spools from Spoolman when it is set and answers, else the
    filament list. The status is {"ok", "message"} whenever an address is set."""
    if spoolman.url():
        rows, msg = spoolman.spools()
        if rows is not None:
            return rows, "spoolman", {"ok": True, "message": f"From Spoolman: {len(rows)} spool{'' if len(rows) == 1 else 's'}"}
        return FILAMENT_STORE.parse()[0], "list", {"ok": False, "message": msg}
    return FILAMENT_STORE.parse()[0], "list", None


def _known_spools():
    """The spools a job could still print from: an amount known on them, and not already marked used up."""
    return [r for r in spool_rows()[0] if r.get("left_g") is not None and not r.get("out")]


def _need(it):
    """Grams an unprinted job still needs: its estimate times the copies left."""
    if it.get("status") == "printed" or it.get("wont_print"):
        return 0
    try:
        return float((it.get("estimate") or {}).get("grams") or 0) * max(
            0, int(it.get("copies", 1)) - int(it.get("copies_done", 0)))
    except (TypeError, ValueError):
        return 0


def _what(sp):
    name = re.sub(r"\s*\(.*?\)", "", sp.get("colour", "")).strip().lower()
    return f"{name} {sp.get('material') or ''}".strip()


def list_stock(items, rows):
    """A list's filament stock: {"ok", "lines"} from the grams per colour its unprinted jobs need against the
    spools of the nearest colour (all usable spools of that colour together); None when no spool has a known
    amount left."""
    if not rows:
        return None
    need, short, nospool = {}, [], []
    for it in items:
        hx, g, mat = _job_hex(it), _need(it), _job_material(it)
        if not hx or g <= 0:
            continue
        sp = _spool_for(rows, hx, mat)
        if sp is None:
            if hx not in nospool:
                nospool.append(hx)
            continue
        key = (sp["hex"].upper(), mat)
        need.setdefault(key, [0, sp])[0] += g
    for (key, mat), (g, sp) in need.items():
        have = sum(r["left_g"] for r in rows if r.get("hex", "").upper() == key and r.get("left_g") is not None
                   and not r.get("out") and not r.get("nocolour")
                   and (not mat or str(r.get("material") or "").strip().upper() == mat))
        if g > have:
            short.append(f"Short by about {max(1, round(g - have))} g of {_what(sp)}")
    lines = short + [f"No spool near this colour: {hx}" for hx in nospool]
    return {"ok": not lines, "lines": lines or ["Enough"]}


def _spool_warnings(items, rows=None):
    """Items whose estimate needs more than their spool has left get spool_warn, a plain sentence."""
    rows = _known_spools() if rows is None else rows
    if not rows:
        return items
    out = []
    for it in items:
        hx = _job_hex(it)
        sp = _spool_for(rows, hx, _job_material(it)) if hx and it.get("status") != "printed" and not it.get("wont_print") else None
        try:
            need = float((it.get("estimate") or {}).get("grams") or 0) * max(
                0, int(it.get("copies", 1)) - int(it.get("copies_done", 0)))
        except (TypeError, ValueError):
            need = 0
        if sp and need > sp["left_g"]:
            name = re.sub(r"\s*\(.*?\)", "", sp.get("colour", "")).strip().lower()
            what = f"{name} {sp.get('material') or ''}".strip()
            it = dict(it, spool_warn=f"needs about {round(need)} g of {what}, about {sp['left_g']} g left")
        out.append(it)
    return out


def q_list():
    q = QUEUE_STORE.load()
    items = []
    for it in q["items"]:
        # the file's version as it is now: a project replaced in place must not show its old mesh or thumbnail
        # (browsers keep those by path + v)
        try:
            v = version_of(it["path"])
        except Exception:
            v = it.get("v")
        items.append(dict(it, v=v) if v != it.get("v") else it)
    by_id = {it["id"]: it for it in q["items"]}
    items = [dict(it, last_time=_last_time(by_id[it["again_of"]]))
             if it.get("again_of") in by_id and it.get("status") != "printed" else it for it in items]
    known = _known_spools()
    items = _spool_warnings(items, known)
    agents = ask_agents()
    totals = queue_totals(q)
    for lst in totals["lists"]:
        lst["stock"] = list_stock([it for it in q["items"] if it.get("list") == lst["id"]], known)
    prices = _price_rows()
    if prices:
        rate = settings.power_per_hour()
        by_item = {it["id"]: _cost_of([it], prices, rate) for it in q["items"]}
        items = [dict(it, cost=by_item[it["id"]]) if by_item.get(it["id"]) else it for it in items]
        for lst in totals["lists"]:
            lst["cost"] = _cost_of([it for it in q["items"] if it.get("list") == lst["id"]], prices, rate)
    return dict(q, items=items, agents=agents, claude=any(a["alive"] for a in agents), priorities=settings.priorities(),
                **totals)


# ---------- Costs: grams at the price of the spool they came off, and electricity (costs.py)

def _per_gram(item, rec, rows):
    """The price per gram of what one print was made of, or None when that is not certain: the spool its record
    names, else every spool it could have been (by colour and material) has to cost the same."""
    day = str((rec or {}).get("date") or "")
    sp = (rec or {}).get("spool")
    if sp:
        row = _recorded_row(rows, sp, day or None)
        return row.get("per_g") if row else None
    if item.get("sent_spool"):
        row = spoolmatch.find_spool(item["sent_spool"], rows)
        if row:
            return row.get("per_g")
    hx = _job_hex(item)
    wanted = [(hx, _job_material(item))] if hx else [
        (str(c.get("hex", "")).upper(), str(c.get("material") or "").strip().upper() or None)
        for c in item.get("colours") or []]
    prices = set()
    for hx, mat in wanted:
        near = [(_hexdist(r["hex"], hx), r) for r in rows if HEX_RE.match(hx) and not r.get("nocolour")
                and r.get("hex") not in (None, "rainbow") and (not mat or str(r.get("material") or "").upper() == mat)]
        best = min((d for d, _ in near), default=40)
        near = [r for d, r in near if d == best and d < 40]
        then = [r for r in near if not r.get("out") or (day and str(r.get("out_on") or "") >= day)]
        found = {None if r.get("per_g") is None else round(r["per_g"], 6) for r in then or near}
        prices |= found or {None}
    return prices.pop() if len(prices) == 1 else None


def _priced(item, rec, grams, minutes, rows, rate):
    """(filament cost or None, electricity cost) of one print."""
    per_g = _per_gram(item, rec, rows) if grams is not None else None
    filament = None if per_g is None else per_g * float(grams)
    return filament, float(minutes or 0) * rate / 60


def _cost_rows(item, rows, rate):
    """The item's history rows, each with "cost" (filament and electricity, None when not known) and its parts."""
    out = []
    for r in _history_rows([item]):
        grams = r["grams"] if r["outcome"] == "printed" else r.get("used_g")    # a stopped one: only what it used
        filament, power = _priced(item, r, grams, r["minutes"], rows, rate)
        out.append(dict(r, filament_cost=filament, power_cost=power,
                        cost=None if filament is None else round(filament + power, 2)))
    return out


def _totals_of(recs):
    return costs.add_up((r["outcome"], r["copies"], r["filament_cost"], r["power_cost"]) for r in recs)


def _cost_of(items, rows, rate):
    """What these items' prints cost so far, and what the copies still to print should: None when nothing about
    them is priced."""
    spent = _totals_of([r for it in items for r in _cost_rows(it, rows, rate)])
    ahead = []
    for it in items:
        if it.get("status") == "printed" or it.get("wont_print"):
            continue
        est, left = it.get("estimate") or {}, int(it.get("copies", 1)) - int(it.get("copies_done", 0))
        if left > 0:
            ahead.append(("printed", left, *_priced(it, None, est.get("grams"), est.get("minutes"), rows, rate)))
    ahead = costs.add_up(ahead)
    if not spent["priced"] and not ahead["priced"]:
        return None
    return dict(spent, to_print=ahead["printed"] if ahead["priced"] else None, to_print_unknown=ahead["unknown"])


def _price_rows():
    """The spools, or None when not one of them has a price (then nothing anywhere speaks of cost)."""
    rows = spool_rows()[0]
    return rows if any(r.get("per_g") is not None for r in rows) else None


# ---------- Lists: named parts of the queue, each with an optional due date

_DUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?$")


def _due_ts(due):
    """Seconds since the epoch for a due date (local time); a bare date means the end of that day."""
    if not due:
        return None
    try:
        if len(due) == 10:
            return time.mktime(time.strptime(due, "%Y-%m-%d")) + 86399
        return time.mktime(time.strptime(due, "%Y-%m-%d %H:%M"))
    except ValueError:
        return None


def _due(v):
    """A due date as stored: None, 'YYYY-MM-DD' (the end of that day) or 'YYYY-MM-DD HH:MM'."""
    v = str(v or "").strip().replace("T", " ")
    if not v:
        return None
    if not _DUE_RE.match(v) or _due_ts(v) is None:
        raise ValidationError("A due date looks like 2026-12-24 or 2026-12-24 18:00.")
    return v


def _list_name(v):
    v = " ".join(str(v or "").split())[:80]
    if not v:
        raise ValidationError("Give the list a name.")
    return v


def _check_list(q, lid):
    if not any(lst["id"] == lid for lst in q["lists"]):
        raise NotFound(f"list {lid}")
    return lid


def l_add(body):
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        lst = {"id": secrets.token_hex(4), "name": _list_name(body.get("name")), "due": _due(body.get("due"))}
        q["lists"].append(lst)
        QUEUE_STORE.save(q)
        return lst


def l_change(lid, body):
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        _check_list(q, lid)
        lst = next(x for x in q["lists"] if x["id"] == lid)
        if "name" in body:
            lst["name"] = _list_name(body["name"])
        if "due" in body:
            lst["due"] = _due(body["due"])
        i = q["lists"].index(lst)
        j = {"up": i - 1, "down": i + 1}.get(body.get("move"), i)      # the lists in another order
        if j != i and 0 <= j < len(q["lists"]):
            q["lists"][i], q["lists"][j] = q["lists"][j], q["lists"][i]
        QUEUE_STORE.save(q)
        return lst


def l_delete(lid):
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        _check_list(q, lid)
        if any(it["list"] == lid for it in q["items"]):
            raise ValidationError("Only an empty list can be deleted: move or remove what is on it first.")
        if len(q["lists"]) == 1:
            raise ValidationError("The queue keeps at least one list.")
        q["lists"] = [x for x in q["lists"] if x["id"] != lid]
        QUEUE_STORE.save(q)


# ---------- Totals: copies done, time and grams left, ready by

def _printer_left():
    """(seconds left on the printer's current job, the queue item it is) or (None, None) when idle or unknown."""
    if not PRINTER_URL:
        return None, None
    try:
        st = printer_status()
    except Exception:
        return None, None
    if st.get("state") in ("printing", "paused") and st.get("left"):
        return int(st["left"]), st.get("queue_id")
    return None, None


def _sum_items(items, start, running):
    """Totals over items in their order; the copy the printer is on is already in its own time left."""
    t = {"copies": 0, "copies_done": 0, "minutes_left": 0.0, "grams_left": 0.0, "no_estimate": []}
    for it in items:
        if it.get("wont_print"):
            continue
        copies = int(it.get("copies", 1))
        done = copies if it.get("status") == "printed" else min(int(it.get("copies_done", 0)), copies)
        t["copies"] += copies
        t["copies_done"] += done
        left = copies - done - (1 if it["id"] == running and done < copies else 0)
        if left <= 0:
            continue
        est = it.get("estimate") or {}
        if est.get("minutes"):
            t["minutes_left"] += float(est["minutes"]) * left
            t["grams_left"] += float(est.get("grams") or 0) * left
        else:
            t["no_estimate"].append({"id": it["id"], "title": it.get("title") or stem_of(it.get("path", "")), "copies": left})
    t["minutes_left"] = round(t["minutes_left"])
    t["grams_left"] = round(t["grams_left"], 1)
    t["ready_by"] = int(start + t["minutes_left"] * 60)
    t["ready_by_text"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(t["ready_by"]))
    return t


def queue_totals(q, now=None):
    """Totals per list and overall. Ready by = now + the printer's current job time left + the list's items in
    order; a list is late when that is after its due date. Items without a saved estimate are counted and named."""
    left, running = _printer_left()
    start = (time.time() if now is None else now) + (left or 0)
    lists = []
    for lst in q["lists"]:
        t = _sum_items([it for it in q["items"] if it["list"] == lst["id"]], start, running)
        due = _due_ts(lst.get("due"))
        t["late"] = due is not None and t["copies_done"] < t["copies"] and t["ready_by"] > due
        lists.append(dict(lst, totals=t))
    total = _sum_items(q["items"], start, running)
    total["printer_left"] = left
    return {"lists": lists, "totals": total}


def q_add(body):
    path = str(body.get("path", "")).strip("/")
    resolve(path)
    if ext_of(path) in CAD_EXT:
        raise ValidationError(CAD_REFUSED)
    item = {
        "id": secrets.token_hex(4),
        "path": path,
        "title": "",
        "scale": 100.0,
        "copies": 1,
        "copies_done": 0,
        "colours": [],
        "note": "",
        "info": "",
        "status": "queued",
        "added": time.strftime("%Y-%m-%d %H:%M"),
        "by": str(body.get("by", "site"))[:20],
        "history": [],
    }
    try:
        item["v"] = version_of(path)
    except Exception:
        pass
    _apply_fields(item, body)
    if not item["title"]:
        item["title"] = stem_of(path)
    if not item.get("estimate"):
        est = file_estimate(path)       # a sliced file says its own time and filament: no estimate job
        if est:
            item["estimate"] = est
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        item["list"] = _check_list(q, str(body["list"])) if body.get("list") else q["lists"][0]["id"]
        q["items"].append(item)
        QUEUE_STORE.save(q)
    if not item.get("estimate") and item["by"] != "claude":
        threading.Thread(target=_auto_estimate, args=(item["id"], path, item["scale"]), daemon=True).start()
    return item


def q_change(qid, body, agent=None):
    new_fils = None
    p = str(body.get("path") or "").strip("/")
    if p and "colours" not in body:     # a swapped file is read before the lock, not under it
        cur = next((it for it in QUEUE_STORE.load()["items"] if it["id"] == qid), None)
        if cur is not None and cur.get("path") != p:
            new_fils = (p, _file_filaments(p))
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        items = q["items"]
        idx = next((i for i, it in enumerate(items) if it["id"] == qid), None)
        if idx is None:
            raise NotFound("That is not there any more. Reload the page.")
        item = items[idx]
        if body.get("list") and body["list"] != item["list"]:   # to another list: at its end
            item["list"] = _check_list(q, str(body["list"]))
            items.append(items.pop(idx))
            idx = len(items) - 1
        _apply_fields(item, body, agent, new_fils)
        mv = body.get("move")
        if mv in ("up", "down"):        # past the next unprinted item of the same list
            live = [i for i, it in enumerate(items) if it.get("status") != "printed" and it["list"] == item["list"]]
            near = [i for i in live if i < idx] if mv == "up" else [i for i in live if i > idx]
            if near:
                j = near[-1] if mv == "up" else near[0]
                items[idx], items[j] = items[j], items[idx]
        elif isinstance(mv, dict):
            items.pop(idx)
            j = next((i for i, it in enumerate(items) if it["id"] == mv.get("before")), len(items))
            if j < len(items):
                item["list"] = items[j]["list"]     # dropped before an item of another list: now on that list
            items.insert(j, item)
        elif mv in ("top", "bottom"):
            items.pop(idx)
            items.insert(0 if mv == "top" else len(items), item)
        item["updated"] = time.strftime("%Y-%m-%d %H:%M")
        QUEUE_STORE.save(q)
        return item


def q_delete(qid):
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        gone = [it for it in q["items"] if it["id"] == qid]
        if not gone:
            raise NotFound("That is not there any more. Reload the page.")
        q["items"] = [it for it in q["items"] if it["id"] != qid]
        QUEUE_STORE.save(q)
    for entry in gone[0].get("log", []):
        if entry.get("photo"):
            try:
                os.remove(os.path.join(PHOTO_DIR, entry["photo"]))
            except OSError:
                pass


# ---------- Print again

_AUTO_NOTE_RE = re.compile(r"^(Sent to the printer|Send to printer|Print again|Asked |U1 finished it|Printer \w+ it |Claude: sliced)")
_GONE = ("The file for this one is gone: it was moved, renamed or deleted. "
         "Find the model in the library and add it to the queue again.")


def _last_time(it):
    """How the job came out: outcome, day, minutes, grams, the last photo and the person's last note."""
    rows = sorted(_history_rows([it]), key=lambda r: r["t"])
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
    out = {k: src[k] for k in ("id", "path", "title", "scale", "size") if k in src}
    return dict(out, copies=int(src.get("copies", 1)), note=src.get("note", ""), colours=colours, last=last,
                grams=est.get("grams") or whole.get("grams"), minutes=est.get("minutes") or whole.get("minutes"),
                waiting=src.get("status") != "printed", missing="" if _file_now(src["path"]) else _GONE)


def q_reprint(qid, body=None):
    src = _again_source(qid)
    v = _file_now(src["path"])
    if not v:
        raise ValidationError(_GONE)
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
    for k in ("path", "source", "title", "scale", "colours", "size", "estimate", "copies", "note", "list"):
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


def q_ask(qid, body):
    text = str(body.get("text", "")).strip()[:2000]
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        item = next((x for x in q["items"] if x["id"] == qid), None)
        if item is None:
            raise NotFound("That is not there any more. Reload the page.")
        if body.get("cancel"):
            if (item.get("ask") or {}).get("state") == "waiting":
                item.pop("ask")
                QUEUE_STORE.save(q)
            return item
        if item.get("status") == "printed":
            raise ValidationError("This one is already printed. Queue it again first.")
        if (item.get("ask") or {}).get("state") in ("waiting", "working"):
            return item
        text = text or item.get("note", "").strip()
        live = [a for a in ask_agents() if a["alive"]]
        to = next((a for a in live if a["id"] == body.get("agent")), None) or (live[0] if live and not body.get("agent") else None)
        if to is None:
            raise ValidationError("The helper isn't running right now, so there is nobody to pick this up. Try again in a minute.")
        if not text:
            raise ValidationError(f"Type what you want {to['name']} to do with it.")
        item["ask"] = {"state": "waiting", "text": text, "t": time.strftime("%Y-%m-%d %H:%M"), "msg": "",
                       "agent": to["id"], "name": to["name"]}
        item.setdefault("log", []).append({"t": item["ask"]["t"], "note": f"Asked {to['name']}: " + text[:300]})
        QUEUE_STORE.save(q)
        return item


def q_photo(qid, raw, note=""):
    if not raw:
        raise ValidationError("That picture file is empty.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise PayloadTooLarge("That picture is too big (over 25 MB).")
    os.makedirs(PHOTO_DIR, exist_ok=True)
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except Exception:
        raise ValidationError("That file is not a picture the site can read.")
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    name = f"{qid}-{secrets.token_hex(3)}.jpg"
    dst = os.path.join(PHOTO_DIR, name)
    im.save(dst, "JPEG", quality=84)
    try:
        with QUEUE_STORE.lock:
            q = QUEUE_STORE.load()
            item = next((it for it in q["items"] if it["id"] == qid), None)
            if item is None:
                raise NotFound("That is not there any more. Reload the page.")
            item.setdefault("log", []).append({"t": time.strftime("%Y-%m-%d %H:%M"), "photo": name, "note": note[:500]})
            QUEUE_STORE.save(q)
            return item
    except Exception:
        try:
            os.remove(dst)
        except OSError:
            pass
        raise


def file_estimate(path):
    """Minutes and grams a sliced file already carries: a G-code's header, or a sliced 3MF's plates. None if not."""
    try:
        x = ext_of(path)
        if x == ".gcode":
            f = gcode_facts(path)
            if f.get("time"):
                return {"minutes": round(f["time"] / 60, 1), "grams": f.get("grams"), "profile": "file", "plates": 1}
        elif x == ".3mf":
            f = meshio.sliced_3mf_facts(read_bytes(path))
            if f:
                return dict(f, profile="file")
    except Exception as e:
        log(f"file estimate {path}: {e!r}"[:300])
    return None


def history_for(path):
    path = (path or "").strip("/")
    return [it for it in QUEUE_STORE.load()["items"] if path in (it.get("path"), it.get("source"))]


# ---------- History: what was printed, failed or was cancelled, per day; and the CSV files

_FINISHED_RE = re.compile(r"^Printer finished it (\d{4}-\d{2}-\d{2} \d{2}:\d{2}): (\d+) h (\d+) m")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _day(v, name):
    v = str(v or "").strip()
    if v and not (_DAY_RE.match(v) and _due_ts(v)):
        raise ValidationError(f"“{name}” is a day like 2026-12-24.")
    return v or None


def _history_rows(items):
    """One row per print outcome, from the items' log: outcome entries, and the printer's older 'finished' lines
    (from before outcomes were kept); an item set Printed by hand with neither counts its copies on that day."""
    rows = []
    for it in items:
        title = it.get("title") or stem_of(it.get("path", ""))
        est = it.get("estimate") or {}
        photos = {}
        for e in it.get("log", []):
            if e.get("photo"):
                photos[e["t"][:10]] = e["photo"]       # the day's last photo
        mine = []
        for e in it.get("log", []):
            o, mins = e.get("outcome"), e.get("minutes")
            if not o:
                m = _FINISHED_RE.match(e.get("note", ""))
                if not m:
                    continue
                o, mins = "printed", int(m.group(2)) * 60 + int(m.group(3))
            mine.append({"t": m.group(1) if not e.get("outcome") else e["t"], "outcome": o, "minutes": mins,
                         "grams": e.get("grams") if o == "printed" else e.get("used_g", e.get("grams")),
                         "used_g": e.get("used_g"), "copies": 1, **({"spool": e["spool"]} if e.get("spool") else {})})
        if not any(r["outcome"] == "printed" for r in mine) and it.get("status") == "printed":
            t = next((h["t"] for h in reversed(it.get("history", [])) if h.get("status") == "printed"), None)
            if t:
                mine.append({"t": t, "outcome": "printed", "minutes": None, "grams": None, "copies": int(it.get("copies", 1))})
        for r in mine:
            if r["outcome"] == "printed":       # the job's own numbers, else the saved estimate
                r["minutes"] = r["minutes"] if r["minutes"] is not None else est.get("minutes")
                r["grams"] = r["grams"] if r["grams"] is not None else est.get("grams")
            rows.append(dict(r, date=r["t"][:10], time=r["t"][11:16], id=it["id"], title=title,
                             path=it.get("path", ""), photo=photos.get(r["t"][:10])))
    return rows


def printed_by_path():
    """{path: "printed" | "failed"} for every file the queue has an outcome for: printed once is printed;
    only failed or cancelled ones are failed. A job's original (source) counts too."""
    out = {}
    for it in QUEUE_STORE.load()["items"]:
        rows = _history_rows([it])
        if not rows:
            continue
        o = "printed" if any(r["outcome"] == "printed" for r in rows) else "failed"
        for p in {it.get("path"), it.get("source")}:
            if p and isinstance(p, str):
                p = p.strip("/")
                if out.get(p) != "printed":
                    out[p] = o
    return out


def q_history(frm=None, to=None):
    """Days (newest first) between two days (both included), each with its outcomes and what they add up to."""
    frm, to = _day(frm, "from"), _day(to, "to")
    items, prices, rate = QUEUE_STORE.load()["items"], _price_rows(), settings.power_per_hour()
    found = [r for it in items for r in _cost_rows(it, prices, rate)] if prices else _history_rows(items)
    rows = [r for r in found if (not frm or r["date"] >= frm) and (not to or r["date"] <= to)]
    rows.sort(key=lambda r: r["t"])
    days = {}
    for r in rows:
        d = days.setdefault(r["date"], {"date": r["date"], "rows": [], "printed": 0, "failed": 0, "cancelled": 0,
                                         "minutes": 0.0, "grams": 0.0})
        d["rows"].append(r)
        d[r["outcome"]] += r["copies"]
        d["minutes"] = round(d["minutes"] + float(r["minutes"] or 0) * r["copies"], 1)
        d["grams"] = round(d["grams"] + float(r["grams"] or 0) * r["copies"], 1)
    months = {}
    if prices:
        for r in rows:
            months.setdefault(r["date"][:7], []).append(r)
        months = {m: t for m, t in ((m, _totals_of(v)) for m, v in months.items()) if t["priced"]}
    return {"from": frm, "to": to, "days": sorted(days.values(), key=lambda d: d["date"], reverse=True),
            "months": months}


def _print_owners(items, rows):
    """Which filament row each printed record belongs to, worked out in one pass over the jobs: {id(row): [records]}.
    A record that names its spool means the row that name says; an older one that only names a colour means the
    nearest colour row (the same closeness as _spool_row). Either way the print's day decides between rows that mean
    the same spool, so every print counts for one row. `rows` holds every row with a colour, so "nearest" means
    nearest among them."""
    owners, dist = {}, {}
    if not rows:
        return owners
    for it in items:
        recs = [r for r in _history_rows([it]) if r["outcome"] == "printed"]
        if not recs:
            continue
        job, tied = _job_hex(it), None
        if job:
            d = dist.get(job)
            if d is None:
                d = dist[job] = [_hexdist(r["hex"].upper(), job) for r in rows]
            nearest = min(d)
            if nearest < 40:
                tied = [r for r, x in zip(rows, d) if x == nearest]
        for r in recs:
            row = _recorded_row(rows, r["spool"], r["date"]) if r.get("spool") \
                else (_same_spool_row(tied, r["date"]) if tied else None)
            if row is not None:
                owners.setdefault(id(row), []).append(r)
    return owners


def _print_matches(row, rows, items):
    """The print records belonging to one filament row, from _print_owners: `rows` holds every row with a colour and
    `row` must be one of them."""
    return _print_owners(items, rows).get(id(row), [])


def spool_prints(line, hx, limit=50):
    """The prints one spool made (its row's line and hex in the filament list), newest first. A print recorded with
    a spool counts by that record; an older one by the colour it was queued with, when that spool is the nearest
    one to it (the same closeness as _spool_row). A recorded spool whose hex was fixed since still counts by its
    colour name. Where the list holds both a used-up spool and the one that replaced it, the print's day says which
    of them it was. Empty when there is no filament list or no such spool."""
    hx = str(hx or "").upper()
    rows = [r for r in FILAMENT_STORE.parse()[0] if r.get("hex") not in (None, "rainbow")]
    try:
        line = int(line)
    except (TypeError, ValueError):
        line = None
    row = next((r for r in rows if r.get("line") == line and r["hex"].upper() == hx), None) \
        or next((r for r in rows if r["hex"].upper() == hx), None)
    if row is None:
        return []
    out = [{"id": r["id"], "title": r["title"], "date": r["t"], "path": r["path"],
            "photo": f"/photo/{r['photo']}" if r.get("photo") else None}
           for r in _print_matches(row, rows, QUEUE_STORE.load()["items"])]
    out.sort(key=lambda r: r["date"], reverse=True)
    return out[:limit]


def spool_life(rows):
    """Fill in "life" on the used-up rows of the list the caller holds: what each one printed, read from the same
    print records its print list shows ({"prints", "grams", "from", "to"}), or None when nothing was recorded for
    it. Rows the queue has never seen stay as they are, so counting a spool down to 0 says nothing about its life."""
    used = [r for r in rows if r.get("out")]
    if not used:
        return rows
    named = [r for r in rows if r.get("hex") not in (None, "rainbow")]
    owners = _print_owners(QUEUE_STORE.load()["items"], named)   # every job counted once, whoever it belongs to
    for r in used:
        recs = owners.get(id(r), [])
        if not recs:
            r["life"] = None
            continue
        days = sorted({x["date"] for x in recs})
        r["life"] = {"prints": sum(int(x.get("copies") or 1) for x in recs),
                     "grams": int(round(sum(float(x.get("grams") or 0) * (x.get("copies") or 1) for x in recs))),
                     "from": days[0], "to": days[-1]}
    return rows


def _csv(header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows([["" if v is None else v for v in r] for r in rows])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")     # the mark lets spreadsheet apps read it as UTF-8


def history_csv(frm=None, to=None):
    rows = [r for d in reversed(q_history(frm, to)["days"]) for r in d["rows"]]
    return _csv(["date", "time", "name", "outcome", "copies", "minutes", "grams", "photo", "cost each"],
                [[r["date"], r["time"], r["title"], r["outcome"], r["copies"], r["minutes"], r["grams"], r["photo"], r.get("cost")]
                 for r in rows])


def list_csv(lid):
    """(file name, bytes) of one list's items."""
    q = QUEUE_STORE.load()
    _check_list(q, lid)
    lst = next(x for x in q["lists"] if x["id"] == lid)
    names = {p["id"]: p["name"] for p in settings.priorities()}
    rows = []
    for it in q["items"]:
        if it["list"] != lid:
            continue
        est = it.get("estimate") or {}
        copies = int(it.get("copies", 1))
        done = copies if it.get("status") == "printed" else min(int(it.get("copies_done", 0)), copies)
        rows.append([it.get("title") or stem_of(it.get("path", "")), done, copies,
                     names.get(it.get("priority") or "normal"), "won't print" if it.get("wont_print") else it.get("status"),
                     it.get("outcome"), est.get("minutes"), est.get("grams"), lst.get("due")])
    fname = (re.sub(r"[^A-Za-z0-9 _-]+", "", lst["name"]).strip() or "list") + ".csv"
    return fname, _csv(["name", "copies done", "copies", "priority", "status", "last outcome", "minutes", "grams", "due"], rows)


# ------------------------------------------------------------------ Collections
# collections.json {"version": 1, "collections": [{"id", "name", "items": [path, ...], "parent"?: id,
#                   "smart"?: {"tags", "formats", "path", "source", "printed", "q"}}]}
# A smart collection's items are not stored: c_view fills them from the index each time it answers.
SMART_MAX = 500


def _smart_rule(raw):
    """A smart rule from a request: the grid's filters, at least one of them set."""
    if not isinstance(raw, dict):
        raise ValidationError("A smart rule is a set of filters.")
    words = lambda k: [str(x).strip()[:80] for x in (raw.get(k) or []) if str(x).strip()][:20]  # noqa: E731
    if isinstance(raw.get("tags"), str) or isinstance(raw.get("formats"), str):
        raise ValidationError("Tags and formats are lists.")
    rule = {"tags": words("tags"), "formats": [f.lower().lstrip(".") for f in words("formats")],
            "path": str(raw.get("path") or "").strip().strip("/")[:400],
            "source": str(raw.get("source") or "").strip().strip("/")[:400],
            "printed": str(raw.get("printed") or "any"), "q": str(raw.get("q") or "").strip()[:200]}
    if rule["printed"] not in GRID_PRINTED:
        raise ValidationError("Printed is one of " + ", ".join(GRID_PRINTED) + ".")
    if not (rule["tags"] or rule["formats"] or rule["path"] or rule["source"] or rule["q"] or rule["printed"] != "any"):
        raise ValidationError("A smart collection needs at least one filter.")
    return rule


def _parents(cols):
    """{id: parent id or None}, with a parent that is not there or a loop in the file read as top level."""
    ids = {c["id"] for c in cols}
    up = {c["id"]: (c.get("parent") if c.get("parent") in ids and c["id"] != "fav" else None) for c in cols}
    for cid in list(up):
        seen, x = {cid}, up[cid]
        while x is not None:
            if x in seen:
                up[cid] = None
                break
            seen.add(x)
            x = up[x]
    return up


def _set_parent(cols, col, parent):
    if parent in (None, ""):
        col.pop("parent", None)
        return
    if col["id"] == "fav":
        raise ValidationError("Favourites stays at the top.")
    parent = str(parent)
    if not any(x["id"] == parent for x in cols):
        raise NotFound(parent)
    up, x = _parents(cols), parent
    while x is not None:
        if x == col["id"]:
            raise ValidationError("A collection can't go inside itself or one of its own collections.")
        x = up.get(x)
    col["parent"] = parent


def c_change(cid, body):
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        cols = c["collections"]
        if cid is None:
            name = str(body.get("name", "")).strip()[:80] or "New collection"
            col = {"id": secrets.token_hex(4), "name": name, "items": []}
            if body.get("smart") is not None:
                col["smart"] = _smart_rule(body["smart"])
            _set_parent(cols, col, body.get("parent"))
            cols.append(col)
        else:
            col = next((x for x in cols if x["id"] == cid), None)
            if col is None:
                raise NotFound("That collection is not there any more. Reload the page.")
            if "parent" in body:
                _set_parent(cols, col, body["parent"])
            if "smart" in body:
                if col["id"] == "fav":
                    raise ValidationError("Favourites can't be a smart collection.")
                if body["smart"] is None:
                    col.pop("smart", None)
                else:
                    col["smart"] = _smart_rule(body["smart"])
                    col["items"] = []
        if "name" in body and cid is not None and col["id"] != "fav":
            col["name"] = str(body["name"]).strip()[:80] or col["name"]
        if body.get("add"):
            if col.get("smart"):
                raise ValidationError("A smart collection fills itself from its rule.")
            p = str(body["add"]).strip("/")
            if not (catalogs.is_id(p) and catalogs.exists(p)):
                resolve(p)
            if p not in col["items"]:
                col["items"].insert(0, p)
        if body.get("remove"):
            target = str(body["remove"]).strip("/")
            col["items"] = [x for x in col["items"] if x != target]
        if body.get("delete") and col["id"] != "fav":
            up = _parents(cols).get(col["id"])
            for x in cols:          # its collections move up to its parent: nothing is lost
                if x.get("parent") == col["id"]:
                    if up is None:
                        x.pop("parent", None)
                    else:
                        x["parent"] = up
            cols.remove(col)
        COLL_STORE.save(c)
        return c_view(c)


def c_view(data, show_hidden=False):
    """collections.json as the page reads it: smart collections filled from the index, a count for each."""
    cols, printed = [], None
    for col in data.get("collections", []):
        rule = col.get("smart")
        if isinstance(rule, dict):
            if printed is None:
                printed = printed_by_path()
            try:
                g = grid(rule.get("path") or "", True, "name", rule.get("printed") or "any", rule.get("formats") or [],
                         rule.get("source") or "", rule.get("tags") or [], rule.get("q") or "", show_hidden,
                         0, SMART_MAX, printed)
                col = dict(col, items=[i["path"] for i in g["items"]], count=g["total"])
            except (NotFound, ValidationError):         # its folder is gone: an empty collection, not an error
                col = dict(col, items=[], count=0)
        else:
            col = dict(col, count=len(col.get("items") or []))
        cols.append(col)
    return dict(data, collections=cols)


# ------------------------------------------------------------------ Estimates
def estimate_start(path, scale, profile, tune=None, retry=False):
    """Start an OrcaSlicer estimate for an unsliced model or saved 3MF project."""
    if estimate is None or not estimate.configured():
        return {
            "state": "unconfigured",
            "error": "No slicer helper is set up on this install.",
            "doc": SLICER_DOC_URL,
        }
    if not estimate.available():
        return {"state": "unavailable", "doc": SLICER_DOC_URL}
    path = (path or "").strip("/")
    if ext_of(path) in CAD_EXT:
        raise ValidationError(CAD_REFUSED)
    try:
        sc = max(1.0, min(float(scale or 100), 2000.0))
    except (TypeError, ValueError):
        sc = 100.0
    raw_profile = str(profile or "everyday").strip()
    resolved = profiles.resolve(raw_profile, tune=tune, saved_presets=settings.presets())
    # Keep exact legacy Orca cache keys/presets when using standard/minis/minis02 untuned.
    legacy_untuned = raw_profile in ("standard", "minis", "minis02") and not resolved["tuned"]
    overrides = None if legacy_untuned else resolved["settings"]
    orca_prof = raw_profile if legacy_untuned else resolved["orca_profile"]
    prof_label = raw_profile if legacy_untuned else resolved["id"]
    key = f"{path}|{version_of(path)}"
    # A job for this file version, scale and profile that is already done, failed or queued answers without
    # reading the model again (the same ids submit/submit_project would work out after reading it).
    as_project = abs(sc - 100) < 0.01 and os.path.isfile(os.path.join(ROOT, path))
    if as_project and estimate.cached(estimate.job_id(key, 100, "project"), retry=bool(retry)):
        return estimate_get(estimate.job_id(key, 100, "project"))
    jid = estimate.job_id(key, sc, orca_prof, overrides=overrides, nozzle=resolved["nozzle"])
    if estimate.cached(jid, retry=bool(retry)):
        return estimate_get(jid)
    # the whole mesh is read here (what is sliced must be the file itself), so it takes its share of one memory pool
    with membudget.HEAVY.take(membudget.guess_peak(path), f"estimate {path}"), membudget.watch("estimate", path) as w:
        data = read_bytes(path)
        tris, slots, _pal = meshio.read_mesh(data, ext_of(path))
        w["faces"] = len(tris)
        multi = slots is not None and len(np.unique(slots)) > 1 and b"Metadata/project_settings.config" in data
        del data, slots, _pal
        if multi and as_project:
            jid = estimate.submit_project(
                key,
                path,
                os.path.basename(path),
                tris=tris,
                profile=orca_prof,
                overrides=overrides,
                profile_name=prof_label,
                retry=bool(retry),
            )
            del tris
            return estimate_get(jid)
        jid = estimate.submit(
            key,
            tris,
            sc,
            orca_prof,
            os.path.basename(path),
            overrides=overrides,
            nozzle=resolved["nozzle"],
            profile_name=prof_label,
            retry=bool(retry),
        )
        del tris
    return estimate_get(jid)


def estimate_get(jid):
    if estimate is None:
        return {"state": "unavailable"}
    if not isinstance(jid, str) or not EST_ID_RE.match(jid):
        raise NotFound("invalid estimate id")
    r = estimate.result(jid)
    if r is None:
        raise NotFound(jid)
    r = dict(r)
    r["id"] = jid
    r["state"] = "pending" if r.get("pending") else ("ready" if r.get("ok") else "error")
    return r


def _auto_estimate(qid, path, scale):
    if ext_of(path) not in MODEL_EXT:
        return
    profile = "standard"
    if settings.is_minis(path):
        profile = "minis02" if _fine_nozzle() else "minis"
    try:
        r = estimate_start(path, scale, profile)
        t0 = time.time()
        while r.get("state") == "pending" and time.time() - t0 < 3600:
            time.sleep(10)
            r = estimate_get(r["id"])
        if r.get("state") == "ready":
            it = next((x for x in QUEUE_STORE.load()["items"] if x["id"] == qid), None)
            if it is not None and not it.get("estimate") and float(it.get("scale", 100)) == float(scale):
                q_change(qid, {"estimate": {"grams": r.get("grams"), "minutes": r.get("minutes"), "profile": profile}})
    except NotFound:
        pass
    except Exception as e:
        log(f"auto estimate {path}: {e!r}"[:300])


# ------------------------------------------------------------------ Orientation & Send to printer (print=false upload)
_ORIENT_CHUNK = 1 << 16      # faces worked on at a time; a multiple of 8, so the packed masks line up


def orient(tris):
    """Turn a part onto the side with least overhang and good bed contact. Returns (tris, overhang_mm2, description).

    The double-precision work goes a slice of faces at a time; only each face's area and two bits per candidate side
    are kept for the whole part (see membudget.TURN_BYTES_PER_FACE). The areas are kept so that every sum adds the same numbers in the same order as
    working on the whole mesh at once would: the chosen side must not depend on the slicing."""
    t = np.asarray(tris)
    count = len(t)
    slices = [slice(i, min(i + _ORIENT_CHUNK, count)) for i in range(0, count, _ORIENT_CHUNK)]

    def faces(sl):
        c = t[sl].astype(np.float64)
        cr = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
        return c, cr, np.linalg.norm(cr, axis=1) / 2

    def normals(cr, ar):
        ok = ar > 1e-9
        n = np.zeros_like(cr)
        n[ok] = cr[ok] / (2 * ar[ok, None])
        return n, ok

    # the area facing each way, in steps of 1/50: one cell for every rounded normal from (-50,-50,-50) to (50,50,50)
    area = np.empty(count)
    facing = np.zeros(101 ** 3)
    for sl in slices:
        _c, cr, ar = faces(sl)
        area[sl] = ar
        n, ok = normals(cr, ar)
        key = np.clip(np.round(n[ok] * 50).astype(np.int64), -50, 50) + 50
        np.add.at(facing, (key[:, 0] * 101 + key[:, 1]) * 101 + key[:, 2], ar[ok])
    cells = np.flatnonzero(facing)
    w = facing[cells]
    cands = [np.array(v, float) for v in ((0, 0, -1), (0, 0, 1), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0))]
    for i in np.argsort(-w)[:8]:
        v = (np.array(np.unravel_index(cells[i], (101, 101, 101))) - 50) / 50.0
        if np.linalg.norm(v) > 0.5:
            cands.append(v / np.linalg.norm(v))
    del facing

    def rot_to_down(d):
        a, b = d / np.linalg.norm(d), np.array([0.0, 0.0, -1.0])
        v, c = np.cross(a, b), float(np.dot(a, b))
        if np.linalg.norm(v) < 1e-9:
            return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
        vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
        return np.eye(3) + vx + vx @ vx * (1 / (1 + c))

    rots = [rot_to_down(d) for d in cands]
    ups = [R.T[:, 2] for R in rots]
    low, high = np.full(len(rots), np.inf), np.full(len(rots), -np.inf)
    for sl in slices:
        verts = t[sl].astype(np.float64).reshape(-1, 3)
        for k, up in enumerate(ups):
            vz = verts @ up
            low[k], high[k] = np.minimum(low[k], vz.min()), np.maximum(high[k], vz.max())

    on_bed = np.zeros((len(rots), (count + 7) // 8), np.uint8)      # one bit a face: flat on the bed ...
    hangs = np.zeros_like(on_bed)                                   # ... or hanging over it
    for sl in slices:
        c, cr, ar = faces(sl)
        n, _ok = normals(cr, ar)
        cen = c.mean(1)
        cut = slice(sl.start // 8, (sl.stop + 7) // 8)
        for k, up in enumerate(ups):
            nz, z = n @ up, cen @ up - low[k]
            on_bed[k, cut] = np.packbits((nz < -0.985) & (z < 0.15))
            hangs[k, cut] = np.packbits((nz < -0.707) & (z >= 0.15))

    def area_of(bits):
        return area[np.unpackbits(bits, count=count).view(bool)].sum()

    best = as_is = None
    for k, R in enumerate(rots):
        contact, over = area_of(on_bed[k]), area_of(hangs[k])
        h = high[k] - low[k]
        score = over - 0.25 * min(contact, 4000) + 0.01 * h + (500 if contact < 30 else 0)
        if k == 0:
            as_is = score           # the first candidate is the part as the file has it
        if best is None or score < best[0] - 1e-6:
            best = (score, R, contact)
    del on_bed, hangs

    if as_is <= best[0] + max(50.0, 0.1 * abs(best[0])):
        out, how = np.asarray(tris, dtype=np.float32), "as the file has it"
    else:
        out = np.empty((count, 3, 3), np.float32)
        for sl in slices:
            out[sl] = (t[sl].astype(np.float64).reshape(-1, 3) @ best[1].T).reshape(-1, 3, 3)
        how = f"turned onto its flattest side ({best[2]:.0f} mm² on the bed)"

    t = out         # faces() reads the turned part from here on
    zmin = min((float(out[sl, :, 2].min()) for sl in slices), default=0.0)
    steep = np.zeros(count, bool)
    for sl in slices:
        c, cr, ar = faces(sl)
        area[sl] = ar
        nz = np.where(ar > 1e-9, cr[:, 2] / np.maximum(2 * ar, 1e-12), 0)
        steep[sl] = (nz < -0.9) & (c.mean(1)[:, 2] - zmin >= 0.15)
    return out, float(area[steep].sum()), how


def _layout(tris, arranged, designer_support):
    """How a part that is not a figure goes on the bed -> (tris, extra settings, description). A saved slicer
    project (arranged) is never turned and gets supports only when it has them on: someone already laid it out,
    and holes and bridges look like overhang to orient(). A plain model is turned onto its best side."""
    on = ["enable_support=1", "support_type=tree(auto)"]
    if arranged:
        if str(designer_support) == "1":
            return tris, on, "as the project has it, tree supports (the project has them on)"
        return tris, [], "as the project has it"
    tris, over, how = orient(tris)
    if over > 300:
        return tris, on, how + f", tree supports for {over:.0f} mm² of overhang"
    return tris, [], how


def _hexdist(a, b):
    try:
        x = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
        y = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
        return sum((p - q) ** 2 for p, q in zip(x, y)) ** 0.5
    except (ValueError, TypeError, IndexError):
        return 1e9


def _spool_row(hx):
    try:
        rows = [r for r in FILAMENT_STORE.parse()[0] if r.get("hex") not in (None, "rainbow")]
        near = min(rows, key=lambda r: _hexdist(r["hex"], hx), default=None)
        if near and _hexdist(near["hex"], hx) < 40:
            return dict(near, colour=re.sub(r"\s*\(.*?\)", "", near.get("colour", "")).strip()[:30])
    except Exception:
        pass
    return {}


def send_plan(item):
    path = item["path"]
    if ext_of(path) not in MODEL_EXT:
        raise ValidationError("This is a pack of several models. Open it and add the one you want.")
    cols = [c for c in item.get("colours") or [] if c.get("hex") and c["hex"] != "rainbow"]
    if len({c["hex"].upper() for c in cols}) > 1:
        raise ValidationError("This one has several colours, which Send to printer can't do." + _ask_hint())
    if not settings.is_filed(path):
        raise ValidationError("This file has not been filed yet. Give it a place first under Home, New uploads.")
    figure = settings.is_minis(path)
    profile = "minis" if figure else "standard"
    loaded = printer_loaded().get("heads") or []
    want = cols[0] if cols else None
    head, preset, is_loaded = 1, "Snapmaker PLA SnapSpeed @U1", False
    if want:
        near = sorted((h for h in loaded if h.get("hex")), key=lambda h: _hexdist(h["hex"], want["hex"]))
        if near and _hexdist(near[0]["hex"], want["hex"]) < 30:
            head = near[0]["head"]
            is_loaded = True
        else:
            free = [h["head"] for h in loaded if not h.get("present")]
            head = free[0] if free else 1
        text = " ".join(str(want.get(k, "")) for k in ("material", "finish", "brand", "colour")).lower()
        preset = next(p for rx, p in SPOOL_PRESET if re.search(rx, text) or rx == "pla")
    elif loaded:
        h1 = loaded[0]
        text = f"{h1.get('type', '')} {h1.get('sub', '')}".lower()
        preset = next(p for rx, p in SPOOL_PRESET if re.search(rx, text) or rx == "pla")
        is_loaded = True
        row = _spool_row(h1.get("hex") or "")
        want = {"hex": h1.get("hex") or "", "colour": row.get("colour") or "head 1", "brand": row.get("brand", "")}

    if _fine_nozzle(head):
        # this head has the 0.2 mm nozzle: figures get the 0.08 mm profile and the 0.2 filament presets
        if not figure:
            raise ValidationError(f"Head {head} has the 0.2 mm nozzle, which is for figures." + _ask_hint())
        if "TPU" in preset:
            raise ValidationError("TPU can't go through the 0.2 mm nozzle." + _ask_hint())
        profile, preset = "minis02", preset + " 0.2 nozzle"

    disk, _inner = resolve(path)
    src = sources.split(path)[0]        # an extra source is only read: like a read-only library, a category gets it
    rel_disk = path.strip("/") if src else os.path.relpath(disk, ROOT).replace(os.sep, "/")
    pdir = rel_disk.rsplit("/", 1)[0] if "/" in rel_disk else ""
    parts = pdir.split("/")
    if "source" in parts:
        pdir = "/".join(parts[:parts.index("source")])
    title = re.sub(r'[\\/:*?"<>|]', "", item.get("title") or stem_of(path)).strip().lstrip(".")[:60] or "Print"
    lib = {"path": src["name"], "label": src["name"]} if src else settings.protected_for(pdir)
    if lib is not None:      # made from a read-only library: the project goes to a category instead
        if title.lower() == lib["label"].lower():
            title = "Print"
        pdir = f"{settings.projects_category(lib)}/{title}"
    cname = re.sub(r'[\\/:*?"<>|]', " ", (want or {}).get("colour") or "colour").strip() or "colour"
    slug = lambda s: re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")  # noqa: E731
    scale = float(item.get("scale") or 100)
    sz = "" if abs(scale - 100) < 0.05 else f" {scale:g}%"
    gcode = (slug(f"{title}{sz} {cname}") or "print")[:110] + "_SMOOTH.gcode"
    pname = f"{title}{sz} {cname.lower()} (U1 slot {head}, SMOOTH plate).3mf"
    return {
        "profile": profile,
        "figure": figure,
        "head": head,
        "preset": preset,
        "colour": (want or {}).get("hex", ""),
        "gcode": gcode,
        "project_dir": pdir,
        "project_name": pname,
        "colour_name": cname,
        "loaded": is_loaded,
        "cool": "creality" in str((want or {}).get("brand", "")).lower() and "SnapSpeed" in preset,
    }


def q_send(qid):
    with send_lock:
        return _q_send(qid)


def _q_send(qid):
    if not PRINTER_URL:
        raise ValidationError("No printer is set up. Add the printer's address to send jobs to it.", code="no_printer")
    if estimate is None or not estimate.configured():
        raise ValidationError(
            f"Send to printer needs a slicer helper, which is not set up on this install. See {SLICER_DOC_URL} to set one up."
            + _ask_hint(),
            code="no_slicer",
        )
    if not estimate.supports_send():
        raise ValidationError(
            "Send to printer is turned off on this site (PRINTS_SEND=0). Estimates work, and you can slice and send in OrcaSlicer."
            + _ask_hint(),
            code="send_unsupported",
        )
    if not estimate.available():
        raise ValidationError("The slicer helper is not answering right now. Check that it is running, then try again." + _ask_hint())
    item = next((x for x in QUEUE_STORE.load()["items"] if x["id"] == qid), None)
    if item is None:
        raise NotFound("That is not there any more. Reload the page.")
    if item.get("status") == "printed":
        raise ValidationError("This one is already printed. Queue it again to reprint it.")
    sd = item.get("sending")
    if sd and time.time() - sd.get("t0", 0) < 1800:
        return item
    plan = send_plan(item)
    scale = float(item.get("scale") or 100)
    # the whole mesh is read here and sent as it is, so it takes its share of one memory pool until it is handed on;
    # a part that is not a figure is also turned onto its best side (orient)
    turn = not plan["figure"] and plan["profile"] != "minis02"
    with membudget.HEAVY.take(membudget.guess_peak(item["path"], turn), f"send {item['path']}"), \
            membudget.watch("send", item["path"]) as w:
        return _send_mesh(qid, item, plan, scale, w)


def _send_mesh(qid, item, plan, scale, w):
    designer_support = None
    arranged = False        # a saved slicer project: someone already laid it out and chose its supports
    data = read_bytes(item["path"])
    ext = ext_of(item["path"])
    tris, slots, _pal = meshio.read_mesh(data, ext)
    w["faces"] = len(tris)
    if len(tris) > estimate.MAX_FACES:
        raise config.ModelTooBig(membudget.TOO_BIG_MSG)      # the helper would refuse it after all the work
    if not plan["figure"] and ext == ".3mf":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                designer_support = json.loads(z.read("Metadata/project_settings.config")).get("enable_support")
                arranged = True
        except Exception:
            designer_support = None
    del data

    if slots is not None and len(np.unique(slots)) > 1:
        raise ValidationError("This file is painted in several colours, which Send to printer can't do." + _ask_hint())
    del slots, _pal
    tris = np.asarray(tris, dtype=np.float32)
    if not tris.flags.writeable:
        tris = tris.copy()
    tris *= np.float32(scale / 100.0)      # in place: the same numbers as a scaled copy, without a second mesh
    how = "as modelled (figure)"
    sets = ["curr_bed_type=High Temp Plate"]
    if plan["cool"]:
        sets += ["nozzle_temperature=215,215,215,215", "nozzle_temperature_initial_layer=215,215,215,215"]
    if plan["profile"] == "minis02":
        pass  # the 0.2 mm preset already has supports on the model, fused feet and no brim
    elif plan["figure"]:
        sets += [
            "support_on_build_plate_only=0", "support_bottom_z_distance=0.01",
            "support_top_z_distance=0.24", "sparse_infill_density=15%", "brim_type=no_brim",
        ]
    else:
        tris, more, how = _layout(tris, arranged, designer_support)
        sets += more
    ext_mm = np.ptp(tris.reshape(-1, 3), axis=0)
    if ext_mm[0] > BED[0] - 2 or ext_mm[1] > BED[1] - 2 or ext_mm[2] > BED[2]:
        raise ValidationError(f"Too big for the printer at this size ({ext_mm[0]:.0f} × {ext_mm[1]:.0f} × {ext_mm[2]:.0f} mm).")

    if not config.SEND_DRY:
        os.makedirs(os.path.join(ROOT, plan["project_dir"]), exist_ok=True)
    jid = estimate.submit_send(tris, plan["profile"], item.get("title") or stem_of(item["path"]), dict(plan, set=sets))
    del tris
    rep = next((h for h in (printer_loaded().get("heads") or []) if h.get("head") == plan["head"]), None)
    rep = spoolmatch.head_report(rep) if plan["loaded"] and rep and rep.get("present") else None
    chosen = headspool.sent_spool(rep, plan["head"], spool_rows()[0]) if rep else None
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        it = next(x for x in q["items"] if x["id"] == qid)
        it["sending"] = {
            "job": jid, "t0": time.time(), "head": plan["head"], "how": how,
            "preset": plan["preset"], "colour": plan["colour_name"], "loaded": plan["loaded"],
            "hex": plan["colour"],
        }
        if rep:
            it["sending"]["report"] = rep       # what the head said it holds: its spool takes the grams
        if chosen:
            it["sending"]["spool"] = chosen     # the spool the person said is on that head: it takes them first
        QUEUE_STORE.save(q)
        item = it
    threading.Thread(target=_send_watch, args=(qid, jid), daemon=True).start()
    log(f"send {qid} -> {jid} head {plan['head']} {plan['profile']} {how}")
    return item


def _send_watch(qid, jid):
    if jid in SENDS:
        return
    SENDS[jid] = True
    try:
        t0 = time.time()
        r = None
        while time.time() - t0 < 3600:
            r = estimate.result(jid)
            if r and not r.get("pending"):
                break
            time.sleep(5)
        with QUEUE_STORE.lock:
            q = QUEUE_STORE.load()
            it = next((x for x in q["items"] if x["id"] == qid), None)
            if it is not None and (it.get("sending") or {}).get("job") not in (None, jid):
                return
            sd = (it or {}).pop("sending", None) if it else None
            if it is not None and r and r.get("ok") and not r.get("dry") and HEX_RE.match(str((sd or {}).get("hex") or "")):
                it["sent_hex"] = sd["hex"].upper()      # the colour it went out in: its spool loses the grams
                if sd.get("report"):
                    it["sent_head"] = sd["report"]      # and the head it went to: the spool is matched on it
                else:
                    it.pop("sent_head", None)
                if sd.get("spool"):
                    it["sent_spool"] = sd["spool"]      # the spool chosen for that head, before any matching
                else:
                    it.pop("sent_spool", None)
            if it is not None:
                QUEUE_STORE.save(q)
        if it is None:
            return
        sd = sd or {}
        if r and r.get("ok") and r.get("dry"):
            h, m = divmod(int(r.get("minutes") or 0), 60)
            q_change(qid, {
                "info": f"Trial send: sliced only, nothing went to the printer (this site has PRINTS_SEND=dry) · "
                        f"head {r.get('head')}, {sd.get('colour', '')}, {sd.get('preset', '').replace(' @U1', '')} · "
                        f"{sd.get('how', '')} · {r['grams']} g, {h} h {m:02d} m",
            })
        elif r and r.get("ok"):
            h, m = divmod(int(r.get("minutes") or 0), 60)
            need = "" if sd.get("loaded", True) else f" (NOT loaded: put it in head {r['head']} first)"
            info = (
                f"On the printer as {r['gcode']} (not started) · head {r['head']}, {sd.get('colour', '')}{need}, "
                f"{sd.get('preset', '').replace(' @U1', '')} · "
                f"{PROFILE_LABEL.get(r.get('profile'), '0.20 mm standard')}, smooth plate · "
                f"{sd.get('how', '')} · {r['grams']} g, {h} h {m:02d} m · project saved as {r['project']}"
            )
            q_change(qid, {
                "status": "uploaded",
                "gcode": r["gcode"],
                "info": info,
                "estimate": {"grams": r["grams"], "minutes": r["minutes"], "profile": r.get("profile")},
                "log": "Sent to the printer from the site.",
            })
        else:
            err = (r or {}).get("error") or "timed out waiting to prepare the job"
            q_change(qid, {"log": f"Send to printer failed: {err}"})
    except Exception:
        traceback.print_exc()
    finally:
        SENDS.pop(jid, None)


def resume_sends():
    for it in QUEUE_STORE.load()["items"]:
        sd = it.get("sending")
        if sd and sd.get("job"):
            threading.Thread(target=_send_watch, args=(it["id"], sd["job"]), daemon=True).start()
