"""Printer drivers: one small read-only client per kind of printer, all answering in the same words.

SAFETY INVARIANT: a driver only reads. It never starts, pauses, cancels or changes anything on a printer.
(HTTP drivers issue GET only. The Bambu driver listens to the printer's own status reports and asks once
per connection for a full report.)

A driver answers:
  status()      {"state": printing|paused|complete|cancelled|error|standby, "file", "progress" 0..1,
                 "print_duration" s, "total_duration" s, "left" s or None, "layer", "layers", "filament_mm",
                 "z" mm or None, "why": [text the printer gives for a pause or error]}; raises when unreachable
  jobs(limit)   finished jobs, newest first: {"job_id", "filename", "status": completed|cancelled|error,
                 "start_time", "end_time", "print_duration", "filament_used" mm, "metadata": {}}
  loaded()      {"state", "heads": [{"head", "vendor", "type", "sub", "hex", "present", "nozzle"}]}
  camera()      one JPEG frame from the printer's own camera; raises when it has none
  has_file(n)   whether a job file of that name is still on the printer
  read_file(n)  that job file as a stream of chunks (a download), or None when this printer can't give it

A printer with no job list of its own (keeps_history False) gets one kept by the site: JobLog writes down each
job the status watcher saw end.

Adding a printer: subclass Driver, fill in status() and what else the printer can answer, add it to KINDS.
"""
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import urllib.request

from config import CAMERA_URL, DATA, PRINTER_KEY, PRINTER_KIND, PRINTER_SERIAL, PRINTER_URL, log


