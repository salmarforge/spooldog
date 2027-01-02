"""The plates of a 3MF project: what is on each one, and the mesh of a single plate. Who stands on which plate comes
from convert_read, which reads Orca, Bambu and PrusaSlicer projects. A file with fewer than two plates, or with a plate
list that makes no sense, has none here and is shown as one model."""
import hashlib
import io
import json
import os
import urllib.parse
import zipfile

import numpy as np

import convert_read
import media
import meshio
import parts3mf
import prusa3mf
from config import CACHE, MESH_MEM_MB, AppError, NotFound, ValidationError, ext_of, log, release_memory
from library import read_bytes, resolve, version_of

VERSION = 2                     # raise it when what is kept per file changes
MAX_PICTURE = 8 << 20
_PNG = b"\x89PNG\r\n\x1a\n"
_SETTINGS = "Metadata/model_settings.config"
_UNREADABLE = (*convert_read.BROKEN, prusa3mf.PrusaError, meshio.MeshError)


def _orca(data):
    """The project in Orca's layout: PrusaSlicer's is rewritten, any other stays as it is."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if not prusa3mf.is_prusa(z.namelist()):
            return data
    out = io.BytesIO()
    prusa3mf.translate(io.BytesIO(data), out)
    return out.getvalue()


def _picture(z, n):
    """The slicer's own picture of plate n, or None."""
    try:
        info = z.getinfo(f"Metadata/plate_{n}.png")
        body = z.read(info) if info.file_size <= MAX_PICTURE else b""
    except _UNREADABLE:
        return None
    return body if body.startswith(_PNG) else None


def _read(data):
    """The plates of a project, [] when there are fewer than two or the list is odd."""
    data = _orca(data)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if _SETTINGS not in z.namelist() or \
                parts3mf.read_bounded(z, _SETTINGS, parts3mf.MAX_META_BYTES, convert_read.ConvertError).count(b"<plate") < 2:
            return []
    project = convert_read.read_project(io.BytesIO(data))
    found = [p for p in project["plate_items"] if p["items"]]       # an empty plate has nothing to show or print
    numbers = [p["n"] for p in found]
    items = [i for p in found for i in p["items"]]
    if len(found) < 2 or min(numbers) < 1 or len(set(numbers)) < len(numbers) or len(set(items)) < len(items):
        return []
    tris, slots, palette, spans = meshio.read_items(data)
    if not set(items) <= set(spans):
        return []
    objects = {p["n"]: p["objects"] for p in project["plates"]}
    colours = {c["slot"]: c for c in project["colours"]}
    sliced = {n: facts for n, *facts in meshio.sliced_plates(data)}
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for p in found:
            parts = [spans[i] for i in p["items"] if spans[i][0] < spans[i][1]]
            if not parts:
                return []
            lo = np.min([tris[a:b].min(axis=(0, 1)) for a, b in parts], axis=0)
            hi = np.max([tris[a:b].max(axis=(0, 1)) for a, b in parts], axis=0)
            size = [round(float(v), 1) for v in hi - lo]
            if not max(np.abs(lo).max(), np.abs(hi).max()) < meshio.FAR:      # NaN fails too
                return []
            used = sorted({max(1, int(s)) for a, b in parts for s in np.unique(slots[a:b])})
            plate = {
                "n": p["n"],
                "name": p["name"],
                "objects": objects[p["n"]],
                "colours": [{"slot": s,
                             "hex": colours.get(s, {}).get("hex") or (palette[s - 1] if s <= len(palette) else ""),
                             "material": colours.get(s, {}).get("material") or "PLA"} for s in used],
                "size": size,
                "picture": _picture(z, p["n"]) is not None,
                "items": p["items"],
            }
            import canprint      # here: it imports the queue, which imports this file
            on = np.concatenate([np.arange(a, b) for a, b in parts])
            grams, areas = canprint.estimate_grams(tris[on])
            of_slot = np.maximum(1, slots[on])
            plate["est_g"] = {str(s): grams * float(areas[of_slot == s].sum()) / (float(areas.sum()) or 1.0) for s in used}
            if p["n"] in sliced:
                secs, grams, per = sliced[p["n"]]
                plate["sliced"] = {"minutes": round(secs / 60, 1), "grams": round(grams, 1),
                                   "per_g": [round(per.get(s, 0.0), 1) for s in range(1, max(per, default=0) + 1)]}
            out.append(plate)
    return out


