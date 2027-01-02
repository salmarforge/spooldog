"""History: what was printed, failed or was cancelled, per day and per spool, what it cost, and the CSV files."""
import csv
import io
import re

import costs
import settings
import spoolmatch
from config import HEX_RE, stem_of, ValidationError
from names import sheet_name
from store import FILAMENT_STORE, QUEUE_STORE
from queue_spools import _hexdist, _job_hex, _job_material, _recorded_row, _same_spool_row, _spools_of, spool_rows
from queue_lists import _check_list, _due_ts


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
    (from before outcomes were kept); the copies of an item set Printed that none of these cover count on that day."""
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
                         "grams": e.get("grams" if o == "printed" else "used_g"),     # stopped: only what it used
                         "used_g": e.get("used_g"), "copies": 1, **({"spools": _spools_of(e)} if _spools_of(e) else {}),
                         **({"loose_g": e["loose_g"]} if e.get("loose_g") else {})})
        left = int(it.get("copies", 1)) - sum(r["outcome"] == "printed" for r in mine)    # done with +1 or the status menu
        if left > 0 and it.get("status") == "printed":
            t = next((h["t"] for h in reversed(it.get("history", [])) if h.get("status") == "printed"), None)
            if t:
                mine.append({"t": t, "outcome": "printed", "minutes": None, "grams": None, "copies": left, "by_hand": True})
        for r in mine:
            if r["outcome"] == "printed":       # the job's own numbers, else the saved estimate
                r["minutes"] = r["minutes"] if r["minutes"] is not None else est.get("minutes")
                r["grams"] = r["grams"] if r["grams"] is not None else est.get("grams")
            rows.append(dict(r, date=r["t"][:10], time=r["t"][11:16], id=it["id"], title=title,
                             path=it.get("path", ""), photo=photos.get(r["t"][:10]),
                             **({"plate": it["plate"]} if it.get("plate") else {})))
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


# ---------- Costs: grams at the price of the spool they came off, and electricity (costs.py)

def _per_gram(item, rec, rows):
    """The price per gram of what one print was made of, or None when that is not certain: the spool its record
    names, else every spool it could have been (by colour and material) has to cost the same."""
    day = str((rec or {}).get("date") or "")
    sp = _spools_of(rec)
    if sp:
        row = _recorded_row(rows, sp[0], day or None)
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
    sps = _spools_of(rec)
    if grams is not None and (len(sps) > 1 or (rec or {}).get("loose_g")):      # each spool's grams at its own price
        each = [_per_gram(item, dict(rec, spools=[sp]), rows) for sp in sps]
        known = None not in each and not rec.get("loose_g")
        filament = sum(p * float(sp.get("g") or 0) for p, sp in zip(each, sps)) if known else None
    else:
        per_g = _per_gram(item, rec, rows) if grams is not None else None
        filament = None if per_g is None else per_g * float(grams)
    return filament, float(minutes or 0) * rate / 60


def _cost_rows(item, rows, rate):
    """The item's history rows, each with "cost" (of one copy: filament and electricity, None when not known),
    its parts, and "cost_all" of its copies together."""
    out = []
    for r in _history_rows([item]):
        grams = r["grams"] if r["outcome"] == "printed" else r.get("used_g")    # a stopped one: only what it used
        filament, power = _priced(item, r, grams, r["minutes"], rows, rate)
        each = None if filament is None else filament + power
        out.append(dict(r, filament_cost=filament, power_cost=power, cost=None if each is None else round(each, 2),
                        cost_all=None if each is None else round(each * r["copies"], 2)))
    return out


def _totals_of(recs):
    return costs.add_up((r["outcome"], r["copies"], r["filament_cost"], r["power_cost"]) for r in recs)


def _cost_parts(item, rows, rate):
    """(the item's history rows with their cost, what its copies still to print should cost): for _cost_of."""
    ahead = []
    if item.get("status") != "printed" and not item.get("wont_print"):
        est, left = item.get("estimate") or {}, int(item.get("copies", 1)) - int(item.get("copies_done", 0))
        if left > 0:
            ahead.append(("printed", left, *_priced(item, None, est.get("grams"), est.get("minutes"), rows, rate)))
    return _cost_rows(item, rows, rate), ahead


def _cost_of(parts):
    """What some items (their _cost_parts) cost so far, and what the copies still to print should: None when nothing
    about them is priced."""
    spent = _totals_of([r for done, _ in parts for r in done])
    ahead = costs.add_up([a for _, more in parts for a in more])
    if not spent["priced"] and not ahead["priced"]:
        return None
    return dict(spent, to_print=ahead["printed"] if ahead["priced"] else None, to_print_unknown=ahead["unknown"])


def _price_rows():
    """The spools, or None when not one of them has a price (then nothing anywhere speaks of cost)."""
    rows = spool_rows()[0]
    return rows if any(r.get("per_g") is not None for r in rows) else None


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
            sps, mine = _spools_of(r), {}
            for sp in sps:
                row = _recorded_row(rows, sp, r["date"])
                if row is not None:
                    mine[id(row)] = mine.get(id(row), 0) + float(sp.get("g") or 0)
            if not sps and tied:
                mine[id(_same_spool_row(tied, r["date"]))] = 0
            for k, g in mine.items():       # of a print from several spools, each one counts its own grams
                owners.setdefault(k, []).append(dict(r, grams=g) if len(sps) > 1 or r.get("loose_g") else r)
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
            "photo": f"/photo/{r['photo']}" if r.get("photo") else None,
            **({"plate": r["plate"]} if r.get("plate") else {})}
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
    fname = sheet_name(lst["name"]) + ".csv"
    return fname, _csv(["name", "copies done", "copies", "priority", "status", "last outcome", "minutes", "grams", "due"], rows)
