"""History: what was printed, failed or was cancelled, per day and per spool, and the CSV files."""
import csv
import io
import re

import settings
from config import stem_of, ValidationError
from store import FILAMENT_STORE, QUEUE_STORE
from queue_spools import _hexdist, _job_hex, _recorded_row, _same_spool_row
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
                         "grams": e.get("grams"), "copies": 1, **({"spool": e["spool"]} if e.get("spool") else {})})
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
    rows = [r for r in _history_rows(QUEUE_STORE.load()["items"])
            if (not frm or r["date"] >= frm) and (not to or r["date"] <= to)]
    rows.sort(key=lambda r: r["t"])
    days = {}
    for r in rows:
        d = days.setdefault(r["date"], {"date": r["date"], "rows": [], "printed": 0, "failed": 0, "cancelled": 0,
                                         "minutes": 0.0, "grams": 0.0})
        d["rows"].append(r)
        d[r["outcome"]] += r["copies"]
        d["minutes"] = round(d["minutes"] + float(r["minutes"] or 0) * r["copies"], 1)
        d["grams"] = round(d["grams"] + float(r["grams"] or 0) * r["copies"], 1)
    return {"from": frm, "to": to, "days": sorted(days.values(), key=lambda d: d["date"], reverse=True)}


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
    return _csv(["date", "time", "name", "outcome", "copies", "minutes", "grams", "photo"],
                [[r["date"], r["time"], r["title"], r["outcome"], r["copies"], r["minutes"], r["grams"], r["photo"]]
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
