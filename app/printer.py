"""What the site knows about the printer: status, job list, camera, with single-flight TTL caching, page
version tracking and the background watchers. Which printer it is lives in printers.py (one driver per kind).

SAFETY INVARIANT: This module and its drivers ONLY read from the printer.
They NEVER start, pause, cancel, or send commands to it.
"""
import os
import re
import threading
import time
import traceback

import assets
import care
import jobgrams
import notify
import printers
import timelapse
from config import PRINTER_URL, log
from queue_fields import marked_for, settle
from queue_spools import _job_hex
from store import QUEUE_STORE


class _TTLCache:
    """Single-flight TTL cache preventing concurrent thundering herds against the printer."""

    def __init__(self, ttl):
        self.ttl = ttl
        self.lock = threading.Lock()
        self.t = 0.0
        self.data = None

    def get_or_fetch(self, fetcher, require_truthy=False):
        now = time.time()
        if now - self.t < self.ttl and (self.data is not None if not require_truthy else bool(self.data)):
            return self.data
        with self.lock:
            now = time.time()
            if now - self.t < self.ttl and (self.data is not None if not require_truthy else bool(self.data)):
                return self.data
            val = fetcher()
            self.data = val
            self.t = time.time()
            return val


_loaded_cache = _TTLCache(30.0)
_status_cache = _TTLCache(8.0)
_history_cache = _TTLCache(60.0)
_cam_cache = _TTLCache(1.0)
_av_cache = _TTLCache(10.0)


def _stem(name):
    return os.path.splitext((name or "").replace("\\", "/").rsplit("/", 1)[-1])[0].lower()


def _key(name):
    return re.sub(r"[^a-z0-9]+", "", _stem(name))


def _names(it):
    """The words a job file sliced by hand would carry for this queue item: its model file's name and its title.
    One plate of a project goes by its title only: the file's name says nothing about which plate."""
    path = None if it.get("plate") else it.get("path")
    return {k for k in (_key(path), _key(it.get("title"))) if len(k) >= 6}


def _same_plate(it, stem_):
    """A title ending in its plate number needs that very number in the job's name: plate 1 is not plate 12."""
    n = it.get("plate")
    m = n and re.search(rf"([a-z]*)[^a-z0-9]*(?<!\d){n}\s*$", str(it.get("title") or "").lower())
    return not m or bool(re.search(rf"{m[1]}[^a-z0-9]*(?<!\d){n}(?!\d)", stem_))


def matches(it, fname):
    """2 when the job file is the one the site sliced for this item or the item's own sliced file, 1 when its name carries the item's model
    name or title (a job sliced by hand, e.g. "benchy_PLA_1h20m.gcode" for Benchy.stl), else 0."""
    stem_ = _stem(fname)
    if not stem_:
        return 0
    if it.get("gcode"):
        return 2 if _stem(it["gcode"]) == stem_ else 0     # an item with its own job file is only that file
    if str(it.get("path") or "").lower().endswith(".gcode") and _stem(it["path"]) == stem_:
        return 2
    job = _key(fname)
    return 1 if any(n in job for n in _names(it)) and _same_plate(it, stem_) else 0


def _best(cands, fname):
    """Newest exact match, else the by-name match with the longest name in common."""
    exact = [it for it in cands if matches(it, fname) == 2]
    if exact:
        return exact[-1]
    job = _key(fname)
    loose = [(max(len(n) for n in _names(it) if n in job), i, it) for i, it in enumerate(cands) if matches(it, fname) == 1]
    return max(loose)[2] if loose else None


def item_for_gcode(items, fname):
    """Queue item for a job file name: an item not yet printed wins."""
    return _best([it for it in items if it.get("status") != "printed"], fname) or _best(items, fname)


def _scan_asset_version():
    try:
        return assets.release()
    except OSError:
        return None


def page_versions():
    out = {}
    qv = QUEUE_STORE.mtime_ms()
    if qv is not None:
        out["qv"] = qv
    av = _av_cache.get_or_fetch(_scan_asset_version)
    if av is not None:
        out["av"] = av
    return out


def printer_loaded():
    """Spools loaded in the printer, for printers that know them (cached 30 s)."""
    def _fetch():
        try:
            return printers.driver().loaded()
        except Exception as e:
            return {"error": "printer not reachable", "detail": repr(e)[:120]}

    return _loaded_cache.get_or_fetch(_fetch)


