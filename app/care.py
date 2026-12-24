"""Reminders to look after the printer: clean the plate, grease the rods, check the nozzle, each after so many
hours of printing. It only counts and reminds: nothing here talks to the printer.

The hours are those of the finished jobs. The first time they come from the history the queue has; after that every
job on the printer's own list counts once, also one the queue does not know, and one that failed or was cancelled.

care.json {"version": 1, "minutes": printed in all, "listed": the printer's list was read once,
           "seen": [end times of the jobs counted last], "floor": jobs that ended by then are counted or too old,
           "tasks": [{id, name, every: hours, at: "minutes" when last done, log: [{t, min: printed since the time before}]}]}
"""
import os
import re
import secrets
import time

from config import DATA, NotFound, PRINTER_URL, ValidationError
from store import JsonStore

DEFAULTS = (("Clean the plate", 25), ("Grease the rods", 200), ("Check the nozzle", 400))
MAX_TASKS, MAX_LOG, MAX_SEEN, MAX_HOURS = 20, 20, 200, 10000
_ROUTE = re.compile(r"^/api/care(?:/([0-9a-f]{8}))?$")


def _task(name, every, at):
    return {"id": secrets.token_hex(4), "name": name, "every": every, "at": at, "log": []}


def _first():
    """The start: what the queue's history says was printed. Nothing was marked done yet."""
    from queue_service import q_history     # here: the queue itself imports the printer, which imports this
    total, ends = 0.0, []
    for r in (r for d in q_history()["days"] for r in d["rows"]):
        if r["minutes"]:
            total += float(r["minutes"]) * r["copies"]
            try:
                ends.append(int(time.mktime(time.strptime(r["t"][:16], "%Y-%m-%d %H:%M"))))
            except ValueError:
                pass
    data = {"version": 1, "minutes": round(total, 1), "listed": False, "seen": sorted(ends), "floor": 0,
            "tasks": [_task(n, h, 0) for n, h in DEFAULTS]}
    _trim(data)
    return data


def _trim(data):
    seen = sorted(data["seen"])
    if len(seen) > MAX_SEEN:
        data["floor"] = seen[-MAX_SEEN - 1]
    data["seen"] = seen[-MAX_SEEN:]


class _CareStore(JsonStore):
    def load(self):
        with self.lock:
            data = super().load()
            if not data:
                data = _first()
                self.save(data)
            return data


STORE = _CareStore(os.path.join(DATA, "care.json"), dict)


def count(jobs):
    """Add the hours of each ended job on the printer's list that was not counted before. `jobs(n)` gives the
    newest n: a few each time, more on the first look and when all of those few are new."""
    # read the printer before taking the lock: one that is switched off must not hold up the pages
    rows = jobs(10 if STORE.load()["listed"] else 40)
    with STORE.lock:
        data = STORE.load()

        def fresh(rows):
            out = {}
            for j in rows:
                end, mins = int(j.get("end_time") or 0), float(j.get("print_duration") or 0) / 60
                # the queue's history keeps whole minutes, so a job it had is up to a minute off
                if (end > data["floor"] and mins > 0 and j.get("status") != "in_progress"
                        and not any(e == end or (e % 60 == 0 and 0 <= end - e < 60) for e in data["seen"])):
                    out[end] = mins
            return out

        new = fresh(rows)
        if data["listed"] and len(new) >= 10:
            new = fresh(jobs(40))
        if not new and data["listed"]:
            return
        data["listed"] = True
        for end, mins in new.items():
            data["minutes"] = round(data["minutes"] + mins, 1)
            for t in data["tasks"]:         # it ended before the last Done, only read later: that Done covers it
                if t["log"] and end <= t["log"][-1]["t"]:
                    t["at"] = round(t["at"] + mins, 1)
                    t["log"][-1]["min"] = round(t["log"][-1]["min"] + mins, 1)
        data["seen"] += new
        _trim(data)
        STORE.save(data)


def _since(data, t):
    return max(0.0, data["minutes"] - t["at"])


def _is_due(data, t):
    return _since(data, t) >= t["every"] * 60


def due():
    """The names of what is due, for the one line on Home and the Printer page."""
    data = STORE.load()
    return [t["name"] for t in data["tasks"] if _is_due(data, t)]


def view():
    if not PRINTER_URL:
        return {"configured": False, "tasks": []}
    data = STORE.load()
    return {"configured": True, "minutes": data["minutes"], "tasks": [
        {"id": t["id"], "name": t["name"], "every": t["every"], "since": _since(data, t), "due": _is_due(data, t),
         "log": t["log"][::-1]} for t in data["tasks"]]}


def _name(v):
    v = " ".join(str(v or "").split())
    if not v or len(v) > 60:
        raise ValidationError("Give the reminder a name of up to 60 letters.")
    return v


def _every(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not 1 <= v <= MAX_HOURS:
        raise ValidationError(f"The hours are a number from 1 to {MAX_HOURS}.")
    return int(v)


def change(tid, body):
    """Add a reminder (no id), or do one of done, undo, change and remove with it. Returns the new view."""
    if not PRINTER_URL:
        raise NotFound("No printer is set up.", code="no_printer")
    with STORE.lock:
        data = STORE.load()
        tasks = data["tasks"]
        if tid is None:
            if len(tasks) >= MAX_TASKS:
                raise ValidationError(f"There are {MAX_TASKS} reminders already. Remove one first.")
            tasks.append(_task(_name(body.get("name")), _every(body.get("every")), data["minutes"]))
        else:
            t = next((x for x in tasks if x["id"] == tid), None)
            if t is None:
                raise NotFound("That reminder is not there any more. Reload the page.")
            do = body.get("do")
            if do == "done" and t["log"] and t["at"] == data["minutes"] and time.time() - t["log"][-1]["t"] < 10:
                pass        # a double tap: recorded already, with nothing printed since
            elif do == "done":
                t["log"] = (t["log"] + [{"t": int(time.time()), "min": round(_since(data, t), 1)}])[-MAX_LOG:]
                t["at"] = data["minutes"]
            elif do == "undo":
                if not t["log"]:
                    raise ValidationError("There is nothing to undo.")
                t["at"] = round(t["at"] - t["log"].pop()["min"], 1)
            elif do == "change":
                t["name"], t["every"] = _name(body.get("name")), _every(body.get("every"))
            elif do == "remove":
                tasks.remove(t)
            else:
                raise ValidationError("A reminder takes done, undo, change or remove.")
        STORE.save(data)
    return view()


def handle_post(h, path):
    m = _ROUTE.match(path)
    if not m:
        return False
    h.send_json(change(m.group(1), h.body_json()))
    return True
