"""What a printer job really used, per slot: the printer's own history, the last layer the watcher saw and the
sliced file, put together for the queue to book on the spools (queue_spools.py).

The sliced file is the library's own when the job came from there. Otherwise it may be read from the printer, when
its driver can: a plain download with a size limit, never a command. Of a file that was read only its facts and its
layer table are kept, under <data>/cache/prints. Nothing is guessed: what can't be worked out answers "known": False.
"""
import hashlib
import json
import os
import re
import threading
import time

import gcode
import gramsused
import headspool
import printers
from config import DATA, ext_of, log
from library import gcode_chunks, gcode_facts, gcode_size, version_of
from queue_spools import _job_hex
from store import atomic_write_text

KEEP_DIR = os.path.join(DATA, "cache", "prints")
KEEP_TABLES = 30
MAX_READ = 256 * 1024 * 1024        # the largest sliced file read off a printer
READ_S = 180                        # and the longest that may take
CLOSE_S = 180                       # a last look this near the job's end says where the job ended


def _num(v):
    return None if v is None or isinstance(v, bool) else gramsused._number(v)


def _base(name):
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()


def _save(name, data):
    try:
        os.makedirs(KEEP_DIR, exist_ok=True)
        atomic_write_text(os.path.join(KEEP_DIR, name), json.dumps(data, separators=(",", ":")))
    except OSError as e:
        log(f"print usage: could not keep {name}: {e}")