def http_get(url, headers=None, timeout=4.0, max_bytes=5 * 1024 * 1024):
    req = urllib.request.Request(url, method="GET", headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if (r.headers.get("Content-Type") or "").lower().startswith("multipart/"):
            return _first_jpeg(r, max_bytes)        # an MJPEG stream: one frame of it is the picture
        return r.read(max_bytes)


def http_chunks(url, headers=None, timeout=20.0):
    """A file as a stream of chunks, never all of it in memory. The caller decides when it has had enough."""
    req = urllib.request.Request(url, method="GET", headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        while True:
            c = r.read(1 << 18)
            if not c:
                return
            yield c


def _first_jpeg(r, max_bytes):
    buf = b""
    while len(buf) < max_bytes:
        chunk = r.read(16384)
        if not chunk:
            break
        buf += chunk
        a = buf.find(b"\xff\xd8")
        b = buf.find(b"\xff\xd9", a + 2) if a >= 0 else -1
        if b > 0:
            return buf[a:b + 2]
    raise OSError("no picture in the camera stream")


def _same_host(url, base):
    """A camera address the printer gives, made reachable from here: a relative one, or one that says
    localhost, is on the printer's own host (its web port, not the API port)."""
    b = urllib.parse.urlsplit(base)
    u = urllib.parse.urlsplit(url)
    if not u.netloc:
        return f"{b.scheme}://{b.hostname}" + (url if url.startswith("/") else "/" + url)
    if u.hostname in ("127.0.0.1", "localhost", "::1"):
        return urllib.parse.urlunsplit((u.scheme, b.hostname + (f":{u.port}" if u.port else ""), u.path, u.query, ""))
    return url


class Driver:
    kind = ""
    label = ""
    keeps_history = False

    def __init__(self, url, key="", serial=""):
        self.url, self.key, self.serial = url.rstrip("/"), key, serial

    def headers(self):
        return {}

    def get(self, path, timeout=4.0, max_bytes=5 * 1024 * 1024):
        return http_get(self.url + path, self.headers(), timeout, max_bytes)

    def get_json(self, path, timeout=4.0):
        raw = self.get(path, timeout, 2 * 1024 * 1024)
        return json.loads(raw) if raw.strip() else {}

    def status(self):
        raise NotImplementedError

    def jobs(self, limit=40):
        return JOBLOG.list(limit)

    def loaded(self):
        return {"state": self.status().get("state", ""), "heads": []}

    def camera(self):
        raise OSError("this printer has no camera the site can read; set PRINTS_CAMERA_URL")

    def has_file(self, name):
        return False

    def read_file(self, name):
        return None


# ---------- Klipper with Moonraker (Voron, Sovol, Qidi, Creality K, Snapmaker U1, any printer running Klipper)

class Moonraker(Driver):
    kind, label, keeps_history = "moonraker", "Klipper (Moonraker)", True
    _CAMS = ("/server/files/camera/monitor.jpg",)       # Snapmaker U1's own frame; other printers list webcams

    def __init__(self, *a):
        super().__init__(*a)
        self._cam = None

    def headers(self):
        return {"X-Api-Key": self.key} if self.key else {}

    def status(self):
        st = self.get_json(
            "/printer/objects/query?print_stats&virtual_sdcard=progress&display_status=progress"
            "&toolhead=position&exception_manager", 3.0)["result"]["status"]
        ps = st.get("print_stats") or {}
        info = ps.get("info") or {}
        why = []
        for e in ((st.get("exception_manager") or {}).get("exceptions") or []) + [ps.get("exception") or {}]:
            if isinstance(e, dict):
                t = " ".join(str(e[k]) for k in ("message", "msg", "name", "code", "id") if e.get(k))
                if t and t not in why:
                    why.append(t)
        if ps.get("message"):
            why.append(str(ps["message"]))
        pos = (st.get("toolhead") or {}).get("position") or []
        return {
            "state": ps.get("state", ""),
            "file": ps.get("filename") or "",
            "progress": (st.get("display_status") or {}).get("progress") or (st.get("virtual_sdcard") or {}).get("progress") or 0,
            "print_duration": ps.get("print_duration") or 0,
            "total_duration": ps.get("total_duration") or 0,
            "left": None,
            "layer": info.get("current_layer"),
            "layers": info.get("total_layer"),
            "filament_mm": ps.get("filament_used") or 0,
            "z": float(pos[2]) if len(pos) > 2 else None,
            "why": why,
        }

    def jobs(self, limit=40):
        return self.get_json(f"/server/history/list?limit={int(limit)}&order=desc", 5.0)["result"]["jobs"]

    def loaded(self):
        st = self.get_json(
            "/printer/objects/query?print_task_config=filament_vendor,filament_type,"
            "filament_sub_type,filament_color_rgba,filament_exist&print_stats=state"
            "&extruder=nozzle_diameter&extruder1=nozzle_diameter&extruder2=nozzle_diameter&extruder3=nozzle_diameter",
            3.0)["result"]["status"]
        cfg = st.get("print_task_config") or {}       # printers that know their spools (Snapmaker U1); else no heads
        heads = []
        n = len(cfg.get("filament_type", []))
        for i in range(n):
            pick = lambda k, d="": (cfg.get(k) or [d] * n)[i]  # noqa: E731
            rgba = pick("filament_color_rgba") or ""
            heads.append({
                "head": i + 1,
                "vendor": pick("filament_vendor"),
                "type": pick("filament_type"),
                "sub": pick("filament_sub_type"),
                "hex": ("#" + rgba[:6].upper()) if len(rgba) >= 6 else "",
                "present": bool(pick("filament_exist", True)),
                "nozzle": float((st.get("extruder" + (str(i) if i else "")) or {}).get("nozzle_diameter") or 0.4),
            })
        return {"state": (st.get("print_stats") or {}).get("state", ""), "heads": heads}

    def _cam_urls(self):
        urls = [self.url + p for p in self._CAMS]
        try:
            for w in self.get_json("/server/webcams/list", 3.0)["result"]["webcams"]:
                if w.get("enabled", True) and w.get("snapshot_url"):
                    urls.append(_same_host(w["snapshot_url"], self.url))
        except Exception:
            pass
        return urls

    def camera(self):
        if self._cam:
            try:
                return http_get(self._cam, self.headers())
            except Exception:
                self._cam = None
        for u in self._cam_urls():
            try:
                raw = http_get(u, self.headers())
                if raw:
                    self._cam = u
                    return raw
            except Exception:
                continue
        raise OSError("no camera answered")

    def has_file(self, name):
        data = self.get_json("/server/files/metadata?filename=" + urllib.parse.quote(name))
        return bool(data.get("result", {}).get("size"))

    def read_file(self, name):
        return http_chunks(self.url + "/server/files/gcodes/" + urllib.parse.quote(name), self.headers())


# ---------- OctoPrint (any printer on a Pi with OctoPrint)

class OctoPrint(Driver):
    kind, label = "octoprint", "OctoPrint"

    def headers(self):
        return {"X-Api-Key": self.key} if self.key else {}

    def status(self):
        d = self.get_json("/api/job", 4.0)
        text = str(d.get("state") or "")
        low = text.lower()
        job, prog = d.get("job") or {}, d.get("progress") or {}
        f = job.get("file") or {}
        fname = f.get("path") or f.get("name") or ""
        pct = float(prog.get("completion") or 0)
        if low.startswith("printing") or low.startswith("resuming") or low.startswith("finishing"):
            state = "printing"
        elif low.startswith("paus"):
            state = "paused"
        elif low.startswith("cancel"):
            state = "cancelled"
        elif "error" in low:
            state = "error"
        elif low.startswith("offline") or low.startswith("closed") or low.startswith("detect") or low.startswith("opening") or low.startswith("connecting"):
            raise OSError("OctoPrint is not connected to the printer")
        else:
            state = "complete" if fname and pct >= 100 else "standby"
        used = sum(float((t or {}).get("length") or 0) for t in (job.get("filament") or {}).values() if isinstance(t, dict))
        return {
            "state": state, "file": fname, "progress": pct / 100.0,
            "print_duration": prog.get("printTime") or 0, "total_duration": prog.get("printTime") or 0,
            "left": prog.get("printTimeLeft"), "layer": None, "layers": None,
            "filament_mm": used * pct / 100.0 if used else 0, "z": None,
            "why": [text] if state == "error" else [],
        }

    def camera(self):
        urls = []
        try:
            cam = self.get_json("/api/settings", 4.0).get("webcam") or {}
            if cam.get("snapshotUrl"):
                urls.append(_same_host(cam["snapshotUrl"], self.url))
        except Exception:
            pass
        urls.append(_same_host("/webcam/?action=snapshot", self.url))
        for u in urls:
            try:
                raw = http_get(u)
                if raw:
                    return raw
            except Exception:
                continue
        raise OSError("no camera answered")

    def has_file(self, name):
        try:
            return bool(self.get_json("/api/files/local/" + urllib.parse.quote(name)).get("name"))
        except Exception:
            return False

    def read_file(self, name):
        return http_chunks(self.url + "/downloads/files/local/" + urllib.parse.quote(name), self.headers())


# ---------- PrusaLink (Prusa MK4, MK3.9, MINI, XL, Core One, and MK3 with a PrusaLink Pi)

class PrusaLink(Driver):
    kind, label = "prusalink", "PrusaLink"
    _STATES = {"PRINTING": "printing", "PAUSED": "paused", "ATTENTION": "paused", "FINISHED": "complete",
               "STOPPED": "cancelled", "ERROR": "error"}

    def headers(self):
        return {"X-Api-Key": self.key} if self.key else {}

    def status(self):
        d = self.get_json("/api/v1/status", 4.0)
        pr = d.get("printer") or {}
        raw = str(pr.get("state") or "").upper()
        state = self._STATES.get(raw, "standby")
        job = {}
        if state != "standby":
            try:
                job = self.get_json("/api/v1/job", 4.0)        # empty answer when there is no job
            except Exception:
                job = {}
        f = job.get("file") or {}
        sj = d.get("job") or {}
        took = job.get("time_printing") or sj.get("time_printing") or 0
        left = job.get("time_remaining") if job.get("time_remaining") is not None else sj.get("time_remaining")
        return {
            "state": state, "file": f.get("display_name") or f.get("name") or "",
            "progress": float(job.get("progress") or sj.get("progress") or 0) / 100.0,
            "print_duration": took, "total_duration": took, "left": left, "layer": None, "layers": None,
            "filament_mm": 0, "z": pr.get("axis_z"),
            "why": ["The printer needs attention"] if raw == "ATTENTION" else [],
            "job_id": job.get("id") or sj.get("id"),
        }

    def has_file(self, name):
        for store in ("usb", "local"):
            try:
                if self.get_json(f"/api/v1/files/{store}/" + urllib.parse.quote(name)).get("name"):
                    return True
            except Exception:
                continue
        return False


# ---------- Bambu Lab on the local network (the printer's own MQTT reports; experimental)

class Bambu(Driver):
    """Listens to the status the printer publishes on its own network port. Needs the printer's address, its
    access code (PRINTS_PRINTER_KEY) and serial number (PRINTS_PRINTER_SERIAL). The camera is not read here:
    give a snapshot address in PRINTS_CAMERA_URL if you bridge it."""
    kind, label = "bambu", "Bambu Lab (local network)"
    _STATES = {"RUNNING": "printing", "PREPARE": "printing", "SLICING": "printing", "PAUSE": "paused",
               "FINISH": "complete", "FAILED": "error", "IDLE": "standby"}

    def __init__(self, *a):
        super().__init__(*a)
        u = urllib.parse.urlsplit(self.url if "://" in self.url else "mqtts://" + self.url)
        self.tls = u.scheme != "mqtt"
        self.host, self.port = u.hostname, u.port or (8883 if self.tls else 1883)
        self.last, self.seen, self.lock = {}, 0.0, threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    # A minimal MQTT 3.1.1 client: connect, subscribe to the report topic, read what is published.
    @staticmethod
    def _s(b):
        b = b.encode() if isinstance(b, str) else b
        return struct.pack(">H", len(b)) + b

    @staticmethod
    def _packet(head, body):
        n, out = len(body), b""
        while True:
            d, n = n % 128, n // 128
            out += bytes([d | (128 if n else 0)])
            if not n:
                return bytes([head]) + out + body

    @staticmethod
    def _read(sock, n):
        buf = b""
        while len(buf) < n:
            c = sock.recv(n - len(buf))
            if not c:
                raise OSError("connection closed")
            buf += c
        return buf

    def _next(self, sock):
        head = self._read(sock, 1)[0]
        n, shift = 0, 0
        while True:
            d = self._read(sock, 1)[0]
            n |= (d & 127) << shift
            shift += 7
            if not d & 128:
                break
        return head, self._read(sock, n)

    def _session(self):
        sock = socket.create_connection((self.host, self.port), timeout=10)
        if self.tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)      # the printer signs its own certificate
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            sock = ctx.wrap_socket(sock, server_hostname=self.host)
        try:
            cid = "spooldog-" + os.urandom(4).hex()
            sock.sendall(self._packet(0x10, self._s("MQTT") + bytes([4, 0xC2]) + struct.pack(">H", 60)
                                      + self._s(cid) + self._s("bblp") + self._s(self.key)))
            head, body = self._next(sock)
            if head >> 4 != 2 or len(body) < 2 or body[1] != 0:
                raise OSError("the printer refused the access code")
            sock.sendall(self._packet(0x82, struct.pack(">H", 1) + self._s(f"device/{self.serial}/report") + b"\x00"))
            ask = json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}).encode()
            sock.sendall(self._packet(0x30, self._s(f"device/{self.serial}/request") + ask))
            sock.settimeout(30)
            while True:
                try:
                    head, body = self._next(sock)
                except socket.timeout:
                    sock.sendall(b"\xc0\x00")       # ping: still here
                    continue
                if head >> 4 != 3:
                    continue
                tl = struct.unpack(">H", body[:2])[0]
                off = 2 + tl + (2 if head & 0x06 else 0)
                try:
                    msg = json.loads(body[off:])
                except ValueError:
                    continue
                if isinstance(msg.get("print"), dict):
                    with self.lock:
                        self.last.update(msg["print"])      # small printers send only what changed
                        self.seen = time.time()
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _run(self):
        while True:
            try:
                self._session()
            except Exception as e:
                log(f"bambu: {repr(e)[:120]}")
            time.sleep(15)

    def _now(self):
        with self.lock:
            if not self.last or time.time() - self.seen > 180:
                raise OSError("no report from the printer")
            return dict(self.last)

    def status(self):
        p = self._now()
        raw = str(p.get("gcode_state") or "").upper()
        state = self._STATES.get(raw, "standby")
        err = str(p.get("print_error") or "0")
        if raw == "FAILED" and err in ("0", ""):
            state = "cancelled"         # stopped by hand reports as failed with no error code
        left = p.get("mc_remaining_time")
        return {
            "state": state, "file": str(p.get("subtask_name") or p.get("gcode_file") or ""),
            "progress": float(p.get("mc_percent") or 0) / 100.0,
            "print_duration": 0, "total_duration": 0,
            "left": int(left) * 60 if left not in (None, "") else None,
            "layer": p.get("layer_num"), "layers": p.get("total_layer_num"),
            "filament_mm": 0, "z": None,
            "why": [f"Printer error code {err}"] if err not in ("0", "") else [],
        }

    def loaded(self):
        p = self._now()
        nozzle = float(p.get("nozzle_diameter") or 0.4)
        heads = []
        for unit in ((p.get("ams") or {}).get("ams") or []):
            for tray in unit.get("tray") or []:
                col = str(tray.get("tray_color") or "")
                heads.append({
                    "head": int(unit.get("id") or 0) * 4 + int(tray.get("id") or 0) + 1,
                    "vendor": "", "type": tray.get("tray_type") or "", "sub": tray.get("tray_sub_brands") or "",
                    "hex": ("#" + col[:6].upper()) if len(col) >= 6 else "",
                    "present": bool(tray.get("tray_type")), "nozzle": nozzle,
                })
        return {"state": self._STATES.get(str(p.get("gcode_state") or "").upper(), "standby"), "heads": heads}


