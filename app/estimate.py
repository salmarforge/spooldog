"""Grams and print time from a real OrcaSlicer slice, through a file-drop queue.

The OrcaSlicer watcher (/config/bin/prints-estimate.py in the slicer container) polls
req/ every 2 s, slices one job at a time and never starts a print. Layout of ESTIMATE_DIR:
  req/<id>.stl, req/<id>.json   request (json written last, atomic rename)
  done/<id>.json                {"ok": true, "grams", "minutes", "filament_m", "profile", "sliced_at"}, kept forever
  out/<id>.json                 {"ok": false, "error"}, removed by the watcher after 1 day (or on explicit retry)
  alive                         touched every 5 s by the watcher
Base profiles: "standard" (0.20 mm), "minis" (0.12 mm with supports) and "minis02" (0.08 mm on a 0.2 mm nozzle).
Dynamic profiles and user-saved presets pass additional Orca overrides in req/<id>.json ("overrides").
"""
import hashlib
import json
import os
import threading
import time

import numpy as np

ESTIMATE_DIR = os.environ.get("PRINTS_ESTIMATE", "/estimate")
MAX_FACES = (300 * 1024 * 1024 - 84) // 50      # the slicer helper turns away a bigger STL than 300 MB
PROFILES = ("standard", "minis", "minis02")


def _p(*parts):
    return os.path.join(ESTIMATE_DIR, *parts)


def configured() -> bool:
    """The shared queue folder is there: someone set the OrcaSlicer helper up for this install."""
    return os.path.isdir(_p("req"))


def available() -> bool:
    """Queue dir exists and is writable, and the watcher touched `alive` in the last minute."""
    try:
        return (os.access(_p("req"), os.W_OK)
                and time.time() - os.path.getmtime(_p("alive")) < 60)
    except OSError:
        return False


def supports_send() -> bool:
    """Send to printer uses the Orca helper, unless PRINTS_SEND=0 turns it off."""
    import config
    return config.SEND_ON and configured()


def job_id(key: str, scale_pct: float, profile: str, overrides: dict | None = None, nozzle: float = 0.4) -> str:
    if overrides:
        ov = json.dumps(overrides, sort_keys=True, separators=(",", ":"))
        return hashlib.sha1(f"{key}|{float(scale_pct):.3f}|{profile}|{float(nozzle):.2f}|{ov}".encode()).hexdigest()
    return hashlib.sha1(f"{key}|{float(scale_pct):.3f}|{profile}".encode()).hexdigest()


def _write_atomic(path: str, data):
    """data: bytes, or a list of buffers written one after the other (no joined copy in memory)."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        for part in (data if isinstance(data, list) else [data]):
            f.write(part)
    os.chmod(tmp, 0o666)
    os.replace(tmp, path)


def _stl_parts(tris, scale=None) -> list:
    """A binary STL of tris as buffers for _write_atomic. scale multiplies in the record itself (the same float32
    numbers as scaling a copy first), so writing holds the mesh once more as records and nothing else."""
    t = np.asarray(tris, dtype=np.float32).reshape(-1, 3, 3)
    rec = np.zeros(len(t), dtype=[("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["v"] = t
    if scale is not None:
        rec["v"] *= np.float32(scale)
    return [b"prints estimate".ljust(80, b"\0") + np.uint32(len(t)).tobytes(), rec.view(np.uint8)]


def _clear_error(jid: str):
    """Remove a cached error in out/<id>.json so an explicit retry slices again."""
    try:
        os.remove(_p("out", jid + ".json"))
    except OSError:
        pass


def _known(jid: str) -> bool:
    return any(os.path.exists(p) for p in (_p("done", jid + ".json"), _p("out", jid + ".json"), _p("req", jid + ".json")))


def cached(jid: str, retry: bool = False) -> bool:
    """True when job jid is finished, failed or queued, so submit would reuse it without needing the mesh.
    retry drops a cached error first, as submit does."""
    if retry:
        _clear_error(jid)
    return _known(jid)


def submit(
    key: str,
    tris,
    scale_pct: float,
    profile: str,
    name: str,
    overrides: dict | None = None,
    nozzle: float = 0.4,
    profile_name: str | None = None,
    retry: bool = False,
) -> str:
    """Queue a slice of tris (float32 (n,3,3), mm) scaled by scale_pct/100. Returns the job id.
    Reuses a finished, failed (unless retry=True or dropped after a day) or queued job."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    jid = job_id(key, scale_pct, profile, overrides=overrides, nozzle=nozzle)
    if retry:
        _clear_error(jid)
    if _known(jid):
        return jid
    _write_atomic(_p("req", jid + ".stl"), _stl_parts(tris, float(scale_pct) / 100.0))
    req = {"id": jid, "profile": profile, "name": str(name)[:200]}
    if overrides:
        req["overrides"] = {str(k): str(v) for k, v in overrides.items()}
    if profile_name:
        req["profile_name"] = str(profile_name)[:60]
    _write_atomic(_p("req", jid + ".json"), json.dumps(req).encode())
    return jid


def submit_project(
    key: str,
    relpath: str,
    name: str,
    tris=None,
    profile: str = "standard",
    overrides: dict | None = None,
    profile_name: str | None = None,
    retry: bool = False,
) -> str:
    """Queue a slice of a saved Orca project as it is (its own settings and colours).
    When tris is provided, also writes req/<id>.stl so the watcher can fall back cleanly if
    a foreign 3MF crashes OrcaSlicer."""
    jid = job_id(key, 100, "project")
    if retry:
        _clear_error(jid)
    if _known(jid):
        return jid
    fallback_prof = profile if profile in PROFILES else "standard"
    if tris is not None:
        _write_atomic(_p("req", jid + ".stl"), _stl_parts(tris))
    req = {"id": jid, "kind": "project", "profile": fallback_prof, "path": relpath, "name": str(name)[:200]}
    if overrides:
        req["overrides"] = {str(k): str(v) for k, v in overrides.items()}
    if profile_name:
        req["profile_name"] = str(profile_name)[:60]
    _write_atomic(_p("req", jid + ".json"), json.dumps(req).encode())
    return jid


def submit_send(tris, profile: str, name: str, opts: dict) -> str:
    """Queue a send job (slice, keep the project, upload without starting). tris in mm, already scaled
    and turned. opts: head, preset, colour, set, gcode, project_dir, project_name. Returns the job id."""
    if not supports_send():
        raise RuntimeError("Send to printer is not available on this install.")
    import secrets
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}")
    jid = "send-" + secrets.token_hex(8)
    _write_atomic(_p("req", jid + ".stl"), _stl_parts(tris))
    req = {"id": jid, "kind": "send", "profile": profile, "name": str(name)[:200]}
    req.update({k: opts[k] for k in ("head", "preset", "colour", "set", "gcode", "project_dir", "project_name") if k in opts})
    import config
    if config.SEND_DRY:
        req["dry"] = True       # the helper slices and reports, uploads nothing and keeps no project
    _write_atomic(_p("req", jid + ".json"), json.dumps(req).encode())
    return jid


def result(job_id: str) -> dict | None:
    """Result dict when done ({"ok": True, ...} or {"ok": False, "error": ...}),
    {"pending": True, "queued_ahead": n} while queued or slicing (n counts the job being sliced), None if unknown."""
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
