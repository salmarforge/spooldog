"""Lists with a due date, and the totals of the queue."""
import re
import secrets
import time

from config import PRINTER_URL, NotFound, stem_of, ValidationError
from printer import printer_status
from store import QUEUE_STORE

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