KINDS = {c.kind: c for c in (Moonraker, OctoPrint, PrusaLink, Bambu)}


# ---------- The site's own list of finished jobs, for printers that keep none

class JobLog:
    """Each job the watcher saw end, newest first, in <data>/printer-jobs.json."""

    def __init__(self, path, keep=200):
        self.path, self.keep, self.lock = path, keep, threading.Lock()
        self.cur = None

    def _load(self):
        try:
            with open(self.path) as f:
                return json.load(f).get("jobs", [])
        except (OSError, ValueError):
            return []

    def list(self, limit=40):
        with self.lock:
            return self._load()[:limit]

    def observe(self, st, now=None):
        """One look at the printer. A job that was running and now is not gets written down once."""
        now = now or time.time()
        state, fname = st.get("state"), st.get("file") or ""
        if state in ("printing", "paused") and fname:
            took = st.get("print_duration") or 0
            if not self.cur or self.cur["filename"] != fname:
                self.cur = {"filename": fname, "start_time": now - took, "print_duration": took, "filament_used": 0}
            self.cur["print_duration"] = max(self.cur["print_duration"], took)
            self.cur["filament_used"] = max(self.cur["filament_used"], st.get("filament_mm") or 0)
            return None
        if not self.cur or state not in ("complete", "cancelled", "error", "standby"):
            return None         # unreachable or unknown: the job may still be running
        j, self.cur = self.cur, None
        j["status"] = {"complete": "completed", "error": "error"}.get(state, "cancelled")
        j["end_time"] = int(now)
        j["start_time"] = int(j["start_time"])
        j["print_duration"] = int(j["print_duration"] or (now - j["start_time"]))
        j["job_id"] = f"{j['filename']}|{j['end_time']}"[:64]
        j["metadata"] = {}
        j["counted"] = j["filament_used"] > 0       # 0 from a printer that does not count its filament says nothing
        with self.lock:
            jobs = [j] + self._load()
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"jobs": jobs[:self.keep]}, f)
            os.replace(tmp, self.path)
        return j


