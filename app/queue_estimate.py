"""Estimates: time and grams for a model, from the slicer or from a sliced file."""
import io
import os

import numpy as np

import membudget
import meshio
import plates
import profiles
import settings
from config import (
    CAD_EXT, CAD_REFUSED, EST_ID_RE, ROOT, SLICER_DOC_URL, estimate, ext_of, log, NotFound, ValidationError,
)
from library import gcode_facts, read_bytes, resolve, version_of
from printer import printer_loaded


def _fine_nozzle(head=None):
    """True when that head (or, with no head given, any head) carries a 0.2 mm nozzle."""
    heads = printer_loaded().get("heads") or []
    return any(abs(h.get("nozzle", 0.4) - 0.2) < 0.01 for h in heads if head is None or h["head"] == head)


def file_estimate(path, plate=None):
    """Minutes and grams a sliced file already carries: a G-code's header, or a sliced 3MF's plates (or the one
    plate asked for). None if not."""
    try:
        one = plates.pick(path, plate)
        if one:
            s = one.get("sliced")
            return {"minutes": s["minutes"], "grams": s["grams"], "profile": "file"} if s else None
        x = ext_of(path)
        if x == ".gcode":
            f = gcode_facts(path)
            if f.get("time"):
                return {"minutes": round(f["time"] / 60, 1), "grams": f.get("grams"), "profile": "file", "plates": 1}
        elif x == ".3mf":
            f = meshio.sliced_3mf_facts(read_bytes(path))
            if f:
                return dict(f, profile="file")
    except Exception as e:
        log(f"file estimate {path}: {e!r}"[:300])
    return None


# ------------------------------------------------------------------ Estimates
def _of_plate(r, one):
    """An answer about one plate says which, and the grams of each colour when they are known."""
    if one is None:
        return r
    r = dict(r, plate=one["n"])
    if r["state"] == "ready":
        if len(one["colours"]) == 1:
            r["per_g"] = [0.0] * (one["colours"][0]["slot"] - 1) + [r.get("grams")]
        else:
            r["fallback"] = True        # several colours, sliced as one
    return r


def estimate_start(path, scale, profile, tune=None, retry=False, plate=None):
    """Start an OrcaSlicer estimate for an unsliced model or saved 3MF project, or for one plate of a project.
    The slicer helper slices a project whole, so a plate is sliced from its mesh; for a plate in several colours the
    numbers its own slicer saved in the file come first, since those know each colour."""
    one = plates.pick(path or "", plate)
    if one and len(one["colours"]) > 1 and one.get("sliced") and str(scale or 100) in ("100", "100.0"):
        return dict(one["sliced"], state="ready", ok=True, profile="file", plate=one["n"])
    if estimate is None or not estimate.configured():
        return {
            "state": "unconfigured",
            "error": "No slicer helper is set up on this install.",
            "doc": SLICER_DOC_URL,
        }
    if not estimate.available():
        return {"state": "unavailable", "doc": SLICER_DOC_URL}
    path = (path or "").strip("/")
    if ext_of(path) in CAD_EXT:
        raise ValidationError(CAD_REFUSED)
    try:
        sc = max(1.0, min(float(scale or 100), 2000.0))
    except (TypeError, ValueError):
        sc = 100.0
    raw_profile = str(profile or "everyday").strip()
    resolved = profiles.resolve(raw_profile, tune=tune, saved_presets=settings.presets())
    # Keep exact legacy Orca cache keys/presets when using standard/minis/minis02 untuned.
    legacy_untuned = raw_profile in ("standard", "minis", "minis02") and not resolved["tuned"]
    overrides = None if legacy_untuned else resolved["settings"]
    orca_prof = raw_profile if legacy_untuned else resolved["orca_profile"]
    prof_label = raw_profile if legacy_untuned else resolved["id"]
    key = f"{path}|{version_of(path)}"
    if ext_of(path) == ".3mf":
        disk, inner = resolve(path)
        unit = meshio.unit_mm(disk if inner is None else io.BytesIO(read_bytes(path)))
        if unit != 1.0:     # answers kept under the plain key were worked out with the numbers taken as millimetres
            key += f"|unit {unit:g}"
    if one:
        key += f"|plate {one['n']}"
    # A job for this file version, scale and profile that is already done, failed or queued answers without
    # reading the model again (the same ids submit/submit_project would work out after reading it).
    as_project = one is None and abs(sc - 100) < 0.01 and os.path.isfile(os.path.join(ROOT, path))
    if as_project and estimate.cached(estimate.job_id(key, 100, "project"), retry=bool(retry)):
        return estimate_get(estimate.job_id(key, 100, "project"))
    jid = estimate.job_id(key, sc, orca_prof, overrides=overrides, nozzle=resolved["nozzle"])
    if estimate.cached(jid, retry=bool(retry)):
        return _of_plate(estimate_get(jid), one)
    # the whole mesh is read here (what is sliced must be the file itself), so it takes its share of one memory pool
    with membudget.HEAVY.take(membudget.guess_peak(path), f"estimate {path}"), membudget.watch("estimate", path) as w:
        data = read_bytes(path)
        tris, slots, _pal = plates.mesh(data, one["items"]) if one else meshio.read_mesh(data, ext_of(path))
        w["faces"] = len(tris)
        multi = slots is not None and len(np.unique(slots)) > 1 and b"Metadata/project_settings.config" in data
        del data, slots, _pal
        if multi and as_project:
            jid = estimate.submit_project(
                key,
                path,
                os.path.basename(path),
                tris=tris,
                profile=orca_prof,
                overrides=overrides,
                profile_name=prof_label,
                retry=bool(retry),
            )
            del tris
            return estimate_get(jid)
        jid = estimate.submit(
            key,
            tris,
            sc,
            orca_prof,
            os.path.basename(path),
            overrides=overrides,
            nozzle=resolved["nozzle"],
            profile_name=prof_label,
            retry=bool(retry),
        )
        del tris
    return _of_plate(estimate_get(jid), one)


def estimate_get(jid, path=None, plate=None):
    """path and plate: what estimate_start was asked, so the answer about a plate has its colours too."""
    if estimate is None:
        return {"state": "unavailable"}
    if not isinstance(jid, str) or not EST_ID_RE.match(jid):
        raise NotFound("invalid estimate id")
    r = estimate.result(jid)
    if r is None:
        raise NotFound(jid)
    r = dict(r)
    r["id"] = jid
    r["state"] = "pending" if r.get("pending") else ("ready" if r.get("ok") else "error")
    return _of_plate(r, plates.pick(path, plate) if path else None)
