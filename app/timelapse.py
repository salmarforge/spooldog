"""A time-lapse of every print: one small camera picture a minute, kept in <data>/timelapses/<id>/ as
info.json and <unix time>.jpg. The printer watcher feeds it what it already knows; only a picture is asked
of the printer.

A recording holds fewer than MAX_FRAMES pictures: when it gets there every second one is dropped and the
pace halves. The newest picture is never the one dropped.
"""
import io
import json
import os
import re
import secrets
import shutil
import threading
import time
import traceback
import urllib.parse

from PIL import Image

import printers
from config import CACHE, DATA, AppError, ModelTooBig, NotFound, ValidationError, log

EVERY_S = 60
MAX_FRAMES = 240
SIDE = 960
KEEP_DEFAULT, KEEP_MAX = 30, 500
FRAME_MS, LAST_MS = 100, 1500
_ID = r"([0-9a-f]{8})"
_RE_ONE = re.compile(rf"^/api/timelapse/{_ID}$")
_RE_FILE = re.compile(rf"^/api/timelapse/{_ID}/file$")
_RE_FRAME = re.compile(rf"^/timelapse/{_ID}/([0-9]{{1,12}})\.jpg$")
_ENDED = ("complete", "cancelled", "error", "standby")


def _write_json(path, obj):
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def shrink(raw):
    """A camera picture as a JPEG with its longest side at most SIDE."""
    im = Image.open(io.BytesIO(raw))
    im.draft("RGB", (SIDE, SIDE))
    im = im.convert("RGB")
    im.thumbnail((SIDE, SIDE))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=80)
    return out.getvalue()


