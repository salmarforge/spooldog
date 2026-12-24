"""Spoolman, the open-source spool tracker, as an optional second source for the filament numbers.

With an address set (Setup, or PRINTS_SPOOLMAN_URL before anything is saved) the Filaments page, the queue's
spool warnings and stock lines read the spools from Spoolman, a weighing and marking a spool used up go to it, and
a printed job's grams go to it (unless the printer already tells Spoolman what it used). When Spoolman does not
answer, everything uses the filament list.

Standard-library HTTP only, 5 s timeouts, a read-through cache of about 60 s.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import settings
from costs import money, per_gram
from config import ValidationError, log
from store import FILAMENT_STORE, LOW_G, left_grams, split_hex

TIMEOUT = 5
CACHE_S = 60
_lock = threading.Lock()
_cache = {"url": None, "at": 0.0, "rows": None, "msg": ""}


def url():
    """The Spoolman address in use, "" when off."""
    return settings.spoolman()["url"]


def tracks_prints():
    return settings.spoolman()["tracks"]


def _call(base, method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method,
                                 headers={"Accept": "application/json", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read(4_000_000) or b"null")


def _why(e, base):
    """A plain reason for a failed call."""
    if isinstance(e, urllib.error.HTTPError):
        return f"Spoolman at that address answered with an error ({e.code})"
    if isinstance(e, (TimeoutError,)) or "timed out" in str(e):
        return f"no answer from that address within {TIMEOUT} s"
    if isinstance(e, urllib.error.URLError):
        return f"could not reach that address ({getattr(e, 'reason', e)})"
    if isinstance(e, ValueError):
        return "that address answered, but not like Spoolman does"
    return f"could not reach that address ({e})"


def _get_spools(base, archived=False):
    data = _call(base, "GET", "/api/v1/spool" + ("?allow_archived=true" if archived else ""))
    if not isinstance(data, list):
        raise ValueError("not a list of spools")
    return data


def test(base):
    """Setup's Test button: {"ok", "spools", "message"} or {"ok": False, "message"}. Never raises."""
    base = str(base or "").strip()
    if not base:
        return {"ok": False, "message": "Type Spoolman's address first."}
    if not base.lower().startswith(("http://", "https://")):
        return {"ok": False, "message": "The address starts with http:// or https://"}
    try:
        n = len([s for s in _get_spools(base) if isinstance(s, dict) and not s.get("archived")])
    except Exception as e:
        return {"ok": False, "message": _why(e, base)}
    return {"ok": True, "spools": n, "message": f"Spoolman answered: {n} spool{'' if n == 1 else 's'}"}


def _obj(v):
    return v if isinstance(v, dict) else {}


def _text(v):
    """A text field as Spoolman sent it: a number becomes text, anything else that is not text is left out."""
    return str(v) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def _empty_of(s):
    """What Spoolman says an empty version of this spool weighs: the spool's own weight, then its filament type's,
    then its maker's. (grams, "spool" | "maker"), or (None, "") when none of them says."""
    f = _obj(s.get("filament"))
    own = (s.get("spool_weight"), f.get("spool_weight"), _obj(f.get("vendor")).get("empty_spool_weight"))
    for i, v in enumerate(own):
        g = left_grams(v)
        if g is not None:
            return g, "spool" if i == 0 else "maker"
    return None, ""


def _row(s):
    """One Spoolman spool as a filament-list row (the same fields the page and the queue use)."""
    f = _obj(s.get("filament"))
    vendor = _text(_obj(f.get("vendor")).get("name"))
    material = _text(f.get("material"))
    archived = bool(s.get("archived"))
    hx, hx2 = split_hex(_text(f.get("color_hex")))
    if hx is None:
        multi = _text(f.get("multi_color_hexes")).split(",")
        hx, hx2 = split_hex("/".join(multi[:2]))
    left = left_grams(s.get("remaining_weight"))
    empty, src = _empty_of(s)
    price = money(s.get("price") if s.get("price") is not None else f.get("price"))
    price_g = left_grams(s.get("initial_weight") or f.get("weight")) or None
    row = {
        "price": price,
        "price_g": price_g,
        "per_g": per_gram(price, price_g),
        "colour": _text(f.get("name")) or material or "Spool",
        "hex": hx or "#808080",
        "material": material,
        "finish": "",
        "brand": vendor,
        "spool": f"#{s.get('id')}",
        "status": "out" if archived else "have",
        "notes": _text(s.get("comment"))[:120],
        "left (g)": "" if left is None else str(left),
        "left_g": left,
        "empty (g)": "" if empty is None else str(empty),
        "empty_g": empty,
        "empty_hint": None if empty is None else {"g": empty, "from": src},
        "weighed": None,            # Spoolman keeps no record of a weighing; its answer carries what it found
        "out_on": None,
        "out": archived,      # a spool counted down to nothing is not used up by itself; the page offers that
        "low": left is not None and left < LOW_G,
        "spoolman_id": s.get("id"),
        "readonly": True,
    }
    if hx is None:
        row["nocolour"] = True
        row["notes"] = (row["notes"] + " (no colour set in Spoolman)").strip()
    if hx2:
        row["hex2"] = hx2
    return row


