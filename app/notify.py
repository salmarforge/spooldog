"""One message when a print finishes, pauses or stops with an error, sent to an address the person sets under
Setup: a Discord webhook or any plain webhook. Off until an address is saved.

The printer watcher hands every look at the printer to WATCH.observe(); what to say is decided there and sent
from a thread of its own, so a slow address never holds the watcher up. The print being followed is written down
before a message leaves, so a restart of the site repeats nothing.

The address is a secret: it lives in <data>/notify.json (readable by the site only, never in a backup), is never
given to the page, and errors and the log only name what went wrong, never where.

A plain webhook gets a JSON POST: {"event": finished|paused|failed|test, "title", "text", "file", "seconds",
"grams", "reason", "time", "photo_base64" (a JPEG, or null)}. A Discord webhook gets the text and the photo.
"""
import base64
import json
import os
import queue
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import printers
from config import DATA, SITE_NAME, ValidationError, log
from timelapse import shrink

TIMEOUT = 15
RETRY_S = (30, 120, 600)        # only after a try that surely did not arrive
PARK_S = 4                      # the head parks first, then the whole print is in view
SETTLED_S = 30                  # a pause counts as a new one after this long printing
G_PER_MM = 0.00298              # 1.75 mm PLA, when nothing better is known
_DISCORD = re.compile(r"^https://(?:\w+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/", re.I)
_HEAD = {"finished": "is finished", "paused": "is paused", "failed": "stopped with an error"}


class SendError(Exception):
    """In words for the page. again: it surely did not arrive, so trying once more can't make a second message."""
    def __init__(self, text, again=False):
        super().__init__(text)
        self.again = again


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def clean_url(v):
    u = v.strip() if isinstance(v, str) else ""
    try:
        p = urllib.parse.urlsplit(u)
        ok = p.scheme.lower() in ("http", "https") and p.hostname and "@" not in p.netloc and (p.port or 1)
    except ValueError:
        ok = False
    if not ok or len(u) > 2000 or not re.fullmatch(r"[\x21-\x7e]+", u):
        raise ValidationError("Paste the whole webhook address; it starts with https:// or http://.")
    return u


def _post(url, body, ctype):
    try:
        req = urllib.request.Request(url, body, {"Content-Type": ctype, "User-Agent": "Spooldog"}, method="POST")
        with _opener.open(req, timeout=TIMEOUT) as r:
            r.read(1000)
    except urllib.error.HTTPError as e:
        code = e.code
        e.close()
        why = "it does not know this webhook (is the address complete?)" if code in (401, 403, 404) else \
            "it wants fewer messages for now" if code == 429 else \
            "it points to another address" if 300 <= code < 400 else f"it answered with error {code}"
        raise SendError(f"The message was not accepted: {why}.", again=code == 429) from None
    except urllib.error.URLError:       # no such host, refused, no connection
        raise SendError("The address could not be reached.", again=True) from None
    except UnicodeError:                # a host name that cannot be encoded: nothing was sent
        raise SendError("The address could not be reached.") from None
    except Exception:                   # it was sent, but no proper answer came: it may have arrived
        raise SendError("The address gave no answer.") from None


def send(url, msg, photo):
    """One message to one address; raises SendError."""
    if not _DISCORD.match(url):
        body = dict(msg, photo_base64=base64.b64encode(photo).decode() if photo else None)
        return _post(url, json.dumps(body, ensure_ascii=False).encode(), "application/json")
    first, _, rest = msg["text"].partition("\n")
    esc = lambda s: re.sub(r"([\\*_~`|>\[\]#<])", r"\\\1", s)       # noqa: E731  a file name is not markup
    payload = json.dumps({"content": (f"**{esc(first)}**\n{esc(rest)}").strip()[:1900], "allowed_mentions": {"parse": []}})
    if not photo:
        return _post(url, payload.encode(), "application/json")
    edge = secrets.token_hex(16)
    body = (f'--{edge}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n'
            f'{payload}\r\n--{edge}\r\nContent-Disposition: form-data; name="files[0]"; filename="print.jpg"\r\n'
            "Content-Type: image/jpeg\r\n\r\n").encode() + photo + f"\r\n--{edge}--\r\n".encode()
    return _post(url, body, "multipart/form-data; boundary=" + edge)