class Recorder:
    def __init__(self, data=DATA, camera=None, clock=time.time):
        self.folder = os.path.join(data, "timelapses")
        self.setup_file = os.path.join(data, "timelapse.json")
        self.camera = camera or printers.camera_frame
        self.clock = clock
        self.lock = threading.RLock()
        self.cur = None             # the print being watched; on disk once it has a picture
        self.looked = False         # whether this run has looked for a recording left open
        self.complained = False

    # ---------------------------------------------------------- Setup
    def setup(self):
        try:
            with open(self.setup_file, encoding="utf-8") as f:
                d = json.load(f)
            on, keep = d.get("on", True) is not False, int(d.get("keep", KEEP_DEFAULT))
        except (OSError, ValueError, TypeError, AttributeError):
            on, keep = True, KEEP_DEFAULT
        return {"on": on, "keep": max(1, min(keep, KEEP_MAX))}

    def set_setup(self, body):
        with self.lock:
            cur = self.setup()
            if "on" in body:
                cur["on"] = bool(body["on"])
            if "keep" in body:
                try:
                    keep = int(body["keep"])
                except (TypeError, ValueError):
                    raise ValidationError("How many time-lapses to keep must be a number.")
                if not 1 <= keep <= KEEP_MAX:
                    raise ValidationError(f"Keep between 1 and {KEEP_MAX} time-lapses.")
                cur["keep"] = keep
            os.makedirs(os.path.dirname(self.setup_file), exist_ok=True)
            _write_json(self.setup_file, cur)
            self.prune()
        return self.listing()

    # ---------------------------------------------------------- On disk
    def _dir(self, tid):
        return os.path.join(self.folder, tid)

    def frame_path(self, tid, t):
        return os.path.join(self._dir(tid), f"{int(t)}.jpg")

    def _load(self, tid):
        try:
            with open(os.path.join(self._dir(tid), "info.json"), encoding="utf-8") as f:
                d = json.load(f)
            d.update(id=tid, frames=[int(t) for t in d["frames"]], start=int(d["start"]), seen=int(d["seen"]),
                     every=max(1, int(d["every"])), end=None if d.get("end") is None else int(d["end"]))
            for k in ("file", "title", "queue_id"):
                d[k] = str(d.get(k) or "")
            return d
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None

    def _save(self, rec):
        if rec["frames"]:
            _write_json(os.path.join(self._dir(rec["id"]), "info.json"), rec)

    def all(self):
        """Every recording, newest first."""
        try:
            names = os.listdir(self.folder)
        except OSError:
            return []
        recs = [self._load(n) for n in names if re.fullmatch(_ID, n)]
        return sorted((r for r in recs if r and r["frames"]), key=lambda r: r["start"], reverse=True)

    def get(self, tid):
        r = self._load(tid)
        if not r or not r["frames"]:
            raise NotFound(tid)
        return r

    def prune(self):
        """Drop the oldest finished recordings beyond the number to keep; those marked "keep" stay."""
        with self.lock:
            done = [r for r in self.all() if r["end"] is not None and not r.get("keep")]
            for r in done[self.setup()["keep"]:]:
                shutil.rmtree(self._dir(r["id"]), ignore_errors=True)

    def set_keep(self, tid, keep):
        with self.lock:
            rec = self.cur if self.cur and self.cur["id"] == tid else self.get(tid)
            rec["keep"] = bool(keep)
            self._save(rec)
        return self.view(rec)

    # ---------------------------------------------------------- Recording
    def _picture(self):
        try:
            return shrink(self.camera())
        except Exception as e:
            if not self.complained:
                self.complained = True
                log(f"time-lapse: no camera picture ({repr(e)[:100]})")
            return None

    def _add(self, rec, jpg, now):
        os.makedirs(self._dir(rec["id"]), exist_ok=True)
        t = int(now)
        if rec["frames"] and t <= rec["frames"][-1]:
            t = rec["frames"][-1] + 1
        with open(self.frame_path(rec["id"], t), "wb") as f:
            f.write(jpg)
        rec["frames"].append(t)
        if len(rec["frames"]) >= MAX_FRAMES:
            dropped, rec["frames"] = rec["frames"][0::2], rec["frames"][1::2]
            rec["every"] *= 2
            self._save(rec)         # first: a stop here leaves spare files, not missing ones
            for old in dropped:
                try:
                    os.remove(self.frame_path(rec["id"], old))
                except OSError:
                    pass

    def _close(self, rec, end):
        rec["end"] = int(end)
        self._save(rec)
        if self.cur is rec:
            self.cur = None
        self.prune()

    def _resume(self, fname, elapsed, now):
        """The recording left open by the last run of the site, when it is this same print; others are closed."""
        found = None
        for r in self.all():
            if r["end"] is not None:
                continue
            same = r["file"] == fname and (not elapsed or now - elapsed <= r["seen"] + 120)
            if found is None and same:
                found = r
            else:
                self._close(r, r["seen"])
        return found

    def observe(self, st, lookup=lambda fname: None):
        """One look at the printer (status dict of its driver); lookup(file name) gives the queue item."""
        try:
            self._observe(st, lookup)
        except Exception:
            traceback.print_exc()

    def _observe(self, st, lookup):
        state, fname, now = st.get("state"), st.get("file") or "", self.clock()
        cur = self.cur
        if not self.setup()["on"]:
            if cur:
                self._close(cur, now)
            return
        # Not heard of for long: it broke off, unless the printer says it is still that same print.
        if cur and state in ("printing", "paused", *_ENDED) and now - cur["seen"] > self._stale(cur):
            elapsed = st.get("total_duration", st.get("print_duration"))
            if state in _ENDED or (elapsed is not None and now - elapsed > cur["seen"] + 120):
                with self.lock:
                    self._close(cur, cur["seen"])
                cur = None
        if state in ("printing", "paused") and fname:
            if cur and cur["file"] != fname:
                self._close(cur, cur["seen"])
                cur = None
            if cur is None:
                elapsed = st.get("total_duration") or st.get("print_duration") or 0
                with self.lock:
                    cur = None if self.looked else self._resume(fname, elapsed, now)
                    self.looked = True
                    if cur is None:
                        cur = {"id": secrets.token_hex(4), "file": fname, "title": "", "queue_id": "",
                               "start": int(now - elapsed), "end": None, "seen": 0, "every": EVERY_S,
                               "frames": [], "keep": False, "tried": 0}
                        it = lookup(fname)
                        if it:
                            cur.update(title=it.get("title", ""), queue_id=it.get("id", ""))
                    self.cur = cur
            printing = state == "printing"      # a pause adds no picture, only the note that it is still there
            due = now - cur.get("tried" if printing else "seen", 0) >= cur["every"]
            jpg = self._picture() if due and printing else None
            if due:
                with self.lock:
                    cur["seen"] = int(now)
                    if printing:
                        cur["tried"] = now
                    if jpg:
                        self._add(cur, jpg, now)
                    self._save(cur)
        elif state in _ENDED:
            if cur:
                jpg = self._picture() if cur["frames"] else None
                with self.lock:
                    if jpg:
                        self._add(cur, jpg, now)
                    self._close(cur, now)
            elif not self.looked:       # it ended while the site was not running
                with self.lock:
                    self.looked = True
                    for r in self.all():
                        if r["end"] is None:
                            self._close(r, r["seen"])

    # ---------------------------------------------------------- For the page
    @staticmethod
    def _stale(r):
        return max(900, 3 * r["every"])

    def view(self, r, frames=False):
        out = {"id": r["id"], "file": r["file"], "title": r["title"], "queue_id": r["queue_id"],
               "start": r["start"], "end": r["end"], "keep": bool(r.get("keep")), "count": len(r["frames"]),
               "last": r["frames"][-1],
               # in the server's clock, like the History's own times; the browser's may be another zone
               "ended": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["end"] or r["start"])),
               "recording": r["end"] is None and self.clock() - r["seen"] < self._stale(r)}
        if frames:
            out["frames"] = r["frames"]
        return out

    def listing(self):
        recs, size = self.all(), 0
        for r in recs:
            try:
                size += sum(e.stat().st_size for e in os.scandir(self._dir(r["id"])) if e.is_file())
            except OSError:
                pass
        return dict(self.setup(), bytes=size, items=[self.view(r) for r in recs])


