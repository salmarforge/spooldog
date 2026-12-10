"""Grams and print time from a real slice: either a PancakeSlicer server (/api/v1/)
or the folder-drop slicer helper.

When PRINTS_SLICER_URL is set (default kind: pancakeslicer), estimates are sent to
PancakeSlicer over HTTP and cached in <CACHE>/estimates/. Send to printer stays off
for that backend until explicitly verified.

Otherwise, the folder-drop watcher (/config/bin/prints-estimate.py in the slicer
container) polls req/ every 2 s, slices one job at a time and never talks to the
printer. Layout of ESTIMATE_DIR:
  req/<id>.stl, req/<id>.json   request (json written last, atomic rename)
  done/<id>.json                {"ok": true, "grams", "minutes", "filament_m", "profile", "sliced_at"}, kept forever
  out/<id>.json                 {"ok": false, "error"}, removed by the watcher after 1 day (then a submit retries)
  alive                         touched every 5 s by the watcher
Profiles: "standard" (U1 0.4, 0.20mm Standard, PLA SnapSpeed) and "minis" (0.12mm Minis - Organic Tree, supports);
"minis02" is the 0.2 mm nozzle one (0.08mm Minis - Organic Tree, for figures at tabletop size).
"""
import hashlib
import json
import os
import threading
import time

import numpy as np

ESTIMATE_DIR = os.environ.get("PRINTS_ESTIMATE", "/estimate")
PROFILES = ("standard", "minis", "minis02")
_backend_override = None
_http_backend = None
_http_lock = threading.Lock()


def set_backend(backend):
    """Test hook: inject a slicer backend object (or None to restore config-driven selection)."""
    global _backend_override
    _backend_override = backend


def _backend():
    """Active HTTP slicer backend (PancakeSlicer) when configured, else None (use folder-drop helper)."""
    global _http_backend
    if _backend_override is not None:
        return _backend_override
    import config
    if not config.SLICER_URL:
        return None
    if config.SLICER_KIND != "pancakeslicer":
        return None
    with _http_lock:
        if _http_backend is None or _http_backend.url != config.SLICER_URL:
            import pancakeslicer
            _http_backend = pancakeslicer.PancakeSlicer(
                url=config.SLICER_URL,
                cache_dir=config.CACHE,
                root_dir=config.ROOT,
                token=config.SLICER_TOKEN,
                printer=config.SLICER_PRINTER,
                process=config.SLICER_PROCESS,
                process_minis=config.SLICER_PROCESS_MINIS,
                filament=config.SLICER_FILAMENT,
            )
        return _http_backend


def _p(*parts):
    return os.path.join(ESTIMATE_DIR, *parts)


def configured() -> bool:
    """A slicer backend is set up for this install (network slicer or shared queue folder)."""
    b = _backend()
    if b is not None:
        return b.configured()
    return os.path.isdir(_p("req"))


def available() -> bool:
    """The configured slicer backend is reachable and ready for jobs."""
    b = _backend()
    if b is not None:
        return b.available()
    try:
        return (os.access(_p("req"), os.W_OK)
                and time.time() - os.path.getmtime(_p("alive")) < 60)
    except OSError:
        return False


def supports_send() -> bool:
    """Whether this slicer backend supports Send to printer (upload without starting)."""
    b = _backend()
    if b is not None:
        return b.supports_send()
    return os.path.isdir(_p("req"))


def label() -> str:
    """Human-readable slicer name when a named backend is configured, else empty."""
    b = _backend()
    return b.label() if b is not None else ""


def job_id(key: str, scale_pct: float, profile: str) -> str:
    b = _backend()
    if b is not None:
        return b.job_id(key, scale_pct, profile)
    return hashlib.sha1(f"{key}|{float(scale_pct):.3f}|{profile}".encode()).hexdigest()


def _write_atomic(path: str, data: bytes):
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o666)
    os.replace(tmp, path)