def printer_status():
    """Current print job status (cached 8 s) + live queue/site versions."""
    def _fetch():
        try:
            st = printers.driver().status()
            prog = st.get("progress") or 0
            dur = st.get("print_duration") or 0
            left = st.get("left")
            if left is None and prog > 0.02 and dur:
                left = dur / prog - dur
            fname = st.get("file") or ""
            data = {
                "state": st.get("state", ""),
                "file": fname,
                "progress": round(prog, 4),
                "elapsed": round(st.get("total_duration") or 0),
                "left": round(left) if left else None,
                "layer": st.get("layer"),
                "layers": st.get("layers"),
                "filament_m": round((st.get("filament_mm") or 0) / 1000, 2),
            }
            if fname:
                it = item_for_gcode(QUEUE_STORE.load()["items"], fname)
                if it is not None:
                    data["queue_id"] = it["id"]
                    data["title"] = it["title"]
        except Exception as e:
            data = {"state": "offline", "error": repr(e)[:120]}
        return data

    base = dict(_status_cache.get_or_fetch(_fetch))
    base.update(page_versions())
    return base


def printer_history():
    """Last 40 printer jobs (cached 60 s)."""
    def _fetch():
        try:
            jobs = printers.driver().jobs(40)
            items = QUEUE_STORE.load()["items"]
            out = []
            for j in jobs:
                fn = (j.get("filename") or "").rsplit("/", 1)[-1]
                it = item_for_gcode(items, fn)
                out.append({
                    "file": fn,
                    "status": j.get("status", ""),
                    "start": int(j.get("start_time") or 0),
                    "end": int(j.get("end_time") or 0),
                    "seconds": int(j.get("print_duration") or 0),
                    "filament_m": round((j.get("filament_used") or 0) / 1000, 1),
                    "title": it["title"] if it else "",
                    "queue_id": it["id"] if it else "",
                })
            return {"jobs": out}
        except Exception as e:
            return {"jobs": [], "error": repr(e)[:120]}

    return _history_cache.get_or_fetch(_fetch)


def printer_cam():
    """Latest camera frame (cached 1 s)."""
    return _cam_cache.get_or_fetch(printers.camera_frame, require_truthy=True)


def is_on_printer(gcode):
    """Check whether a job file is still present on the printer."""
    try:
        return bool(printers.driver().has_file(gcode))
    except Exception:
        return False


def _qtime(s):
    try:
        return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M"))
    except (TypeError, ValueError):
        return 0


JOB_OUTCOME = {"completed": "printed", "cancelled": "cancelled", "error": "failed"}
_OUTCOME_WORDS = {"printed": "finished", "cancelled": "cancelled", "failed": "stopped with an error"}


def job_key(j):
    """The printer's id for a job (or its file and end time when it gives none): a job is counted once."""
    return str(j.get("job_id") or f"{j.get('filename')}|{int(j.get('end_time') or 0)}")[:64]


def mark_finished(jobs, on_mark):
    """Each finished job of a queue item's G-code is one outcome on that item: completed adds a copy done
    (the item is Printed when all its copies are), cancelled and error are logged and not counted.
    A job is counted once (its id is kept on the item) and only on an item that last changed before it ended."""
    done = []
    items = QUEUE_STORE.load()["items"]
    seen = {k for it in items for k in it.get("jobs", [])}
    for j in sorted(jobs, key=lambda j: j.get("end_time") or 0):
        outcome = JOB_OUTCOME.get(j.get("status"))
        if not outcome or not j.get("filename") or not j.get("end_time"):
            continue
        key = job_key(j)
        if key in seen:
            continue
        def marked(it):         # a copy of it was marked by hand for this job
            return outcome == "printed" and marked_for(it, j["end_time"]) is not None

        def open_for(it):       # not printed yet, and last changed before this job ended
            if marked(it):
                return True
            if it.get("status") == "printed":
                return False
            last = max([_qtime(it.get("added"))] + [_qtime(h.get("t")) for h in it.get("history", [])])
            return j["end_time"] >= last + 60

        it = _best([x for x in items if open_for(x)], j["filename"])
        by_hand = _best([x for x in items if marked(x)], j["filename"])
        if by_hand is not None and matches(by_hand, j["filename"]) >= matches(it, j["filename"]):
            it = by_hand
        for it in ([it] if it is not None else []):
            dur = int(j.get("print_duration") or 0)
            grams = ((j.get("metadata") or {}).get("filament_weight_total")) or None
            note = (
                f"Printer {_OUTCOME_WORDS[outcome]} it {time.strftime('%Y-%m-%d %H:%M', time.localtime(j['end_time']))}: "
                f"{dur // 3600} h {dur % 3600 // 60} m, {round((j.get('filament_used') or 0) / 1000, 1)} m filament"
            )
            used = None     # a stopped print used part of the file's grams: in proportion to the length it pushed out
            total = (j.get("metadata") or {}).get("filament_total")
            if outcome != "printed" and grams and total and j.get("filament_used") is not None:
                used = round(float(grams) * min(1.0, float(j["filament_used"]) / float(total)), 1)
            try:
                took = jobgrams.work_out(j, it, outcome, printer_loaded)
            except Exception:       # the outcome counts even when its grams can't be worked out
                traceback.print_exc()
                took = {"known": outcome == "printed" and _job_hex(it) is not None}
            if took.get("slots") is not None:
                g = round(sum(s["g"] for s in took["slots"]), 1)
                if outcome != "printed":
                    used = g
                elif not grams:
                    grams = g
            mark = marked_for(it, j["end_time"]) if outcome == "printed" else None
            on_mark(it["id"], {
                **({} if used is None else {"used_g": used}), "used": took,
                "outcome": outcome, "job": key, "log": note, "end": int(j["end_time"]),
                "minutes": round(dur / 60, 1) if dur else None, "grams": round(float(grams), 1) if grams else None,
            })
            seen.add(key)
            it.setdefault("jobs", []).append(key)      # the same batch sees what this job did
            if mark:
                settle(it, mark)
            elif outcome == "printed":
                it["copies_done"] = int(it.get("copies_done", 0)) + 1
                if it["copies_done"] >= int(it.get("copies", 1)):
                    it["status"] = "printed"
            log(f"queue {it['id']} {outcome} ({j['filename']})")
            done.append(it["id"])
            break
    return done