def _build(rel):
    try:
        return _read(read_bytes(rel))
    except _UNREADABLE as e:
        log(f"plates of {rel}: {e!r}"[:300])
        return []


def child(req):
    """The preview helper's side of _plates."""
    media._cache_put(req["out"], json.dumps(_build(req["rel"])).encode())
    return {}


def _plates(rel):
    """What _read says of this file, kept for each version of it."""
    if ext_of(rel) != ".3mf":
        return []
    key = hashlib.sha1(f"{rel}|{version_of(rel)}|{MESH_MEM_MB}|plates {VERSION}".encode()).hexdigest()
    path = os.path.join(CACHE, "mesh", key + ".plates")
    hit = media._cache_get(path)
    if hit is None:
        if media.is_refused(rel):
            return []
        with media.heavy_view:
            hit = media._cache_get(path)
            if hit is None:
                try:
                    if media._needs_child(rel):
                        media.run_child("plates", rel, remember=False, out=path)
                        hit = media._cache_get(path)
                    else:
                        hit = json.dumps(_build(rel)).encode()
                except NotFound:
                    raise
                except (AppError, meshio.MeshError) as e:       # too big to read, or too slow: one model, as before
                    log(f"plates of {rel}: {e!r}"[:300])
                    hit = b"[]"
                finally:
                    release_memory()
                hit = hit or b"[]"
                media._cache_put(path, hit)
    return json.loads(hit)


def listing(rel):
    """GET /api/plates: {"path", "plates"}; no plates for a file that is shown as one model."""
    rel = (rel or "").strip("/")
    resolve(rel)
    out = []
    for p in _plates(rel):
        p = {k: v for k, v in p.items() if k not in ("items", "sliced", "est_g")}
        p["picture"] = "/api/plates/picture?" + urllib.parse.urlencode(
            {"path": rel, "plate": p["n"], "v": version_of(rel)}) if p["picture"] else None
        out.append(p)
    return {"path": rel, "plates": out}


def pick(rel, plate):
    """The plate asked for, or None for the whole model: nothing asked, or a file without plates."""
    if plate is None or plate == "":
        return None
    n = convert_read.parse_slot_int(plate)
    if n is None:
        raise ValidationError("A plate is asked for by its number.")
    found = _plates(rel.strip("/"))
    if not found:
        return None
    for p in found:
        if p["n"] == n:
            return p
    raise NotFound("That project has no such plate.")


def picture(rel, plate):
    """The PNG the slicer saved for one plate."""
    p = pick(rel or "", plate)
    if p is None or not p["picture"]:
        raise NotFound("That plate has no picture.")
    with zipfile.ZipFile(io.BytesIO(read_bytes(rel))) as z:
        return _picture(z, p["n"])


def mesh(data, items):
    """What meshio.read_mesh answers, for the things on one plate (items: that plate's "items")."""
    try:
        tris, slots, palette, spans = meshio.read_items(_orca(data))
        keep = np.zeros(len(tris), dtype=bool)
        for oid, nth in items:
            a, b = spans[(oid, nth)]
            keep[a:b] = True
    except _UNREADABLE as e:
        if isinstance(e, meshio.MeshError):
            raise
        raise meshio.MeshError(meshio.DAMAGED) from e
    # slot numbers as in the whole model, so a one-colour plate of a project keeps its colour
    several = len(np.unique(slots)) > 1
    tris, slots = tris[keep], slots[keep]
    return (tris, slots, palette) if several else (tris, None, [])
