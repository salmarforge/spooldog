"""Scan engine: status, pause and resume, rescan, watching the library for changes, and the Scan issues list.

library.indexer() runs the index passes and asks here whether it may; library.build_index() reports what it could
not read; media.warmer() reports pictures that could not be made and waits while scanning is paused. Everything
here only reads the library; its own files are in the data folder (scan_state.json, scan_issues.json).
"""
import contextlib
import ctypes
import ctypes.util
import errno
import json
import os
import select
import struct
import tarfile
import threading
import time
import zipfile
from functools import lru_cache

import sources
from config import DATA, ROOT, ModelTooBig, NotFound, log, same_version

# Timings (seconds); the tests shorten them.
SAFETY_S = 300          # the index is read again this often whatever the watcher says
SETTLE_S = 5            # after a wake, wait this long so a burst of the app's own changes is read in one pass
QUIET_S = 10            # a change seen is read this long after the last one
MIN_GAP_S = 60          # ... and a watcher never starts a pass sooner than this after the last one started
POLL_S = 60             # where inotify is not available: folder change times are checked this often
WATCH = os.environ.get("SPOOLDOG_WATCH", "auto").strip().lower()     # auto, poll or off

_lock = threading.Lock()
_started = time.time()
_phases = set()                 # "index", "pictures"
_status = {"path": None, "last_done": None, "last_took_s": None, "first_took_s": None, "last_start": 0.0}
_rescan = {"path": None}        # the folder the next pass was asked for
_watch = {"mode": "off"}        # the main library's watcher
_watch_src = {}                 # extra source id -> "inotify" | "polling" | "off"
_paused = None                  # read from scan_state.json on first use
_resume = threading.Event()
_issues = {}                    # path -> {"reason", "seen", "v", "kind": "index"|"picture"}
_ignored = None                 # path -> file version, from scan_issues.json
PICTURES_WANTED = threading.Event()     # an index pass found changes (media.warmer)
_versions = None                # {path: version} of the last pass
_left = None                    # thumbnails still to draw while thumbs_all runs


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def _read(name):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            out = json.load(f)
        return out if isinstance(out, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name, obj):
    path = os.path.join(DATA, name)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as e:
        log("scan: could not save", name, repr(e)[:120])


# ------------------------------------------------------------------ Pause
def paused():
    global _paused
    with _lock:
        if _paused is None:
            _paused = _read("scan_state.json").get("paused") is True
            if not _paused:
                _resume.set()
        return _paused


def set_paused(on):
    global _paused
    paused()
    with _lock:
        _paused = bool(on)
        (_resume.clear if on else _resume.set)()
    _write("scan_state.json", {"paused": bool(on)})
    if not on:
        _wake()         # what changed meanwhile is read now
    log("scan:", "paused" if on else "resumed")


def wait_unpaused(phase="pictures"):
    """Block while scanning is paused (the warmer calls this before each picture)."""
    if not paused():
        return
    with _lock:
        _phases.discard(phase)
    _resume.wait()
    with _lock:
        _phases.add(phase)


def picture_pass(on):
    """The warmer starts (True) or ends (False) a pass over the library."""
    with _lock:
        (_phases.add if on else _phases.discard)("pictures")


def pictures_left(n):
    global _left
    with _lock:
        _left = n


def _wake():
    import library
    library.INDEX_WAKE.set()


# ------------------------------------------------------------------ Index passes (library.indexer / build_index)
def may_index():
    """The indexer asks before each pass: not while paused."""
    return not paused()


@contextlib.contextmanager
def indexing():
    """Around one build_index(): status, timing, and the issues it found (a dict filled by found())."""
    t0 = time.time()
    with _lock:
        _phases.add("index")
        _status["path"], _rescan["path"] = _rescan["path"], None
        _status["last_start"] = t0
    found = {}
    ok = False
    try:
        yield found
        ok = True
    finally:
        took = round(time.time() - t0, 1)
        with _lock:
            _phases.discard("index")
            _status["path"] = None
            if ok:
                _status["last_done"], _status["last_took_s"] = time.time(), took
                if _status["first_took_s"] is None:
                    _status["first_took_s"] = took


def forget(prefix):
    """Issues under a folder that left the library (an extra source switched off, removed or renamed)."""
    with _lock:
        for p in [p for p in _issues if p.startswith(prefix)]:
            del _issues[p]


