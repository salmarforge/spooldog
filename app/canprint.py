"""Can I print this now? What each model needs (colour, grams) against the loaded heads and the filament list.

Grams come from a sliced file (the model itself, a G-code beside it, or its queue job's slice); otherwise they are
estimated from the mesh and marked so. Reading meshes is slow, so one background thread does it and keeps the
answers in the cache folder.
"""
import io
import json
import os
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import deque

import numpy as np

import membudget
import headspool
import meshio
import spoolmatch
from config import BED, CACHE, CAD_EXT, GCODE_EXT, MODEL_EXT, PRINTER_URL, Busy, ext_of, log
from library import gcode_facts, read_bytes, version_of
from library_read import path_exists
from printer import printer_loaded
from queue_service import spool_rows
from store import QUEUE_STORE

STATES = ("loaded", "shelf", "missing")
MAX_READ = 150 * 1024 * 1024        # a bigger file is not read just to guess its grams
DENSITY = 1.24                      # g/cm3, PLA
SHELL_MM, INFILL = 0.84, 0.15       # two walls and 15 % infill
RULES = 3                           # raise when the way needs are worked out changes
TRIES, RETRY_S = 4, 3.0             # a read that fails for a passing reason: how often, and the pause
GIVEN_UP_S = 600                    # and how long it is left alone after the last try

_CACHE_FILE = os.path.join(CACHE, "canprint.json")
_lock = threading.Condition()
_known = None                       # {path: [version, needs or None]}
_todo = deque()
_queued = set()
_after = {}                         # {path: not before}, for the ones to be tried again
_failed = {}                        # {path: tries}
_given_up = {}                      # {(path, version): until}, in memory only
_thread = None


# ------------------------------------------------------------------ what one model needs

def estimate_grams(tris):
    """(grams, area of each face) of a solid printed with two walls and light infill."""
    mid = tris.reshape(-1, 3).mean(0)
    volume = 0.0
    areas = np.empty(len(tris), dtype=np.float32)
    for s in range(0, len(tris), 200_000):
        t = tris[s:s + 200_000].astype(np.float64) - mid
        cross = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        areas[s:s + len(t)] = np.linalg.norm(cross, axis=1) / 2
        volume += float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum()) / 6
    volume = abs(volume)
    shell = min(volume, float(areas.sum()) * SHELL_MM)
    return DENSITY * (shell + INFILL * (volume - shell)) / 1000, areas


def _part(slot, g, hx=None, material=None):
    return {"slot": slot, "g": round(float(g), 1), "hex": hx, "material": material or None}


def _sliced_3mf(data):
    """Per-filament grams of a sliced 3MF, summed over its plates; [] when it was not sliced."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("Metadata/slice_info.config"))
        got = {}
        for f in root.iter("filament"):
            slot, g = int(f.get("id") or 1), float(f.get("used_g") or 0)
            if g > 0:
                hx = str(f.get("color") or "")[:7].upper()
                p = got.setdefault(slot, _part(slot, 0, hx if len(hx) == 7 else None, f.get("type")))
                p["g"] = round(p["g"] + g, 1)
        return list(got.values())
    except Exception:
        return []


def needs_of(path, version=None):
    """{"parts": [{"slot","g","hex","material"}], "sliced": bool}, or None when it can't be told."""
    x = ext_of(path)
    if x in GCODE_EXT:
        f = gcode_facts(path, version)
        if f is None:
            raise OSError("G-code not readable now")
        parts = [_part(p["slot"], p["g"], p.get("colour"), p.get("type")) for p in f.get("filaments") or [] if p.get("g")]
        if not parts and f.get("grams"):
            parts = [_part(1, f["grams"])]
        return {"parts": parts, "sliced": True} if parts else None
    if x not in MODEL_EXT or x in CAD_EXT:
        return None
    if membudget.guess_peak(path) > 4 * MAX_READ:
        return None
    with membudget.HEAVY.take(membudget.guess_peak(path), f"can print {path}"):
        data = read_bytes(path)
        if x == ".3mf":
            parts = _sliced_3mf(data)
            if parts:
                return {"parts": parts, "sliced": True}
        tris, slots, palette = meshio.read_mesh(data, x)
        del data
        if not len(tris):
            return None
        grams, areas = estimate_grams(tris)
        # a 3MF may hold several plates, so only a single mesh says how big the print is
        size = None if x == ".3mf" else [round(float(v), 1) for v in np.ptp(tris.reshape(-1, 3), axis=0)]
    if slots is None:
        return {"parts": [_part(1, grams)], "sliced": False, **({"size": size} if size else {})}
    total = float(areas.sum()) or 1.0
    parts = []
    for slot in np.unique(slots).tolist():
        i = slot - 1
        hx = palette[i].upper() if 0 <= i < len(palette) else None
        if hx in (meshio._STAND_IN[i % len(meshio._STAND_IN)], "#B0B6BE"):
            hx = None           # a stand-in: the file does not say which colour
        parts.append(_part(slot, grams * float(areas[slots == slot].sum()) / total, hx))
    return {"parts": parts, "sliced": False}