def _took(s):
    m = round(s / 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{max(m, 1)} min"


def _name(fname):
    return re.sub(r"_+", " ", os.path.splitext(fname.rsplit("/", 1)[-1])[0]).strip() or "A print"


class Watch:
    def __init__(self, data=DATA, camera=None, jobs=None, clock=time.time, sleep=time.sleep):
        self.file = os.path.join(data, "notify.json")
        self.camera = camera or printers.camera_frame
        self.jobs = jobs or (lambda: printers.driver().jobs(10))
        self.clock, self.sleep = clock, sleep
        self.lock = threading.RLock()
        self.born, self.looked = clock(), False
        self.last = None                # how the last message went, for Setup
        self.queue, self.thread = queue.Queue(), None
        d = self._load()
        self.url, self.since, self.job = d["url_secret"], d["since"], d["job"]

    # ---------------------------------------------------------- Kept on disk
    def _load(self):
        try:
            with open(self.file, encoding="utf-8") as f:
                d = json.load(f)
            job = d.get("job")
            if job is not None:
                job = {"file": str(job["file"]), "start": float(job["start"]), "paused": job.get("paused") is True,
                       "secs": float(job.get("secs") or 0), "mm": float(job.get("mm") or 0),
                       "prog": float(job.get("prog") or 0), "again": 0}
            return {"url_secret": str(d.get("url_secret") or ""), "since": float(d.get("since") or 0), "job": job}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return {"url_secret": "", "since": 0, "job": None}

    def _save(self):
        tmp = f"{self.file}.{os.getpid()}.{threading.get_ident()}.tmp"
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump({"url_secret": self.url, "since": self.since, "job": self.job}, f)
        os.replace(tmp, self.file)

    def _note(self):
        """Write down the print being followed; off, there is nothing to keep."""
        if self.url:
            try:
                self._save()
            except OSError as e:
                log(f"print messages: the state could not be saved ({type(e).__name__})")

    # ---------------------------------------------------------- Setup
    def public(self):
        """What the page gets: whether there is an address and of which kind, never the address."""
        kind = ("discord" if _DISCORD.match(self.url) else "webhook") if self.url else ""
        return {"on": bool(self.url), "kind": kind, "last": self.last}

    def set(self, body):
        """{"url": address} switches on or changes the address, {"url": ""} switches off and forgets it."""
        if not isinstance(body.get("url"), str):
            raise ValidationError("Send the address as url; an empty one switches the messages off.")
        url = clean_url(body["url"]) if body["url"].strip() else ""
        with self.lock:
            old = self.url, self.since
            if url and not self.url:
                self.since = self.clock()       # a print already running stays quiet
            self.url = url
            try:
                self._save()
            except OSError:
                self.url, self.since = old
                raise
            if url != old[0]:
                self.last = None
        return self.public()

    def test(self, body):
        """A message now, to the address typed (not saved yet) or else the saved one. -> {"ok", "message"}"""
        url = clean_url(body["url"]) if body.get("url") else self.url
        if not url:
            raise ValidationError("Paste a webhook address first.")
        photo = self._photo()
        text = f"Test from {SITE_NAME}\nPrint messages will arrive here."
        try:
            send(url, self._message("test", "Test", text), photo)
        except SendError as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True, "message": "Sent, with a camera photo." if photo else "Sent, without a photo: no camera answered."}

    # ---------------------------------------------------------- Following the printer
    def observe(self, st, lookup=lambda fname: None, kept=()):
        """One look at the printer (status dict of its driver). lookup(file name) gives the queue item; kept are
        camera pictures from the end of the print, newest last."""
        try:
            with self.lock:
                self._observe(st, lookup, kept)
                self.looked = True
        except Exception as e:
            log(f"print messages: {type(e).__name__}")

    def _observe(self, st, lookup, kept):
        state, fname, now, job = st.get("state"), st.get("file") or "", self.clock(), self.job
        if state in ("printing", "paused") and fname:
            took = st.get("total_duration") or st.get("print_duration") or 0
            secs = st.get("print_duration") or 0
            if job is None or job["file"] != fname or 0 < secs < job["secs"] - 60:  # less time than before: printed again
                # The first look after a restart, at a printer that does not tell how long it has been busy, with
                # the messages switched on since: it may well have started before that.
                unsure = not took and not self.looked and self.since >= self.born
                job = self.job = {"file": fname, "start": 0 if unsure else now - took, "paused": False,
                                  "secs": 0, "mm": 0, "prog": 0, "again": 0}
                self._note()
            job["secs"] = max(job["secs"], secs)
            job["mm"] = max(job["mm"], st.get("filament_mm") or 0)
            job["prog"] = max(job["prog"], st.get("progress") or 0)
            if state == "paused":
                job["again"] = 0
                if not job["paused"]:
                    job["paused"] = True
                    self._note()
                    self._tell("paused", job, st, lookup)
            elif job["paused"]:
                job["again"] = job["again"] or now
                if now - job["again"] >= SETTLED_S:
                    job["paused"], job["again"] = False, 0
                    self._note()
        elif job and state in ("complete", "error", "cancelled", "standby"):
            self.job = None
            self._note()
            if fname and fname != job["file"]:
                return              # another print came and went while nobody looked
            job["secs"] = max(job["secs"], st.get("print_duration") or 0)
            job["mm"] = max(job["mm"], st.get("filament_mm") or 0)
            # Stopped by a person: they know. Gone to standby unseen: the printer's own list says how it ended.
            event = {"complete": "finished", "error": "failed", "standby": "ended"}.get(state)
            if event:
                self._tell(event, job, st, lookup, kept)

    def _tell(self, event, job, st, lookup, kept=()):
        if not self.url or job["start"] < self.since:
            return
        it = lookup(job["file"]) or {}
        self.queue.put({"event": event, "job": dict(job), "title": it.get("title") or _name(job["file"]),
                        "estimate": (it.get("estimate") or {}).get("grams"), "layer": st.get("layer"),
                        "layers": st.get("layers"), "why": [str(w) for w in st.get("why") or []],
                        "at": self.clock(), "kept": kept[-1] if kept else None})
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    # ---------------------------------------------------------- Sending
    def _run(self):
        while True:
            e = self.queue.get()
            try:
                self._deliver(e)
            except Exception as x:      # its words could hold the address
                log(f"print messages: {type(x).__name__}")
            finally:
                self.queue.task_done()

    def _photo(self, kept=None):
        for take in ((lambda: kept) if kept else self.camera, self.camera):
            try:
                return shrink(take())
            except Exception:
                continue
        return None

    def _record(self, job):
        """The printer's own entry of this print, when it keeps a list."""
        try:
            return next((j for j in self.jobs() if j.get("filename") == job["file"]
                         and (j.get("start_time") or 0) >= job["start"] - 300), {})
        except Exception:
            return {}

    def _message(self, event, title, text, file="", seconds=None, grams=None, reason="", at=None):
        return {"event": event, "title": title, "text": text, "file": file, "seconds": seconds, "grams": grams,
                "reason": reason, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(at or self.clock()))}

    def _deliver(self, e):
        job, event = e["job"], e["event"]
        if event == "paused":
            self.sleep(PARK_S)
        photo = self._photo(e["kept"])
        rec = self._record(job)
        if event == "ended":
            how = rec.get("status") if rec.get("end_time") else None
            event = "finished" if how == "completed" or (how is None and job["prog"] >= 0.99) else \
                None if how in (None, "cancelled") else "failed"
            if event is None:
                return
        meta = rec.get("metadata") or {}
        weight, length, mm = meta.get("filament_weight_total"), meta.get("filament_total"), job["mm"]
        whole, exact = weight or e["estimate"], False
        if event == "finished" and whole:
            grams, exact = float(whole), True
        elif mm:
            grams = float(weight) * mm / float(length) if weight and length else mm * G_PER_MM
        else:
            grams = float(whole or 0) * job["prog"]
        secs = int(rec.get("print_duration") or 0) or int(job["secs"]) or \
            (int(e["at"] - job["start"]) if job["start"] else 0)
        reason = "; ".join(e["why"])[:200] if event != "finished" else ""
        facts = [_took(secs)] if secs else []
        if grams >= 0.5:
            facts.append(f"{'' if exact else 'about '}{grams:.0f} g")
        if event != "finished" and e["layer"] and e["layers"]:
            facts.append(f"layer {e['layer']} of {e['layers']}")
        lines = [f"{e['title']} {_HEAD[event]}", " · ".join(facts), f"The printer says: {reason}" if reason else ""]
        msg = self._message(event, e["title"], "\n".join(x for x in lines if x), job["file"], secs or None,
                            round(grams, 1) or None, reason, e["at"])
        for wait in RETRY_S + (None,):
            url = self.url
            if not url:
                return          # switched off meanwhile
            try:
                send(url, msg, photo)
                self._said(True, f"{e['title']} {_HEAD[event]}", e["at"])
                return
            except SendError as x:
                self._said(False, str(x), e["at"])
                log(f"print messages: {x}")
                if wait is None or not x.again:
                    return
            self.sleep(wait)

    def _said(self, ok, text, at):
        self.last = {"ok": ok, "text": text, "at": time.strftime("%Y-%m-%d %H:%M", time.localtime(at))}


WATCH = Watch()


# -------------------------------------------------------------- Routes (a person only: agents have no route here)
def handle_get(handler, path):
    if path != "/api/notify":
        return False
    handler.send_json(WATCH.public())
    return True


def handle_post(handler, path):
    if path not in ("/api/notify", "/api/notify/test"):
        return False
    body = handler.body_json()
    handler.send_json(WATCH.test(body) if path.endswith("/test") else WATCH.set(body))
    return True
