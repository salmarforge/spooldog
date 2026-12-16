"""Spoolman, the open-source spool tracker, as an optional second source for the filament numbers.

With an address set (Setup, or PRINTS_SPOOLMAN_URL before anything is saved) the Filaments page, the queue's
spool warnings and stock lines read the spools from Spoolman, and a printed job's grams go to it (unless the
printer already tells Spoolman what it used). When Spoolman does not answer, everything uses the filament list.

Standard-library HTTP only, 5 s timeouts, a read-through cache of about 60 s.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import settings
from config import log
from store import LOW_G, split_hex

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


def _get_spools(base):
    data = _call(base, "GET", "/api/v1/spool")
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


def _row(s):
    """One Spoolman spool as a filament-list row (the same fields the page and the queue use)."""
    f = s.get("filament") or {}
    vendor = (f.get("vendor") or {}).get("name") or ""
    hx, hx2 = split_hex(f.get("color_hex") or "")
    if hx is None:
        multi = str(f.get("multi_color_hexes") or "").split(",")
        hx, hx2 = split_hex("/".join(multi[:2]))
    try:
        left = s.get("remaining_weight")
        left = None if left is None else max(0, int(round(float(left))))
    except (TypeError, ValueError):
        left = None
    row = {
        "colour": f.get("name") or (f.get("material") or "Spool"),
        "hex": hx or "#808080",
        "material": f.get("material") or "",
        "finish": "",
        "brand": vendor,
        "spool": f"#{s.get('id')}",
        "status": "have",
        "notes": str(s.get("comment") or "")[:120],
        "left (g)": "" if left is None else str(left),
        "left_g": left,
        "out": left == 0,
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
    """(rows, "") from Spoolman (archived spools left out), or (None, plain reason) when it is off or did not
    answer. Cached for about 60 s per address; a failure is cached too, so a dead address costs one wait a minute."""
    base = url()
    if not base:
        return None, ""
    with _lock:
        c = _cache
        if not fresh and c["url"] == base and time.time() - c["at"] < CACHE_S:
            return ([dict(r) for r in c["rows"]] if c["rows"] is not None else None), c["msg"]
        try:
            rows = [_row(s) for s in _get_spools(base) if isinstance(s, dict) and not s.get("archived")]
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