JOBLOG = JobLog(os.path.join(DATA, "printer-jobs.json"))

_driver = [None]
_lock = threading.Lock()


def make(kind, url, key="", serial=""):
    cls = KINDS.get((kind or "moonraker").strip().lower())
    if cls is None:
        raise ValueError(f"unknown printer kind {kind!r}: use one of {', '.join(KINDS)}")
    return cls(url, key, serial)


def driver():
    """The configured printer's driver, or None when no printer is set up."""
    if not PRINTER_URL:
        return None
    with _lock:
        if _driver[0] is None:
            try:
                _driver[0] = make(PRINTER_KIND, PRINTER_URL, PRINTER_KEY, PRINTER_SERIAL)
            except ValueError as e:
                log(f"printer: {e}; using moonraker")
                _driver[0] = Moonraker(PRINTER_URL, PRINTER_KEY, PRINTER_SERIAL)
        return _driver[0]


def camera_frame():
    """One picture: from the camera address if one is set (any snapshot or MJPEG address), else the printer's own."""
    if CAMERA_URL:
        return http_get(CAMERA_URL, timeout=5.0, max_bytes=8 * 1024 * 1024)
    d = driver()
    if d is None:
        raise OSError("no camera set up")
    return d.camera()


def label():
    d = KINDS.get((PRINTER_KIND or "moonraker").strip().lower())
    return d.label if d and PRINTER_URL else ""