def found(out, path, reason, v=""):
    out[path] = {"reason": reason, "v": v}


def index_done(found_now, versions):
    """After a pass: its issues replace the last pass's; picture issues stay while their file is unchanged."""
    global _versions
    now = time.time()
    with _lock:
        if versions != _versions:
            _versions = dict(versions)
            PICTURES_WANTED.set()
        keep = {}
        for p, it in _issues.items():
            if it["kind"] == "picture" and versions.get(p, None) == it["v"]:
                keep[p] = it
        for p, it in found_now.items():
            old = _issues.get(p)
            seen = old["seen"] if old and old["v"] == it["v"] and old["reason"] == it["reason"] else now
            keep[p] = {"reason": it["reason"], "v": it["v"], "seen": seen, "kind": "index"}
        _issues.clear()
        _issues.update(keep)
        ign = _ignored_map()
        stale = [p for p, v in ign.items() if versions.get(p, None) != v and p not in _issues]
        for p in stale:
            del ign[p]
    if stale:
        _save_ignored()


def picture_failed(path, err):
    """The warmer could not make a model's picture."""
    if isinstance(err, ModelTooBig):
        reason = "The model is too big to make a picture of here."
    elif isinstance(err, PermissionError):
        reason = "The file can't be read (no permission)."
    elif isinstance(err, (zipfile.BadZipFile, EOFError)):
        reason = "The file is damaged and can't be opened."
    else:
        msg = str(err).strip().splitlines()[0][:160] if str(err).strip() else ""
        reason = "A picture could not be made" + (f": {msg}" if msg and len(msg) < 120 else ".")
    try:
        import library
        snap = library.get_index()
        v = next((e[5] for e in snap.entries if e[1] == path), "")
    except Exception:
        v = ""
    with _lock:
        old = _issues.get(path)
        seen = old["seen"] if old and old["v"] == v else time.time()
        _issues[path] = {"reason": reason, "v": v, "seen": seen, "kind": "picture"}


def pack_reason(path, err):
    """Plain words for a pack (zip, tar, 7z, rar) that will not open."""
    if isinstance(err, PermissionError):
        return "The file can't be read (no permission)."
    if isinstance(err, zipfile.BadZipFile) or (path.lower().endswith(".zip") and isinstance(err, (EOFError, ValueError))):
        return "The zip is damaged and can't be opened."
    if isinstance(err, tarfile.TarError):
        return "The tar pack is damaged and can't be opened."
    if isinstance(err, NotFound):
        return "This kind of pack can't be opened here."
    if isinstance(err, OSError):
        return "The file can't be read."
    return "The pack is damaged and can't be opened."


@lru_cache(maxsize=8192)
def model_problem(full, mtime, ctime, size):
    """Why a model file will not open, or None. A 3MF is a zip: its table of contents is read once per version."""
    if not os.access(full, os.R_OK):
        return "The file can't be read (no permission)."
    if full.lower().endswith(".3mf"):
        try:
            with zipfile.ZipFile(full):
                pass
        except PermissionError:
            return "The file can't be read (no permission)."
        except (zipfile.BadZipFile, EOFError, ValueError):
            return "The 3MF is damaged and can't be opened."
        except OSError:
            return "The file can't be read."
    return None


def reload():
    """Forget what was read from the data folder's files: a restore has put others there."""
    global _paused, _ignored
    with _lock:
        _ignored = None
        _paused = _read("scan_state.json").get("paused") is True
        (_resume.clear if _paused else _resume.set)()