def _load(name):
    try:
        with open(os.path.join(KEEP_DIR, name), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


class Seen:
    """Where the watcher last saw each print: file, layer, layers, progress and when. Kept over a restart."""

    def __init__(self):
        self.lock = threading.Lock()
        self.runs = None        # newest last; the last one is the running print while self.live
        self.live = False
        self.saved = 0.0

    def _all(self):
        if self.runs is None:
            runs = (_load("seen.json") or {}).get("runs")
            self.runs = [r for r in runs if isinstance(r, dict)] if isinstance(runs, list) else []
        return self.runs

    def _write(self, now):
        self.saved = now
        _save("seen.json", {"runs": self.runs})

    def observe(self, st, now=None):
        now = now or time.time()
        with self.lock:
            runs = self._all()
            if st.get("state") not in ("printing", "paused") or not st.get("file"):
                if self.live:
                    self.live = False
                    self._write(now)
                return
            run = {"file": st["file"], "layer": _num(st.get("layer")), "layers": _num(st.get("layers")),
                   "progress": _num(st.get("progress")), "at": round(now, 1)}
            if self.live and runs and runs[-1].get("file") == run["file"]:
                runs[-1] = run
            else:
                runs.append(run)
                del runs[:-20]
            self.live = True
            if now - self.saved >= 60:
                self._write(now)

    def last(self, job):
        """The last look at this job, or {} when nobody was looking around the time it ended."""
        end = _num(job.get("end_time")) or 0
        with self.lock:
            near = [r for r in self._all() if _base(r.get("file")) == _base(job.get("filename"))
                    and abs((_num(r.get("at")) or 0) - end) <= CLOSE_S]
        return dict(min(near, key=lambda r: abs(r["at"] - end))) if near else {}


SEEN = Seen()


# ---------- the sliced file: its facts and its layer table

def _slots(d):
    return {int(k): v for k, v in (d or {}).items()}


def _kept(key):
    """(facts, table) kept from an earlier read, or None. JSON turns the slot numbers into text: turned back here."""
    got = _load(key + ".json")
    try:
        t = got["table"]
        return got["facts"], dict(t, mm=_slots(t["mm"]), lead=_slots(t["lead"]),
                                  layers=[dict(lay, mm=_slots(lay["mm"])) for lay in t["layers"]])
    except (TypeError, KeyError, ValueError, AttributeError):
        return None


def _keep(key, facts, table):
    _save(key + ".json", {"facts": facts, "table": table})
    try:
        old = sorted((os.path.join(KEEP_DIR, n) for n in os.listdir(KEEP_DIR) if re.fullmatch(r"[0-9a-f]{40}\.json", n)),
                     key=os.path.getmtime)
        for p in old[:-KEEP_TABLES]:
            os.remove(p)
    except OSError:
        pass


def _key(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()


class _TooMuch(Exception):
    pass


class _Reader:
    """A sliced file going past once: counts it, stops at the limits, and keeps the two ends its facts are in."""

    def __init__(self, chunks):
        self.chunks, self.size, self.head, self.tail = chunks, 0, bytearray(), b""

    def __iter__(self):
        until = time.monotonic() + READ_S
        for c in self.chunks:
            self.size += len(c)
            if self.size > MAX_READ or time.monotonic() > until:
                raise _TooMuch(f"stopped reading after {self.size >> 20} MB")
            if len(self.head) < gcode.HEAD_MAX:
                self.head += c
            self.tail = (self.tail + c)[-gcode.TAIL:]
            yield c

    def facts(self):
        if self.size <= len(self.head):
            return gcode.parse(*gcode.read_stream([bytes(self.head)]))
        return gcode.parse(gcode.read_stream([bytes(self.head)])[0], self.tail)


def _needs_table(facts, finished, mm):
    fil = (facts or {}).get("filaments") or []
    if finished:
        return len(fil) != 1 and not any(f.get("g") for f in fil)
    return len(fil) != 1 or mm is None


def _from_library(job, item, finished, mm):
    """(facts, table) of the library's own sliced file when this job is that file, else None."""
    path = str(item.get("path") or "")
    if ext_of(path) != ".gcode" or _base(path) != _base(job.get("filename")):
        return None
    size = _num((job.get("metadata") or {}).get("size"))
    version = version_of(path)
    if size and gcode_size(path) != int(size):
        return None             # sliced again since: the printer had another file under this name
    facts = gcode_facts(path, version)
    if not facts:
        return None
    if not _needs_table(facts, finished, mm):
        return facts, None
    key = _key("library", path, version)
    got = _kept(key)
    if got is None:
        got = facts, gramsused.layer_table(gcode_chunks(path))
        _keep(key, *got)
    return got


def _from_printer(job, finished):
    """(facts, table) of the job's file as it is on the printer, or None when it can't be read from there."""
    d = printers.driver()
    if d is None:
        return None
    size = _num((job.get("metadata") or {}).get("size"))
    key = _key("printer", job["filename"], int(size), job["metadata"].get("modified")) if size else None
    got = _kept(key) if key else None
    if got is not None:
        return got
    chunks = d.read_file(job["filename"])
    if chunks is None:
        return None
    r, table = _Reader(chunks), None
    if finished:            # its slots' grams are in the comments at its ends: no need to go through the moves
        for _ in r:
            pass
    else:
        table = gramsused.layer_table(r)
    if size and r.size != int(size):
        return None         # not the file this job ran, or not all of it
    facts = r.facts()
    if table and key:
        _keep(key, facts, table)
    return facts, table


def _sliced(job, item, finished, mm, ask_printer):
    for read in (lambda: _from_library(job, item, finished, mm),
                 lambda: _from_printer(job, finished) if ask_printer else None):
        try:
            got = read()
        except Exception as e:      # a file that can't be read is the same as no file
            log(f"print usage: {job.get('filename')} not read: {repr(e)[:160]}")
            got = None
        if got and got[0]:
            return got
    return None, None


# ---------- one job

def work_out(job, item, outcome, loaded):
    """What this ended job took: {"known", "slots", "layer", "layers", "mm"}.

    slots is [{"slot", "g", "hex", "material", "spool"}]: the filament as the file names it, and in "spool" the one
    the person said is on that head. slots None with known True means the whole of a finished one-colour job, for
    which the printer's figure or the estimate does; an empty list means it stopped before it laid anything down.
    loaded() answers what the printer's heads report."""
    finished = outcome == "printed"
    meta = job.get("metadata") or {}
    mm = _num(job.get("filament_used"))
    if not mm and job.get("counted") is False:
        mm = None                       # this printer does not count: 0 says nothing
    seen = {} if finished else SEEN.last(job)
    layer = seen.get("layer")
    out = {"known": True, "slots": None, "layer": layer, "layers": seen.get("layers"), "mm": mm}
    if not finished:
        idle = mm is None and seen and not layer and seen.get("progress") == 0
        if mm == 0 or idle:
            return dict(out, slots=[])

    one = _job_hex(item) is not None
    sent = one and bool(item.get("sent_hex"))
    try:
        picks = {} if sent else {n: e for n, e in headspool.current(loaded()).items() if e.get("spool")}
    except Exception as e:
        log(f"print usage: the heads' spools are not known: {e!r}"[:200])
        picks = {}
    grams, total = _num(meta.get("filament_weight_total")), _num(meta.get("filament_total"))
    by_length = one and grams and total and mm is not None
    facts = table = None
    if not (sent and (finished or by_length)):
        facts, table = _sliced(job, item, finished, mm, not one or bool(picks) or not (finished or by_length))
    if facts:
        got = gramsused.used(facts, table, "printed" if finished else outcome, mm=mm, layer=layer)["grams"]
        if got:
            fil = {f["slot"]: f for f in facts.get("filaments") or []}
            return dict(out, slots=[{
                "slot": s, "g": g, "hex": fil.get(s, {}).get("colour", ""), "material": fil.get(s, {}).get("type", ""),
                "spool": (picks.get(str(s)) or {}).get("spool")} for s, g in sorted(got.items())])
    if finished:
        return dict(out, known=one)
    if by_length:
        got = gramsused.used({"filaments": [{"slot": 1, "g": grams, "mm": total}]}, None, outcome, mm=mm)["grams"]
        if got:
            return dict(out, slots=[{"slot": None, "g": g} for g in got.values()])
    return dict(out, known=False)