def _stl_bytes(tris) -> bytes:
    t = np.asarray(tris, dtype=np.float32).reshape(-1, 3, 3)
    rec = np.zeros(len(t), dtype=[("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["v"] = t
    return b"prints estimate".ljust(80, b"\0") + np.uint32(len(t)).tobytes() + rec.tobytes()


def submit(key: str, tris, scale_pct: float, profile: str, name: str) -> str:
    """Queue a slice of tris (float32 (n,3,3), mm) scaled by scale_pct/100. Returns the job id.
    Reuses a finished, failed (until dropped after a day) or queued job with the same key+scale+profile."""
    b = _backend()
    if b is not None:
        return b.submit(key, tris, scale_pct, profile, name)
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    jid = job_id(key, scale_pct, profile)
    if any(os.path.exists(p) for p in (_p("done", jid + ".json"), _p("out", jid + ".json"), _p("req", jid + ".json"))):
        return jid
    t = np.asarray(tris, dtype=np.float32) * np.float32(float(scale_pct) / 100.0)
    _write_atomic(_p("req", jid + ".stl"), _stl_bytes(t))
    _write_atomic(_p("req", jid + ".json"),
                  json.dumps({"id": jid, "profile": profile, "name": str(name)[:200]}).encode())
    return jid


def submit_project(key: str, relpath: str, name: str) -> str:
    """Queue a slice of a saved project as it is (its own settings and colours). relpath is inside the library."""
    b = _backend()
    if b is not None:
        return b.submit_project(key, relpath, name)
    jid = job_id(key, 100, "project")
    if any(os.path.exists(p) for p in (_p("done", jid + ".json"), _p("out", jid + ".json"), _p("req", jid + ".json"))):
        return jid
    _write_atomic(_p("req", jid + ".json"),
                  json.dumps({"id": jid, "kind": "project", "profile": "minis", "path": relpath, "name": str(name)[:200]}).encode())
    return jid


def submit_send(tris, profile: str, name: str, opts: dict) -> str:
    """Queue a send job (slice, keep the project, upload without starting). tris in mm, already scaled
    and turned. opts: head, preset, colour, set, gcode, project_dir, project_name. Returns the job id."""
    if not supports_send():
        raise RuntimeError("Send to printer is not supported by this slicer backend.")
    import secrets
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    jid = "send-" + secrets.token_hex(8)
    _write_atomic(_p("req", jid + ".stl"), _stl_bytes(tris))
    req = {"id": jid, "kind": "send", "profile": profile, "name": str(name)[:200]}
    req.update({k: opts[k] for k in ("head", "preset", "colour", "set", "gcode", "project_dir", "project_name") if k in opts})
    _write_atomic(_p("req", jid + ".json"), json.dumps(req).encode())
    return jid


def result(job_id: str) -> dict | None:
    """Result dict when done ({"ok": True, ...} or {"ok": False, "error": ...}),
    {"pending": True, "queued_ahead": n} while queued or slicing (n counts the job being sliced), None if unknown."""
    b = _backend()
    if b is not None:
        return b.result(job_id)
    if not job_id or "/" in job_id or job_id.startswith("."):
        return None
    for d in ("done", "out"):
        try:
            with open(_p(d, job_id + ".json")) as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    mine = _p("req", job_id + ".json")
    try:
        t0 = os.path.getmtime(mine)
    except OSError:
        # STL written but json not yet, or the watcher just finished between our checks
        if os.path.exists(_p("req", job_id + ".stl")):
            return {"pending": True, "queued_ahead": 0}
        for d in ("done", "out"):
            try:
                with open(_p(d, job_id + ".json")) as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass
        return None
    ahead = 0
    try:
        for e in os.scandir(_p("req")):
            if e.name.endswith(".json") and e.path != mine:
                try:
                    if e.stat().st_mtime < t0:
                        ahead += 1
                except OSError:
                    pass
    except OSError:
        pass
    return {"pending": True, "queued_ahead": ahead}
