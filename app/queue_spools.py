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


def _spools_of(entry):
    """The spools a print came off: the entry's list, or the one spool an older entry names."""
    got = (entry or {}).get("spools")
    if isinstance(got, list):
        return [sp for sp in got if isinstance(sp, dict)]
    return [entry["spool"]] if isinstance((entry or {}).get("spool"), dict) else []


def _slot_spool(rows, item, s, alone):
    """The spool one slot's grams come off: the one the person said is on that head, else for a job of one colour
    its spool as _book_spool finds it, else the nearest colour: the one queued for that slot, or the file's own."""
    one = _job_hex(item) if alone else None
    if s.get("spool") and not (one and item.get("sent_hex")):
        sp = spoolmatch.find_spool(s["spool"], rows)
        if sp is not None:
            return sp           # also when its amount is not known: the grams are no other spool's then
    if one:
        return _book_spool(rows, item, one)
    c = next((c for c in item.get("colours") or [] if s.get("slot") and c.get("slot") == s["slot"]
              and HEX_RE.match(str(c.get("hex") or ""))), s)
    hx = str(c.get("hex") or "")
    return _spool_for(rows, hx.upper(), str(c.get("material") or "").strip().upper() or None) if HEX_RE.match(hx) else None


def _spool_name(row):
    name = re.sub(r"\s*\(.*?\)", "", str(row.get("colour") or "")).strip().lower() or "a spool"
    finish = str(row.get("finish") or "").strip().lower()
    return name if not finish or finish == "plain" or finish in name else f"{finish} {name}"


def _use_spool(item, entry, used=None):
    """A print takes its grams off its spools: used["slots"] as the printer's job was worked out (jobgrams.py), else
    the whole of a one-colour print (the printer's figure for that job, else the estimate). The log entry keeps which
    spools and how much, so it is counted once and can be given back. Answers what was done, in plain words."""
    known, slots = (used or {}).get("known", True), (used or {}).get("slots")
    if known and slots is None:
        try:
            g = float(entry.get("grams") or (item.get("estimate") or {}).get("grams") or 0)
        except (TypeError, ValueError):
            g = 0
        known = g > 0 and _job_hex(item) is not None
        slots = [{"g": g}]
    if spoolman.url() and spoolman.tracks_prints():
        return _taken_words(entry, used, known, slots or [], [], [], True)
    if not known or not slots:
        return _taken_words(entry, used, known, [], [], [], not _known_spools())
    booked, words, missed = [], [], []
    for s in slots:
        g = int(round(s["g"]))
        if g <= 0:
            continue
        got, why = _take_off(item, s, len(slots) == 1)
        if got is None:
            missed.append((g, why))
            continue
        row, took = got
        booked.append({"colour": row.get("colour", ""), "hex": row["hex"], "g": g, "took": took,
                       **({"spoolman_id": row["spoolman_id"]} if row.get("spoolman_id") is not None else {})})
        words.append(f"{g} g off {_spool_name(row)}" + (f" (only {took} g was left on it)" if took < g else ""))
    if booked:
        entry["spools"] = booked
        if missed:
            entry["loose_g"] = sum(g for g, _ in missed)       # used, but off no spool the site knows
    return _taken_words(entry, used, True, slots, words, missed, not booked and not _known_spools())


def _take_off(item, s, alone):
    """((the spool's row, grams taken), "") or (None, why not) for one slot's grams."""
    g = round(s["g"])
    if spoolman.url():      # Spoolman keeps the spools: the grams go there
        rows, msg = spoolman.spools()
        if rows is None:
            log(f"spool not updated: {g} g dropped, Spoolman didn't answer")
            return None, "Spoolman did not answer"
        row = _slot_spool(rows, item, s, alone)
        if row is None or row.get("left_g") is None:
            log(f"spool not updated: {g} g dropped, no Spoolman spool fits")
            return None, "no spool with a known amount fits"
        if not spoolman.use(row["spoolman_id"], g):         # use() logs its own failures
            return None, "Spoolman did not take it"
        return (row, g), ""
    try:
        got = FILAMENT_STORE.take(lambda rows: _slot_spool(rows, item, s, alone), g)
    except Exception as e:      # the outcome counts even when the filament list can't be written
        log(f"spool not updated: {e}")
        return None, "the filament list could not be changed"
    return (got[:2], "") if got else (None, "no spool with a known amount fits")


def _taken_words(entry, used, known, slots, words, missed, quiet):
    """The log line about a printer job's grams. quiet: no spool amounts are kept here, so spools are not mentioned."""
    if used is None:
        return ""
    stopped = entry.get("outcome") != "printed"
    if stopped and known and not slots:
        return "Stopped before it laid anything down" + ("." if quiet else ": nothing came off a spool.")
    layer, layers, mm = used.get("layer"), used.get("layers"), used.get("mm")
    start = "Finished" if not stopped else (
        f"Stopped at layer {int(layer)}" + (f" of {int(layers)}" if layers else "") if layer
        else f"Stopped after {mm / 1000:.1f} m of filament" if mm else "Stopped part-way")
    if quiet:
        g = round(sum(s["g"] for s in slots)) if known else 0
        return f"{start}: about {g} g used." if g else f"{start}." if stopped else ""
    fix = " Weigh it on the Filaments page to put the amount right."
    if not known:
        return f"{start}. How much each spool gave is not known, so nothing was taken off." + fix
    parts = words + [f"{g} g off no spool ({why})" for g, why in missed]
    return f"{start}: {', '.join(parts) or 'less than a gram, so nothing came off a spool'}." + (fix if missed else "")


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
    """A print changed from printed to failed or cancelled: what it took goes back on the same spools."""
    kept = []
    for sp in _spools_of(entry):
        if sp.get("spoolman_id") is not None:      # taken off in Spoolman: given back there
            if not spoolman.use(sp["spoolman_id"], -int(sp.get("took") or 0)):
                kept.append(sp)     # not given back: kept, so the next change can try again
            continue
        pick = lambda rows: _recorded_row(rows, sp, str(entry.get("t") or "")[:10] or None)  # noqa: E731, B023
        try:
            FILAMENT_STORE.take(pick, -int(sp.get("took") or 0))
        except Exception as e:
            log(f"spool not updated: {e}")
    for k in ("spool", "spools", "loose_g"):
        entry.pop(k, None)
    if kept:
        entry["spools"] = kept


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
    words = dict.fromkeys(spoolmatch.colour_word(hx) for hx in nospool)
    lines = short + [f"No spool near this colour: {w}" for w in words]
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