def printer_watch(on_mark):
    while True:
        time.sleep(120)
        if not PRINTER_URL:
            continue
        try:
            mark_finished(printers.driver().jobs(10), on_mark)
        except Exception:
            pass
        try:
            care.count(printers.driver().jobs)
        except Exception:
            pass


def pause_photo(fname, st, raw, on_photo):
    """The printer paused mid-print (its own detection, a filament problem, or by hand): keep what the camera saw
    on the queue item, with the layer and whatever reason the printer gives."""
    it = item_for_gcode(QUEUE_STORE.load()["items"], fname)
    if it is None:
        return None
    why = [str(w) for w in st.get("why") or []]
    cl, tl = st.get("layer"), st.get("layers")
    note = "Camera, when the printer paused" + (f" at layer {cl} of {tl}" if cl and tl else "") \
        + (". Printer says: " + "; ".join(why)[:200] if why else "")
    on_photo(it["id"], raw, note)
    log(f"pause photo saved on {it['id']} ({fname})")
    return it["id"]


def finish_cam(on_photo):
    """Capture a camera frame right before the bed lowers when a queued print completes, and one whenever the
    printer pauses mid-print. For a printer with no job list of its own, also writes down each job that ends."""
    job, frames, zref, near = None, [], None, False
    paused = False
    while True:
        time.sleep(1.5 if near else (5 if job else 20))
        if not PRINTER_URL:
            continue
        try:
            d = printers.driver()
            try:
                st = d.status()
            except Exception:
                continue            # not reachable right now: keep what we know and look again
            if not d.keeps_history:
                try:
                    printers.JOBLOG.observe(st)
                except Exception:
                    traceback.print_exc()
            jobgrams.SEEN.observe(st)
            timelapse.RECORDER.observe(st, lambda f: item_for_gcode(QUEUE_STORE.load()["items"], f))
            notify.WATCH.observe(st, lambda f: item_for_gcode(QUEUE_STORE.load()["items"], f), frames)
            state, fname = st.get("state"), st.get("file") or ""
            z = st.get("z")
            prog = st.get("progress") or 0
            if state in ("printing", "paused") and fname:
                if job != fname:
                    job, frames, zref, near = fname, [], None, False
                    paused = state == "paused"        # already paused when first seen (site restart): no picture
                if state == "paused" and not paused:
                    paused = True           # one try per pause, also if the picture fails
                    time.sleep(4)           # the head parks first, then the whole print is in view
                    pause_photo(fname, st, printers.camera_frame(), on_photo)
                elif state == "printing":
                    paused = False
                cl, tl = st.get("layer"), st.get("layers")
                was = near
                near = bool(cl and tl and cl >= tl - 1) or prog >= 0.99
                if near and not was:
                    zref = z
                # While the head is still at the last layers (a printer that does not tell its height: always).
                if near and state == "printing" and (z is None or zref is None or z <= zref + 1.5):
                    if z is not None and zref is not None:
                        zref = max(zref, z)
                    try:
                        frames.append(printers.camera_frame())
                        del frames[:-3]
                    except Exception:
                        pass
                continue
            if job and state == "complete":
                done, kept = job, frames
                job, frames, zref, near = None, [], None, False
                it = item_for_gcode(QUEUE_STORE.load()["items"], done)
                if it is not None:
                    saved = False
                    for raw in reversed(kept):
                        try:
                            on_photo(it["id"], raw, "Camera, as the print finished")
                            saved = True
                            break
                        except Exception:
                            pass
                    if not saved:
                        try:
                            on_photo(it["id"], printers.camera_frame(), "Camera, after the print finished")
                        except Exception:
                            pass
                    log(f"finish photo saved on {it['id']} ({done}, {len(kept)} frames kept)")
                continue
            job, frames, zref, near = None, [], None, False
        except Exception:
            traceback.print_exc()