def spools(fresh=False):
    """(rows, "") from Spoolman (a used-up one included, as an out row), or (None, plain reason) when it is off or
    did not answer. Cached for about 60 s per address; a failure is cached too, so a dead address costs one wait a
    minute."""
    base = url()
    if not base:
        return None, ""
    with _lock:
        c = _cache
        if not fresh and c["url"] == base and time.time() - c["at"] < CACHE_S:
            return ([dict(r) for r in c["rows"]] if c["rows"] is not None else None), c["msg"]
        try:
            rows = [_row(s) for s in _get_spools(base, archived=True) if isinstance(s, dict)]
            msg = ""
        except Exception as e:
            log(f"spoolman: {_why(e, base)}")
            rows, msg = None, "Spoolman didn't answer; showing your filament list"
        c.update(url=base, at=time.time(), rows=rows, msg=msg)
        return ([dict(r) for r in rows] if rows is not None else None), msg


def forget():
    with _lock:
        _cache.update(url=None, at=0.0, rows=None, msg="")


def use(spool_id, grams):
    """Take grams off one Spoolman spool (negative gives them back). True when Spoolman took it."""
    base = url()
    if not base or spool_id is None:
        return False
    try:
        _call(base, "PUT", f"/api/v1/spool/{urllib.parse.quote(str(spool_id))}/use", {"use_weight": float(grams)})
    except Exception as e:
        log(f"spoolman: spool {spool_id} not updated: {_why(e, base)}")
        return False
    finally:
        forget()
    return True


def _patch(base, spool_id, body):
    return _call(base, "PATCH", f"/api/v1/spool/{urllib.parse.quote(str(spool_id))}", body)


def _find(base, spool_id):
    """The Spoolman spool a filament call means, as Spoolman has it (archived ones included), or None."""
    for s in _get_spools(base, archived=True):
        if isinstance(s, dict) and str(s.get("id")) == str(spool_id):
            return s
    return None


def _weigh(base, spool, body):
    """Weigh a Spoolman spool: the scale's weight less the empty spool's becomes its remaining weight there.
    The empty weight comes from Spoolman itself (the spool, its filament type, its maker) unless the call gives
    one, in which case Spoolman is told it. Returns what the weighing found."""
    sid = spool.get("id")
    gross = left_grams(body.get("gross"))
    if gross is None or body.get("gross") in (None, ""):
        raise ValidationError("Put the weight off the scale in grams.")
    given = body.get("empty")
    empty = left_grams(given)
    if given not in (None, "") and empty is None:
        raise ValidationError("An empty spool's weight is a whole number of grams.")
    if empty is None:
        empty, _ = _empty_of(spool)
    if empty is None:
        raise ValidationError("How much does the empty spool weigh?")
    if gross < empty:
        raise ValidationError("That is lighter than the empty spool, so nothing is left on it.")
    was = left_grams(spool.get("remaining_weight"))
    if left_grams(spool.get("spool_weight")) != empty:
        _patch(base, sid, {"spool_weight": float(empty)})      # the scale's tare, so Spoolman subtracts the same
    sp = _call(base, "PUT", f"/api/v1/spool/{urllib.parse.quote(str(sid))}/measure", {"weight": float(gross)})
    left = left_grams(sp.get("remaining_weight")) if isinstance(sp, dict) else None
    left = gross - empty if left is None else left
    return {"left_g": left, "was_g": was, "drift_g": None if was is None else left - was}


def _save(base, spool, body):
    """Change what Spoolman can change on one spool: used up (archived) or back in the box, its empty weight, and
    its note. The rest of a spool (its colour, material, name) belongs to the filament type, which is Spoolman's."""
    sid, out = spool.get("id"), {}
    r = body.get("row") or {}
    if "status" in r and bool(spool.get("archived")) != (str(r.get("status") or "").strip().lower() == "out"):
        out["archived"] = str(r.get("status") or "").strip().lower() == "out"
    if "empty_g" in r:
        g = left_grams(r["empty_g"])
        if g is None and r["empty_g"] not in (None, ""):
            raise ValidationError("An empty spool's weight is a whole number of grams.")
        if left_grams(spool.get("spool_weight")) != g:
            out["spool_weight"] = None if g is None else float(g)
    if "notes" in r and str(r.get("notes") or "")[:120] != str(spool.get("comment") or ""):
        out["comment"] = str(r.get("notes") or "")[:120]
    if out:
        _patch(base, sid, out)


def edit(body):
    """The Filaments page's changes, through Spoolman instead of the filament list: a weighing and a spool marked
    used up or back. Returns (rows, mtime, what a weighing found or None), in the same shape as the list's own
    edits; anything Spoolman can't do answers in plain words."""
    base = url()
    if not base:
        raise ValidationError("Set Spoolman's address first.")
    if body.get("op") not in ("weigh", "save"):
        raise ValidationError("Spoolman spools are added and removed in Spoolman.")
    try:
        spool = _find(base, body.get("spoolman_id"))
    except Exception as e:
        raise ValidationError(f"Spoolman didn't answer: {_why(e, base)}")
    if spool is None:
        raise ValidationError("That spool is not in Spoolman any more.")
    info = None
    try:
        if body.get("op") == "weigh":
            info = _weigh(base, spool, body)
        else:
            _save(base, spool, body)
    except ValidationError:
        raise
    except Exception as e:
        raise ValidationError(f"Spoolman didn't answer: {_why(e, base)}")
    finally:
        forget()
    rows, _msg = spools(fresh=True)
    return (rows or []), FILAMENT_STORE.parse()[1], info