RECORDER = Recorder()


# -------------------------------------------------------------- Save as a file
class _Frame:
    """A picture that is read only when the encoder asks for it, so memory holds one frame and not all."""
    mode, has_transparency_data, n_frames = "x", False, 1

    def __init__(self, path, size):
        self.path, self.size = path, size

    def seek(self, n):
        pass

    def load(self):
        pass

    def convert(self, mode):
        with Image.open(self.path) as im:
            im = im.convert(mode)
        return im if im.size == self.size else im.resize(self.size)


def encode(paths, out):
    """An animated WebP of the pictures, written to out (runs in the helper process)."""
    with Image.open(paths[-1]) as im:
        first = _Frame(paths[0], im.size).convert("RGB")
        size = im.size
    rest = [_Frame(p, size) for p in paths[1:]]
    tmp = f"{out}.{os.getpid()}.tmp"
    try:
        first.save(tmp, "WEBP", save_all=True, append_images=rest, loop=0, quality=70, method=0,
                   duration=[FRAME_MS] * len(rest) + [LAST_MS])
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


_export_lock = threading.Lock()


def export(tid, rec=None):
    """-> the path of the recording's WebP, made now unless the same one is already in the cache."""
    import media
    rec = rec or RECORDER
    with _export_lock:
        r = rec.get(tid)
        folder = os.path.join(CACHE, "timelapse")
        os.makedirs(folder, exist_ok=True)
        out = os.path.join(folder, f"{tid}-{len(r['frames'])}-{r['frames'][-1]}.webp")
        if not os.path.isfile(out):
            for old in os.listdir(folder):      # one file at a time is kept: they can be made again
                os.remove(os.path.join(folder, old))
            paths = [p for p in (rec.frame_path(tid, t) for t in r["frames"]) if os.path.isfile(p)]
            if not paths:
                raise NotFound(tid)
            try:
                media.run_child("timelapse", paths[-1], remember=False, frames=paths, out=out)
            except ModelTooBig:
                raise AppError("The server has too little memory to make this file.", status=413, code="too_large")
        return out


# -------------------------------------------------------------- Routes
def handle_get(handler, path, heavy):
    """-> True when the path was one of the time-lapse's."""
    if path == "/api/timelapse":
        handler.send_json(RECORDER.listing())
        return True
    m = _RE_ONE.match(path)
    if m:
        handler.send_json(RECORDER.view(RECORDER.get(m.group(1)), frames=True))
        return True
    m = _RE_FRAME.match(path)
    if m:
        p = RECORDER.frame_path(m.group(1), m.group(2))
        if not os.path.isfile(p):
            raise NotFound(path)
        handler.send_file(p, "image/jpeg", {})
        return True
    m = _RE_FILE.match(path)
    if m:
        heavy()
        r = RECORDER.get(m.group(1))
        stem = r["title"] or os.path.splitext(r["file"].rsplit("/", 1)[-1])[0] or "print"
        name = f"{stem[:60]} {time.strftime('%Y-%m-%d', time.localtime(r['start']))} time-lapse.webp"
        handler.send_file(export(r["id"]), "image/webp",
                          {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(name, safe="")})
        return True
    return False


def handle_post(handler, path):
    if path == "/api/timelapse":
        handler.send_json(RECORDER.set_setup(handler.body_json()))
        return True
    m = _RE_ONE.match(path)
    if m:
        handler.send_json(RECORDER.set_keep(m.group(1), handler.body_json().get("keep") is True))
        return True
    return False