# ------------------------------------------------------------------ the background reader

def _load():
    global _known
    if _known is None:
        try:
            with open(_CACHE_FILE, encoding="utf-8") as f:
                d = json.load(f)
            _known = d["models"] if d.get("rules") == RULES else {}
        except (OSError, ValueError, KeyError, AttributeError):
            _known = {}
    return _known


def _save():
    with _lock:
        text = json.dumps({"rules": RULES, "models": _load()})
    try:
        os.makedirs(CACHE, exist_ok=True)
        with open(_CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(_CACHE_FILE + ".tmp", _CACHE_FILE)
    except OSError as e:
        log(f"can print cache: {e}")


def _next():
    """The first waiting model that may be read now; waits for one. Call with _lock held."""
    while True:
        now = time.monotonic()
        for i, (path, version) in enumerate(_todo):
            if _after.get(path, 0) <= now:
                del _todo[i]
                _after.pop(path, None)
                return path, version
        _lock.wait(min(_after[p] for p, _v in _todo) - now if _todo else None)


def _work():
    saved = time.monotonic()
    while True:
        with _lock:
            path, version = _next()
        keep, again = True, False
        try:
            needs = needs_of(path, version)
        except (Busy, OSError, MemoryError) as e:     # passing: never remember it as "can't tell"
            needs, keep = None, False
            again = _failed.get(path, 0) + 1 < TRIES
            log(f"can print {path}: {e!r}"[:300])
        except Exception as e:
            needs = None
            log(f"can print {path}: {e!r}"[:300])
        with _lock:
            if again:
                _failed[path] = _failed.get(path, 0) + 1
                _after[path] = time.monotonic() + RETRY_S
                _todo.append((path, version))
                continue
            _failed.pop(path, None)
            if keep:
                _load()[path] = [version, needs]
            else:
                _given_up[path, version] = time.monotonic() + GIVEN_UP_S
            _queued.discard(path)
            empty = not _todo
            _lock.notify_all()
        if empty or time.monotonic() - saved > 30:
            _save()
            saved = time.monotonic()


def needs_for(files, wait=2.0, first=False):
    """({path: needs or None}, number still being read) for [(path, version)], waiting up to `wait` seconds.
    first: read these before everything already waiting."""
    global _thread
    deadline = time.monotonic() + wait
    with _lock:
        known = _load()
        now = time.monotonic()
        left = {f for f in files if _given_up.get(f, 0) > now}
        missing = [(p, v) for p, v in files if (known.get(p) or [None])[0] != v and (p, v) not in left]
        for p, v in reversed(missing) if first else missing:
            if p not in _queued:
                _queued.add(p)
            elif first and (old := next((x for x in _todo if x[0] == p), None)):
                _todo.remove(old)
                _after.pop(p, None)
            else:
                continue            # already waiting, or being read
            if first:
                _todo.appendleft((p, v))
            else:
                _todo.append((p, v))
        if missing:
            if _thread is None:
                _thread = threading.Thread(target=_work, name="can-print", daemon=True)
                _thread.start()
            _lock.notify_all()
        while any(p in _queued for p, _v in missing) and time.monotonic() < deadline:
            _lock.wait(max(0.01, deadline - time.monotonic()))
        out, pending = {}, 0
        for p, v in files:
            hit = known.get(p)
            if hit and hit[0] == v:
                out[p] = hit[1]
            elif _given_up.get((p, v), 0) <= time.monotonic():
                pending += 1
    return out, pending


# ------------------------------------------------------------------ against the spools

def _name(spool):
    colour = str(spool.get("colour") or "").split("(")[0].strip()
    return " ".join(x for x in (colour, str(spool.get("material") or "").strip()) if x) or "a spool"


def _asked(part):
    colour = spoolmatch.colour_word(part["hex"]) if part["hex"] else "any colour"
    return " ".join(x for x in (colour, part["material"]) if x)


def _fits(part, hx, material):
    if part["material"] and str(material or "").strip().upper() != part["material"].upper():
        return False
    return not part["hex"] or spoolmatch.same_colour(part["hex"], hx)


def _assign(parts, places):
    """A different place (spool or head) for as many parts as can have one: {part index: place index}. Each part
    tries the nearest colour with a known amount first."""
    def order(part):
        fit = [i for i, pl in enumerate(places)
               if _fits(part, pl["hex"], pl["material"]) and (pl["left"] is None or pl["left"] >= part["g"])]
        return sorted(fit, key=lambda i: (spoolmatch.hexdist(part["hex"], places[i]["hex"]) if part["hex"] else 0,
                                          places[i]["left"] is None, places[i]["sealed"]))

    prefs = [order(p) for p in parts]
    taken = {}

    def place(n, seen):
        free = next((i for i in prefs[n] if i not in taken and i not in seen), None)
        if free is not None:
            taken[free] = n
            return True
        for i in prefs[n]:
            if i not in seen:
                seen.add(i)
                if place(taken[i], seen):
                    taken[i] = n
                    return True
        return False

    for n in sorted(range(len(parts)), key=lambda n: len(prefs[n])):
        place(n, set())
    return {n: i for i, n in taken.items()}


def _merged(parts):
    """Parts of one colour and material come off one spool: their grams add up."""
    out = {}
    for p in parts:
        key = (p["hex"], p["material"]) if p["hex"] else p["slot"]
        if key in out:
            out[key]["g"] += p["g"]
        else:
            out[key] = dict(p)
    return list(out.values())


def spool_places(rows):
    return [{"hex": r["hex"], "material": r.get("material"), "left": r.get("left_g"),
             "sealed": not spoolmatch.is_open(r), "name": _name(r), "line": r.get("line")} for r in rows if spoolmatch.usable(r)]


def head_places(heads, rows):
    """The present heads, with colour, name and grams of the spool matched to each (printers.loaded() + match)."""
    out = []
    for h in heads or []:
        if not h.get("present"):
            continue
        m = h.get("match")
        row = spoolmatch.find_spool(m["spool"], rows) if m else None
        hx = row["hex"] if row else h.get("hex")
        if not hx:
            continue
        out.append({"hex": hx, "material": (row or {}).get("material") or h.get("type"),
                    "left": (row or {}).get("left_g"), "sealed": False, "head": h["head"], "line": (row or {}).get("line"),
                    "name": _name(row) if row else _name({"colour": spoolmatch.colour_word(hx), "material": h.get("type")})})
    return out


def _grams(g):
    return f"{g:.1f} g" if g < 10 else f"{round(g)} g"


def _too_big(size):
    """Longest side against longest, and so on: silent when turning the part could make it fit."""
    return any(v > room + 0.5 for v, room in zip(sorted(size), sorted(BED)))


def verdict(needs, spools, heads):
    """{"state", "text", "estimated", "parts"} or None when nothing is known about the model or the filament.
    spools and heads are spool_places() and head_places()."""
    if not needs or not (spools or heads):
        return None
    parts = _merged(needs["parts"])
    total = sum(p["g"] for p in parts)
    short = ", not counting colour-change waste" if len(parts) > 1 and not needs.get("whole") else ""
    if "queued" in needs:
        at = "" if abs(needs["queued"] - 100) < 0.01 else f" at {needs['queued']:g} %"
        amount = f"{_grams(total)} in the queue{at}{short}"
    elif needs["sliced"]:
        amount = f"{_grams(total)} sliced"
    else:
        amount = f"about {_grams(total)} (estimate{short})"
    sentence = amount[0].upper() + amount[1:]
    big = "Too big for the printer at this size. " if _too_big(needs.get("size") or ()) else ""
    out = {"estimated": not needs["sliced"],
           "parts": [{"hex": p["hex"], "g": round(p["g"], 1), "material": p["material"]} for p in parts]}

    if big:
        out["big"] = True
    on = _assign(parts, heads)
    if len(on) == len(parts):
        used = [heads[on[n]] for n in range(len(parts))]
        unknown = " Amount left not noted." if any(h["left"] is None for h in used) else ""
        names = ", ".join(f"{h['name']} (head {h['head']})" for h in used)
        return dict(out, state="loaded", text=f"{big}Ready with what's loaded: {names}. {sentence}.{unknown}")

    listed = {s["line"] for s in spools}
    spools = spools + [h for h in heads if h["line"] is None or h["line"] not in listed]
    have = _assign(parts, spools)
    if len(have) == len(parts):
        used = [spools[have[n]] for n in range(len(parts))]
        unknown = " Amount left not noted." if any(s["left"] is None for s in used) else ""
        names = ", ".join(s["name"] + (f" (head {s['head']})" if "head" in s else "") for s in used)
        return dict(out, state="shelf", text=f"{big}On the shelf: {names}. {sentence}.{unknown}")

    lines, lack, used = [], [], set(have.values())
    for n, p in enumerate(parts):
        if n in have:
            continue
        if p["hex"]:
            lack.append(p["hex"])
        near = [(i, s) for i, s in enumerate(spools) if i not in used and _fits(p, s["hex"], s["material"])]
        if near:
            i, s = max(near, key=lambda x: x[1]["left"] or 0)
            used.add(i)
            lines.append(f"{_grams(max(1, p['g'] - (s['left'] or 0)))} more {s['name']}")
        else:
            lines.append(f"{_asked(p)}, {_grams(p['g'])}")
    return dict(out, state="missing", lack=lack, text=f"{big}Missing: {'; '.join(lines)}. Needs {amount}.")


# ------------------------------------------------------------------ for the library

def _queued_jobs(items):
    """{path: the newest job still to be printed}."""
    out = {}
    for it in items:
        if it.get("status") != "printed" and not it.get("wont_print") and it.get("path"):
            out[str(it["path"]).strip("/")] = it
    return out


def _with_job(needs, job):
    """The colours picked in the queue replace the file's; its figure for the queued size replaces an estimate."""
    if not needs or not job:
        return needs
    picked = [c for c in job.get("colours") or [] if isinstance(c, dict) and str(c.get("hex", "")).startswith("#")]
    by_slot = {c.get("slot"): c for c in picked}
    parts = []
    for p in needs["parts"]:
        c = picked[0] if len(needs["parts"]) == 1 and len(picked) == 1 else by_slot.get(p["slot"])
        if c:
            p = dict(p, hex=str(c["hex"]).upper(), material=str(c.get("material") or "").strip() or p["material"])
        parts.append(p)
    out = {"parts": parts, "sliced": needs["sliced"]}
    est = job.get("estimate") or {}
    try:
        g, scale = float(est.get("grams") or 0), float(job.get("scale") or 100)
    except (TypeError, ValueError):
        g, scale = 0, 100
    if "size" in needs:
        out["size"] = [v * scale / 100 for v in needs["size"]]
    have = sum(p["g"] for p in parts)
    if not needs["sliced"] and g > 0 and have > 0:
        out = {**out, "parts": [dict(p, g=p["g"] * g / have) for p in parts], "sliced": True, "queued": scale,
               # only a slice of the saved project or the sliced file has the colour changes in it
               "whole": est.get("profile") in ("project", "file")}
    return out


def _beside(path):
    """The G-code sliced from this model and kept beside it under the same name, else None."""
    if ext_of(path) in GCODE_EXT:
        return None
    stem = os.path.splitext(path)[0]
    for x in sorted(GCODE_EXT):
        try:
            if path_exists(stem + x):       # version_of alone only looks at the zip around it
                return stem + x, version_of(stem + x)
        except Exception:
            continue
    return None


def verdicts(files, items, rows, heads, wait=2.0, first=False):
    """({path: verdict or None}, number still being read) for [(path, version)]."""
    beside = {p: b for p, _v in files if (b := _beside(p))}
    needs, pending = needs_for(list(files) + list(beside.values()), wait, first)
    jobs = _queued_jobs(items)
    spools, on_heads = spool_places(rows), head_places(heads, rows)
    out = {}
    for p, _v in files:
        if p not in needs:
            continue
        b = beside.get(p)
        sliced = needs.get(b[0]) if b else None
        out[p] = verdict(_with_job(sliced or needs[p], jobs.get(p)), spools, on_heads)
    return out, pending


def check(files, wait=2.0, first=False):
    """verdicts() against the site's own queue, spools and printer."""
    rows = spool_rows()[0]
    loaded = printer_loaded()
    chosen = headspool.current(loaded) if PRINTER_URL else {}
    heads = spoolmatch.match_heads(loaded, rows, chosen).get("heads")
    return verdicts(files, QUEUE_STORE.load()["items"], rows, heads, wait, first)


def _plate_needs(plate):
    """needs_of for one plate (plates.pick): its sliced grams when the file has them, else an estimate."""
    per = plate.get("sliced", {}).get("per_g") or []
    parts = []
    for c in plate["colours"]:
        slot, hx = c["slot"], str(c["hex"] or "").upper() or None
        g = per[slot - 1] if slot <= len(per) else 0.0
        if hx in (meshio._STAND_IN[(slot - 1) % len(meshio._STAND_IN)], "#B0B6BE"):
            hx = None
        parts.append(_part(slot, g, hx, c["material"]))
    sliced = any(p["g"] > 0 for p in parts)
    if sliced:
        parts = [p for p in parts if p["g"] > 0]
    else:
        parts = [dict(p, g=round(plate["est_g"][str(p["slot"])], 1)) for p in parts]
    return {"parts": parts, "sliced": sliced, "size": plate["size"]}


def one(path, plate=None):
    """GET /api/canprint: the line for one model, or for one plate of a project."""
    path = (path or "").strip("/")
    import plates
    picked = plates.pick(path, plate)
    if picked:
        rows = spool_rows()[0]
        loaded = printer_loaded()
        chosen = headspool.current(loaded) if PRINTER_URL else {}
        heads = spoolmatch.match_heads(loaded, rows, chosen).get("heads")
        can = verdict(_plate_needs(picked), spool_places(rows), head_places(heads, rows))
        return {"path": path, "can": can, "checking": 0}
    out, pending = check([(path, version_of(path))], wait=8.0, first=True)
    return {"path": path, "can": out.get(path), "checking": pending}