# ------------------------------------------------------------------ Issues list
def _ignored_map():
    global _ignored
    if _ignored is None:
        raw = _read("scan_issues.json").get("ignored")
        _ignored = {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    return _ignored


def _save_ignored():
    with _lock:
        snap = dict(_ignored_map())
    _write("scan_issues.json", {"ignored": snap})


def _listed():
    """-> (issues not ignored, newest first; count ignored). Call with _lock held."""
    ign = _ignored_map()
    shown, n_ign = [], 0
    for p, it in _issues.items():
        if p in ign and same_version(ign[p], it["v"]):
            n_ign += 1
        else:
            shown.append({"path": p, "reason": it["reason"], "seen": _iso(it["seen"]), "_t": it["seen"]})
    shown.sort(key=lambda x: (-x["_t"], x["path"]))
    for x in shown:
        del x["_t"]
    return shown, n_ign


def issues():
    with _lock:
        items, n_ign = _listed()
    return {"items": items, "ignored": n_ign}


def ignore(body):
    with _lock:
        ign = _ignored_map()
        if body.get("all") is True:
            paths = list(_issues)
        else:
            paths = body.get("paths")
            if not isinstance(paths, list):
                return 400, {"error": "bad_request", "message": "Send paths (a list) or all: true."}
        for p in paths:
            it = _issues.get(p) if isinstance(p, str) else None
            if it:
                ign[p] = it["v"]
    _save_ignored()
    return 200, {"ignored": issues()["ignored"]}


# ------------------------------------------------------------------ Status
def status():
    is_paused = paused()
    with _lock:
        phase = "index" if "index" in _phases else "pictures" if "pictures" in _phases else None
        st = dict(_status)
        mode = _watch["mode"]
        n = len(_listed()[0])
        left = _left
    first = st["first_took_s"]
    since = "After the last restart, "
    if first is not None:
        since += f"the library was read again in {_secs(first)}"
    elif is_paused:
        since += "scanning is paused, so the library has not been read yet"
    else:
        since += "reading the library now"
    if is_paused:
        note = "Scanning is paused; changes are read when it resumes."
    elif mode == "inotify":
        note = "Changes show within about a minute."
    elif mode == "polling":
        note = "Folders are checked for changes every minute; changes show within about two minutes."
    else:
        note = "Changes are read every 5 minutes."
    out = {
        "state": "paused" if is_paused else "scanning" if phase else "idle",
        "phase": phase,
        "path": st["path"],
        "source": sources.current_name() if phase == "index" else None,
        "last_done": _iso(st["last_done"]),
        "last_took_s": st["last_took_s"],
        "watching": mode,
        "watch_note": note,
        "since_start": since,
        "started": _iso(_started),
        "issues": n,
    }
    if left is not None:
        out["pictures"] = {"left": left}
    return out


def _secs(s):
    if s < 90:
        return f"{max(1, round(s))} s"
    return f"{round(s / 60)} min"


def rescan(body):
    path = body.get("path") or ""
    if not isinstance(path, str):
        path = ""
    path = path.strip().strip("/")
    if paused():
        return 409, {"error": "paused", "message": "Scanning is paused. Resume it on Setup first."}
    if path:
        import library
        try:
            disk, inner = library.resolve(path)
        except Exception:
            disk, inner = None, None
        if disk is None or inner is not None or not os.path.isdir(disk):
            return 404, {"error": "not_found", "message": "That folder is not in the library."}
    with _lock:
        _rescan["path"] = path or None
    _wake()
    return 202, {"queued": True, "path": path}


def route(method, path, body=None):
    """-> (status, answer) for a /api/scan request, or None for any other path. body() reads the JSON body."""
    if not path.startswith("/api/scan"):
        return None
    if method == "GET":
        if path == "/api/scan":
            return 200, status()
        if path == "/api/scan/issues":
            return 200, issues()
        return None
    if path not in ("/api/scan/pause", "/api/scan/resume", "/api/scan/rescan", "/api/scan/issues/ignore"):
        return None
    b = body() if body else {}
    if path == "/api/scan/pause":
        set_paused(True)
        return 200, status()
    if path == "/api/scan/resume":
        set_paused(False)
        return 200, status()
    if path == "/api/scan/rescan":
        return rescan(b)
    return ignore(b)


# ------------------------------------------------------------------ Watching
IN_MODIFY, IN_ATTRIB, IN_CLOSE_WRITE = 0x2, 0x4, 0x8
IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE, IN_DELETE = 0x40, 0x80, 0x100, 0x200
IN_DELETE_SELF, IN_MOVE_SELF, IN_Q_OVERFLOW, IN_IGNORED, IN_ISDIR = 0x400, 0x800, 0x4000, 0x8000, 0x40000000
IN_ONLYDIR = 0x01000000
_MASK = IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE | IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR
_EV = struct.Struct("iIII")


class _NoWatch(Exception):
    pass


class _Inotify:
    """The kernel's change notices through libc (no package); one watch per folder of the library."""

    def __init__(self, root):
        name = ctypes.util.find_library("c")
        self.libc = ctypes.CDLL(name or None, use_errno=True)
        for fn in ("inotify_init1", "inotify_add_watch"):
            if not hasattr(self.libc, fn):
                raise _NoWatch("no inotify in libc")
        self.libc.inotify_add_watch.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
        fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            raise _NoWatch(os.strerror(ctypes.get_errno()))
        self.fd = fd
        self.wds = {}
        try:
            self.add_tree(root)
        except _NoWatch:
            self.close()
            raise

    def add_tree(self, top):
        for dirpath, dirnames, _files in os.walk(top):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            self.add(dirpath)

    def add(self, path):
        wd = self.libc.inotify_add_watch(self.fd, os.fsencode(path), _MASK)
        if wd < 0:
            err = ctypes.get_errno()
            if err == errno.ENOSPC:
                raise _NoWatch("out of inotify watches")
            if err in (errno.ENOENT, errno.ENOTDIR, errno.EACCES):
                return          # gone meanwhile, or a folder it may not read (the scan lists that)
            raise _NoWatch(os.strerror(err))
        self.wds[wd] = path

    def wait(self, timeout):
        """-> True when something changed within timeout seconds."""
        r, _w, _x = select.select([self.fd], [], [], timeout)
        if not r:
            return False
        changed = False
        while True:
            try:
                buf = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            if not buf:
                break
            i = 0
            while i + _EV.size <= len(buf):
                wd, mask, _cookie, n = _EV.unpack_from(buf, i)
                name = buf[i + _EV.size:i + _EV.size + n].split(b"\0", 1)[0]
                i += _EV.size + n
                if mask & IN_IGNORED:
                    self.wds.pop(wd, None)
                    continue
                if mask & IN_Q_OVERFLOW:
                    changed = True
                    continue
                base = self.wds.get(wd)
                if name.startswith(b"."):
                    continue            # hidden files and the app's own temporary files
                changed = True
                if base and mask & IN_ISDIR and mask & (IN_CREATE | IN_MOVED_TO):
                    self.add_tree(os.path.join(base, os.fsdecode(name)))
        return changed

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


def _folder_times(root):
    """Every folder's change time: a file added, removed or renamed changes its folder's."""
    out = {}
    for dirpath, dirnames, _files in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        try:
            out[dirpath] = os.stat(dirpath).st_mtime_ns
        except OSError:
            pass
    return out


def watch_mode(sid=None):
    """How the main library (sid None) or an extra source is watched: inotify, polling or off."""
    return _watch["mode"] if sid is None else _watch_src.get(sid, "off")


def watch(stop=None, root=None, sid=None):
    """Runs beside the indexer: a change seen wakes it QUIET_S after the last one, at most once per MIN_GAP_S.
    sid: the extra source this one watches (None: the main library); each source has its own watcher."""
    root = root or ROOT
    stop = stop or threading.Event()
    ino = None
    label = "the library" if sid is None else root

    def mode(m):
        if sid is None:
            _watch["mode"] = m
        else:
            _watch_src[sid] = m
    if WATCH == "off":
        return
    if WATCH != "poll":
        try:
            ino = _Inotify(root)
            mode("inotify")
            log(f"scan: watching {len(ino.wds)} folders of {label} for changes")
        except (_NoWatch, OSError, AttributeError) as e:
            log(f"scan: no inotify for {label}, checking folders every", POLL_S, "s:", str(e)[:120])
    if ino is None:
        mode("polling")
    times = _folder_times(root) if ino is None else None
    last_seen = None
    next_poll = time.time() + POLL_S
    try:
        while not stop.is_set():
            if ino is not None:
                try:
                    hit = ino.wait(1.0)
                except _NoWatch as e:       # ran out of watches for new folders: poll from here on
                    log("scan: inotify stopped,", str(e)[:120], "- checking folders instead")
                    ino.close()
                    ino = None
                    mode("polling")
                    times = _folder_times(root)
                    next_poll = time.time() + POLL_S
                    hit = True
            else:
                hit = False
                stop.wait(min(1.0, max(0.05, next_poll - time.time())))
                if time.time() >= next_poll:
                    now_times = _folder_times(root)
                    hit = now_times != times
                    times = now_times
                    next_poll = time.time() + POLL_S
            now = time.time()
            if hit:
                last_seen = now
            if last_seen is not None and now - last_seen >= QUIET_S and not paused():
                with _lock:
                    since = now - _status["last_start"]
                if since >= MIN_GAP_S:
                    last_seen = None
                    _wake()
    finally:
        if ino is not None:
            ino.close()
        if sid is not None:
            _watch_src.pop(sid, None)
