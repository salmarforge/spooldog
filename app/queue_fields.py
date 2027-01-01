"""The fields of a queue item: checking and setting them, its status and its outcomes."""
import os
import time

import numpy as np

import catalogs
import membudget
import meshio
import settings
import versions
from config import HEX_RE, IMAGE_EXT, STATUSES, ext_of, log, AppError, ValidationError
from library import INDEX_WAKE, read_bytes, resolve, version_of
from queue_spools import _give_back, _spools_of, _use_spool


# ------------------------------------------------------------------ Queue helpers & CRUD

PICTURE_REFUSED = "A picture can't be printed. Queue the model it belongs to."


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
        if p != item.get("path") and ext_of(p) in IMAGE_EXT:
            raise ValidationError(PICTURE_REFUSED)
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
        if agent is not None and item.get("ask") and item.get("path") not in (None, p):
            _link_made(p, item["path"], item["ask"].get("t", ""))
        if item.get("path") != p:
            item.pop("plate", None)     # the plate number was the old file's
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
        est = {k: body["estimate"][k] for k in ("grams", "minutes", "profile", "colours", "plates") if k in body["estimate"]}
        for k in ("grams", "minutes"):      # the totals add these up: one that is no number would break every page
            if k in est and type(est[k]) not in (int, float):
                est[k] = _num(est[k])
            if k in est and _num(est[k]) is None:
                del est[k]
        item["estimate"] = est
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


def _link_made(path, of, asked):
    """An assistant put a file on the job that was written since it was asked: it was made from the job's file."""
    try:
        if os.path.getmtime(resolve(path)[0]) >= time.mktime(time.strptime(asked, "%Y-%m-%d %H:%M")):
            versions.link(path, of, "assistant", keep=True)
    except (OSError, ValueError, AppError):
        pass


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
        return round(float(v), 1) if v not in (None, "") and 0 <= float(v) < 1e7 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _tick(item, n):
    """Copies done +n (or -n); the item is Printed when all its copies are, and no longer Printed when one is taken back."""
    copies = int(item.get("copies", 1))
    item["copies_done"] = max(0, min(int(item.get("copies_done", 0)) + n, copies))
    if item["copies_done"] >= copies:
        _set_status(item, "printed")
    elif item.get("status") == "printed":
        _set_status(item, "uploaded" if item.get("gcode") else "queued")


def marked_for(item, end):
    """The oldest copy marked by hand that a printer job ending at `end` is: marked once that job was over (a minute
    early at most), and the job ended after the item was added. None when the job is another print."""
    try:
        if end < time.mktime(time.strptime(item.get("added", ""), "%Y-%m-%d %H:%M")):
            return None
        return next((m for m in item.get("marked", []) if m["at"] >= end - 60), None)
    except (TypeError, ValueError):
        return None


def settle(item, mark):
    """The job of a marked copy was read: no further copy. One marked by the status menu is now counted."""
    if mark in item.get("marked", []):
        item["marked"].remove(mark)
        if mark["hand"] == "menu":
            item["copies_done"] = min(int(item.get("copies_done", 0)) + 1, int(item.get("copies", 1)))
        if int(item.get("copies_done", 0)) >= int(item.get("copies", 1)):
            _set_status(item, "printed")


