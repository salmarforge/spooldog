"""Spools and the queue: which spool a job uses, grams left, and what is short."""
import re

import spoolman
import spoolmatch
from config import HEX_RE, log
from store import FILAMENT_STORE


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