def _book_by_hand(item, body, was_done, was_status):
    """Copies marked with +1 or the status menu take their grams off a spool as "How did it end?" does; taking the
    mark back gives them back. A log entry is kept only for a copy that took something, under "hand"; every marked
    copy is noted under "marked" until the printer's job for it is read."""
    log_ = item.setdefault("log", [])
    done, printed = int(item.get("copies_done", 0)), item.get("status") == "printed"

    def take_back(entry):
        _give_back(entry)
        if not _spools_of(entry):       # else Spoolman did not take it back: kept, to try again
            log_.remove(entry)

    def book(n, hand):
        at = time.time()
        for _ in range(n):
            item["marked"] = (item.get("marked", []) + [{"at": at, "hand": hand}])[-100:]
            entry = {"t": time.strftime("%Y-%m-%d %H:%M"), "note": _BY_HAND["printed"], "outcome": "printed",
                     "hand": hand, "at": at}
            _use_spool(item, entry)
            if _spools_of(entry):
                log_.append(entry)

    def unmark(n, hands):
        for m in [m for h in hands for m in reversed(item.get("marked", [])) if m["hand"] == h][:n]:
            item["marked"].remove(m)

    def mine(hand):
        return [e for e in reversed(log_) if e.get("hand") == hand and e.get("outcome") == "printed"]

    if "done" in body or "copies_done" in body:
        if done > was_done and was_status != "printed":
            book(done - was_done, "+1")
        for entry in (mine("+1") + mine("menu"))[:max(0, was_done - done)]:
            take_back(entry)
        unmark(max(0, was_done - done), ("+1", "menu"))
    if "status" in body and printed != (was_status == "printed"):
        if printed:
            counted = sum(e.get("outcome") == "printed" for e in log_)
            book(int(item.get("copies", 1)) - max(done, counted), "menu")
        else:
            for entry in mine("menu"):
                take_back(entry)
            unmark(len(item.get("marked", [])), ("menu",))


def _clean_used(u):
    """What a printer job took, as jobgrams.work_out() says it; None when it is not there."""
    if not isinstance(u, dict):
        return None
    slots = u.get("slots")
    if isinstance(slots, list):
        slots = [{"slot": s.get("slot") if isinstance(s.get("slot"), int) else None, "g": _num(s.get("g")) or 0,
                  "hex": str(s.get("hex") or "")[:9], "material": str(s.get("material") or "")[:20],
                  "spool": s.get("spool") if isinstance(s.get("spool"), dict) else None}
                 for s in slots[:16] if isinstance(s, dict)]
    else:
        slots = None
    return {"known": bool(u.get("known")), "slots": slots, **{k: _num(u.get(k)) for k in ("layer", "layers", "mm")}}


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
            # A printer job's filament was used whatever the person calls the result: what it took stays off.
            by_job = bool(last.get("job"))
            if o == "printed" and not _spools_of(last) and not (by_job and last.get("used_g") is not None):
                _use_spool(item, last)
            elif last["outcome"] == "printed" and _spools_of(last) and not by_job:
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
    elif o == "printed":        # marked like +1, so the printer's job for it is not counted again
        entry.update(hand="+1", at=time.time())
        item["marked"] = (item.get("marked", []) + [{"at": entry["at"], "hand": "+1"}])[-100:]
    used = _clean_used(body.get("used")) if job else None
    mark = marked_for(item, body.get("end")) if job and o == "printed" else None
    hand = mark and next((e for e in log_ if e.get("hand") == mark["hand"] and e.get("at") == mark["at"]), None)
    if hand:        # the job's own figures replace what the mark took; unknown ones leave it as it is
        if used is None or used["known"]:
            _give_back(hand)
        entry.update({k: hand[k] for k in ("spool", "spools", "loose_g") if k in hand})
        log_.remove(hand)
    # changed by hand before the job was read: the person's word stays, the job's filament still comes off
    said = hand["outcome"] if hand else o
    # one marked failed by hand used an unknown amount: nothing is taken
    if (used is not None or o == "printed") and not _spools_of(entry):
        words = _use_spool(item, entry, used)
        if words:
            entry["note"] = f"{entry['note'].rstrip('.')}. {words}"[:1000]
    if said != o:
        entry.update(outcome=said, note=f"{entry['note']} Changed to {said} by hand."[:1000])
    log_.append(entry)
    item["outcome"] = said
    if said != o:
        item["marked"].remove(mark)
    elif mark:
        settle(item, mark)
    elif o == "printed":
        _tick(item, 1)
