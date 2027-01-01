"""Mesh reading (STL, OBJ, AMF, 3MF incl. Orca/Bambu paint), vertex-cluster simplification and a small
software renderer for thumbnails. numpy only; Pillow for the image."""
import array
import io
import json
import re
import struct
import zipfile
import zlib
import xml.etree.ElementTree as ET

import numpy as np

from config import env_int

GREY = (176, 182, 190)
MAX_MESH_FACES = env_int("PRINTS_MAX_READ_FACES", 8000000)
MAX_3MF_XML_BYTES = env_int("PRINTS_MAX_XML_MB", 400) * 1024 * 1024


class MeshError(Exception):
    pass


class MeshTooLarge(MeshError):
    pass


FAR = 1e9       # no real model reaches this far, in mm; scrambled numbers do
DAMAGED = "This file could not be read. It may be damaged."
NO_MODEL = "There is no model in this file."
# What a cut-off or scrambled file makes the readers below raise
_BROKEN = (ValueError, LookupError, EOFError, RuntimeError, struct.error, zlib.error, zipfile.BadZipFile)


# ---------------------------------------------------------------- readers
def read_mesh(data: bytes, ext: str):
    """Return (tris float32 (n,3,3), slots uint8 (n,) filament number per face or None, palette ['#RRGGBB', ...]
    for filaments 1..N). A damaged file raises MeshError in words a person can read."""
    if not data[:4096].strip() and not data.strip():
        raise MeshError(NO_MODEL)
    try:
        tris, slots, palette = _read_any(data, ext.lower())
    except _BROKEN as e:
        raise MeshError(DAMAGED) from e
    if len(tris) and not (tris.min() > -FAR and tris.max() < FAR):       # NaN fails both
        good = ((tris > -FAR) & (tris < FAR)).all(axis=(1, 2))
        if 2 * np.count_nonzero(good) <= len(good):
            raise MeshError(DAMAGED)
        tris, slots = tris[good], slots[good] if slots is not None else None
    if not len(tris):
        raise MeshError(NO_MODEL)
    return tris, slots, palette


def read_items(data: bytes):
    """A 3MF with each thing on its beds told apart: (tris, slots, palette, {(object id, how manyth of it): (first
    face, end)}). Slots are always given, also when there is one colour."""
    spans = {}
    try:
        tris, slots, palette = _read_3mf(data, spans)
    except _BROKEN as e:
        raise MeshError(DAMAGED) from e
    return tris, slots, palette, spans


def _read_any(data: bytes, ext: str):
    if ext == ".stl":
        return _read_stl(data), None, []
    if ext == ".obj":
        return _read_obj(data), None, []
    if ext == ".3mf":
        return _read_3mf(data)
    if ext == ".amf":
        import amf
        try:
            return amf.read_amf(data)
        except amf.AmfTooLarge as e:
            raise MeshTooLarge(str(e))
        except amf.AmfError as e:
            raise MeshError(DAMAGED) from e
    raise MeshError("unsupported type " + ext)


def _check_faces(n):
    if n > MAX_MESH_FACES:
        raise MeshTooLarge("This model has too many faces to open safely in the viewer.")


def cut_off(data: bytes, ext: str) -> bool:
    """True for an STL that ends before it should: read_mesh still gives the triangles that are there."""
    if ext.lower() != ".stl" or len(data) < 84:
        return False
    n = int.from_bytes(data[80:84], "little")
    if 84 + 50 * n == len(data):
        return False
    if data[:512].lstrip().lower().startswith(b"solid") and _STL_VERTEX.search(data, 0, 4096):
        return b"endsolid" not in data[-4096:].lower()
    return n > (len(data) - 84) // 50


def _read_stl(data: bytes):
    if len(data) >= 84:
        n = int.from_bytes(data[80:84], "little")
        if n > 0 and 84 + 50 * n == len(data):
            _check_faces(n)
            rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                                count=n, offset=84)
            return np.ascontiguousarray(rec["v"])
    if data[:512].lstrip().lower().startswith(b"solid"):
        v = _stl_text_vertices(data)
        if v is not None:
            v = v[: len(v) // 3 * 3]
            return v.reshape(-1, 3, 3)
    if (len(data) == 84 and data[80:] == bytes(4)) or (data[:512].lstrip().lower().startswith(b"solid")
                                                       and b"endsolid" in data[-4096:].lower()):
        raise MeshError(NO_MODEL)
    # binary with a wrong count in the header: trust the size
    n = (len(data) - 84) // 50
    if n <= 0:
        raise MeshError(DAMAGED)
    _check_faces(n)
    rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                        count=n, offset=84)
    return np.ascontiguousarray(rec["v"])


_STL_VERTEX = re.compile(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", re.I)
_TEXT_CHUNK = 8 * 1024 * 1024


def _stl_text_vertices(data: bytes):
    """Vertices of a text STL as float32 (n, 3), or None when it has none. Read a few MB of lines at a time, so
    the Python objects the regex makes stay a small part of the file instead of many times its size."""
    parts = []
    count = 0
    pos = 0
    n = len(data)
    while pos < n:
        end = n if pos + _TEXT_CHUNK >= n else data.find(b"\n", pos + _TEXT_CHUNK)
        end = n if end < 0 else end + 1
        nums = _STL_VERTEX.findall(data, pos, end)
        pos = end
        if nums:
            count += len(nums)
            _check_faces(count // 3)
            parts.append(np.array(nums, dtype=np.float32))
        del nums
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else np.concatenate(parts)


def _lines(data: bytes):
    """The lines of a text file one at a time (no list of every line). Files with only CR line ends are rare and
    small; those are split the old way."""
    if b"\n" not in data[:1 << 16] and b"\r" in data[:1 << 16]:
        return iter(data.splitlines())
    return io.BytesIO(data)


def _read_obj(data: bytes):
    verts = array.array("f")
    faces = array.array("i")
    nverts = 0
    nfaces = 0
    for line in _lines(data):
        line = line.lstrip()
        if line.startswith((b"v ", b"v\t")):
            p = line.split()
            verts.append(float(p[1]))
            verts.append(float(p[2]))
            verts.append(float(p[3]))
            nverts += 1
        elif line.startswith((b"f ", b"f\t")):
            # negative indices count back from the vertices read so far
            idx = [k if k > 0 else nverts + k + 1 for k in (int(t.split(b"/")[0]) for t in line.split()[1:])]
            for i in range(1, len(idx) - 1):
                nfaces += 1
                if nfaces > MAX_MESH_FACES:
                    _check_faces(nfaces)
                faces.append(idx[0] - 1)
                faces.append(idx[i] - 1)
                faces.append(idx[i + 1] - 1)
    if not nfaces:
        raise MeshError(NO_MODEL)
    v = np.frombuffer(verts, dtype=np.float32).reshape(-1, 3).copy()
    f = np.frombuffer(faces, dtype=np.int32).reshape(-1, 3)
    if f.size and (f.min() < 0 or f.max() >= len(v)):
        raise MeshError("OBJ face points past the vertex list")
    # OBJ files are usually Y-up; print files are Z-up. Turn Y-up into Z-up.
    v = v[:, [0, 2, 1]] * np.array([1, -1, 1], dtype=np.float32)
    return v[f]


_HEX_LUT = [-1] * 256
for _i, _ch in enumerate(b"0123456789ABCDEF"):
    _HEX_LUT[_ch] = _i
for _i, _ch in enumerate(b"abcdef", 10):
    _HEX_LUT[_ch] = _i


def _decode_paint_bytes(s: bytes) -> int:
    """Orca/Bambu/Prusa paint_color hex bytes -> dominant leaf filament number (0 = not painted)."""
    lut = _HEX_LUT
    i = len(s) - 1
    states = {}
    while i >= 0:
        nib = lut[s[i]]
        i -= 1
        if nib < 0 or (nib & 3):   # invalid or split: children follow
            continue
        st = nib >> 2
        if st == 3 and i >= 0:
            nib2 = lut[s[i]]
            i -= 1
            if nib2 < 0:
                continue
            st = nib2 + 3
        states[st] = states.get(st, 0) + 1
    if not states:
        return 0
    return min(max(states, key=states.get), 255)


def _matrix(t):
    m = np.eye(4)
    if t:
        a = [float(x) for x in t.split()]
        if len(a) == 12:
            m[:3, :3] = np.array(a[:9]).reshape(3, 3)   # row-vector convention (3MF spec)
            m[3, :3] = a[9:12]
    return m


_ATTR = re.compile(rb'([\w:.-]+)\s*=\s*"([^"]*)"')
_OBJ = re.compile(rb"<(?:\w+:)?object\b([^>]*)>(.*?)</(?:\w+:)?object>", re.S)
_COMP = re.compile(rb"<(?:\w+:)?component\b([^>]*?)/?>")
_ITEM = re.compile(rb"<(?:\w+:)?item\b([^>]*?)/?>")
_BASEMATS = re.compile(rb"<(?:\w+:)?basematerials\b([^>]*)>(.*?)</(?:\w+:)?basematerials>", re.S)
_BASE = re.compile(rb"<(?:\w+:)?base\b([^>]*?)/?>")
_VERT_FAST = re.compile(rb'<(?:\w+:)?vertex\s+x="([^"]+)"\s+y="([^"]+)"\s+z="([^"]+)"')
_VERT_ANY = re.compile(rb"<(?:\w+:)?vertex\b([^>]*?)/?>")
_TRI = re.compile(rb"<(?:\w+:)?triangle\b([^>]*?)/?>")
_TRI_FAST = re.compile(rb'<(?:\w+:)?triangle\s+v1="(\d+)"\s+v2="(\d+)"\s+v3="(\d+)"(?:[^>]*?\b(?:paint_color|slic3rpe:mmu_segmentation)="([0-9A-Fa-f]*)")?')


# a 3MF says what its numbers are measured in; millimetres when it says nothing
_UNIT = re.compile(rb"""<(?:\w+:)?model\b[^>]*?\sunit\s*=\s*["'](\w+)["']""")
_MM = {b"micron": 0.001, b"millimeter": 1.0, b"centimeter": 10.0, b"inch": 25.4, b"foot": 304.8, b"meter": 1000.0}


def unit_mm(src) -> float:
    """Millimetres in one of a 3MF's units, reading only the start of its model (src: a path or file object)."""
    try:
        with zipfile.ZipFile(src) as z:
            with z.open(_root_model([n for n in z.namelist() if n.lower().endswith(".model")])) as f:
                said = _UNIT.search(f.read(1 << 16))
    except Exception:       # a file that cannot be read says so when it is opened
        return 1.0
    return _MM.get(said.group(1).lower(), 1.0) if said else 1.0


def _root_model(models):
    return next((n for n in models if n.lower() == "3d/3dmodel.model"), models[0])


_OBJ_OPEN = re.compile(rb"<((?:\w+:)?object)\b([^>]*)>")


def _objects(raw):
    """(attributes, body) per <object>, using find() for the end tag (a lazy regex is slow on 100 MB)."""
    pos = 0
    while True:
        m = _OBJ_OPEN.search(raw, pos)
        if not m:
            return
        if m.group(2).rstrip().endswith(b"/"):
            yield m.group(2), b""
            pos = m.end()
            continue
        end = raw.find(b"</" + m.group(1) + b">", m.end())
        if end < 0:
            end = len(raw)
        yield m.group(2), raw[m.end():end]
        pos = end


def _parse_mesh(body, face_budget=MAX_MESH_FACES):
    """Stream vertices and triangles from one <object> body without materializing Python tuple lists or
    fixed-width Unicode paint arrays (which blow up RAM when a single triangle has a long paint_color)."""
    nv = body.count(b"<vertex") + body.count(b":vertex ")
    nt = body.count(b"<triangle ") + body.count(b":triangle ")
    if nt > face_budget:
        raise MeshTooLarge("This model has too many faces to open safely in the viewer.")

    vbuf = array.array("d")
    vcount = 0
    for m in _VERT_FAST.finditer(body):
        vbuf.append(float(m.group(1)))
        vbuf.append(float(m.group(2)))
        vbuf.append(float(m.group(3)))
        vcount += 1
    if vcount != nv:
        vbuf = array.array("d")
        for m in _VERT_ANY.finditer(body):
            a = dict(_ATTR.findall(m.group(1)))
            vbuf.append(float(a[b"x"]))
            vbuf.append(float(a[b"y"]))
            vbuf.append(float(a[b"z"]))
    verts = np.frombuffer(vbuf, dtype=np.float64).reshape(-1, 3).copy()
    del vbuf

    fbuf = array.array("i")
    pbuf = bytearray()
    cache = {b"": 0}
    has_paint = False
    tcount = 0
    for m in _TRI_FAST.finditer(body):
        tcount += 1
        if tcount > face_budget:
            raise MeshTooLarge("This model has too many faces to open safely in the viewer.")
        fbuf.append(int(m.group(1)))
        fbuf.append(int(m.group(2)))
        fbuf.append(int(m.group(3)))
        p = m.group(4)
        if p:
            st = cache.get(p)
            if st is None:
                st = _decode_paint_bytes(p)
                if len(cache) < 4096:
                    cache[p] = st
            pbuf.append(st)
            if st:
                has_paint = True
        else:
            pbuf.append(0)
    if tcount != nt:
        fbuf = array.array("i")
        pbuf = bytearray()
        has_paint = False
        tcount = 0
        for m in _TRI.finditer(body):
            tcount += 1
            if tcount > face_budget:
                raise MeshTooLarge("This model has too many faces to open safely in the viewer.")
            a = {k.split(b":")[-1]: val for k, val in _ATTR.findall(m.group(1))}
            fbuf.append(int(a[b"v1"]))
            fbuf.append(int(a[b"v2"]))
            fbuf.append(int(a[b"v3"]))
            p = a.get(b"paint_color") or a.get(b"mmu_segmentation") or b""
            if p:
                st = cache.get(p)
                if st is None:
                    st = _decode_paint_bytes(p)
                    if len(cache) < 4096:
                        cache[p] = st
                pbuf.append(st)
                if st:
                    has_paint = True
            else:
                pbuf.append(0)
    if not tcount:
        return (verts, np.zeros((0, 3), np.int32), None)
    faces = np.frombuffer(fbuf, dtype=np.int32).reshape(-1, 3).copy()
    del fbuf
    if faces.min() < 0 or faces.max() >= len(verts):
        raise MeshError("3MF triangle points past the vertex list")
    paint = np.frombuffer(pbuf, dtype=np.uint8).copy() if has_paint else None
    return (verts, faces, paint)


def _read_zip_bounded(z, name, limit):
    info = z.getinfo(name)
    if info.file_size > limit:
        raise MeshTooLarge("This 3MF file expands too large to open safely in the viewer.")
    with z.open(info) as f:
        buf = f.read(limit + 1)
    if len(buf) > limit:
        raise MeshTooLarge("This 3MF file expands too large to open safely in the viewer.")
    return buf


_STAND_IN = ["#C9A23A", "#B5231D", "#2B2B2E", "#F0F0EA", "#3A6EA5", "#6B7A3A", "#F28C28", "#8E9093"]


def _read_3mf(data: bytes, spans=None):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise MeshError(DAMAGED)
    names = z.namelist()
    models = [n for n in names if n.lower().endswith(".model")]
    if not models:
        raise MeshError(NO_MODEL)
    root_model = _root_model(models)

    # filament colours and per-object/part extruders (Orca, Bambu)
    fil_colors = []
    for cfg in ("Metadata/project_settings.config",):
        if cfg in names:
            try:
                fil_colors = json.loads(_read_zip_bounded(z, cfg, 16 * 1024 * 1024)).get("filament_colour", []) or []
            except Exception:
                fil_colors = []
    extruder = {}   # (object id, part id or None) -> extruder
    helpers = set()  # (object id, part id) of modifiers, negative volumes and support shapes: not the model
    if "Metadata/model_settings.config" in names:
        try:
            ms = ET.fromstring(_read_zip_bounded(z, "Metadata/model_settings.config", 16 * 1024 * 1024))
            for ob in ms.iter("object"):
                oid = ob.get("id")
                for md in ob.findall("metadata"):
                    if md.get("key") == "extruder":
                        extruder[(oid, None)] = int(md.get("value"))
                for part in ob.iter("part"):
                    if part.get("subtype", "normal_part") != "normal_part":
                        helpers.add((oid, part.get("id")))
                    for md in part.findall("metadata"):
                        if md.get("key") == "extruder":
                            extruder[(oid, part.get("id"))] = int(md.get("value"))
        except Exception:
            pass

    objects = {}   # (file, id) -> dict(mesh=(v, f, paint_uint8) or None, comps=[(file, id, matrix)], pid, pindex)
    base_mats = {}   # (file, id) -> [displaycolor, ...]
    root_items = []
    unit = [1.0]
    xml_budget = [MAX_3MF_XML_BYTES]
    parsed_faces = [0]

    def attrs(b):
        return {k.decode().split(":")[-1]: v.decode() for k, v in _ATTR.findall(b)}

    def load(file):
        raw = _read_zip_bounded(z, file, xml_budget[0])
        xml_budget[0] -= len(raw)
        if b"basematerials" in raw:
            for bm in _BASEMATS.finditer(raw):
                ba = attrs(bm.group(1))
                cols = [attrs(m.group(1)).get("displaycolor", "") for m in _BASE.finditer(bm.group(2))]
                if ba.get("id") and cols:
                    base_mats[(file, ba["id"])] = cols
        if file == root_model:
            said = _UNIT.search(raw, 0, 1 << 16)
            unit[0] = _MM.get(said.group(1).lower(), 1.0) if said else 1.0
            root_items.extend(attrs(m.group(1)) for m in _ITEM.finditer(raw))
        for a_raw, body in _objects(raw):
            a = attrs(a_raw)
            entry = {"mesh": None, "comps": [], "pid": a.get("pid"), "pindex": a.get("pindex")}
            if b"<mesh" in body or b":mesh" in body:
                mesh = _parse_mesh(body, face_budget=max(0, MAX_MESH_FACES - parsed_faces[0]))
                parsed_faces[0] += len(mesh[1])
                entry["mesh"] = mesh
            for cm in _COMP.finditer(body):
                ca = attrs(cm.group(1))
                entry["comps"].append(((ca.get("path") or file).lstrip("/"), ca.get("objectid"),
                                       _matrix(ca.get("transform"))))
            objects[(file, a.get("id"))] = entry
        del raw

    for m in models:
        load(m)

    out_t, out_s = [], []
    emitted_faces = [0]
    bm_slots = {}   # (file, pid, pindex) -> 1-based slot
    bm_colors = []

    def emit(file, oid, mat, top_id, depth=0):
        e = objects.get((file, oid))
        if e is None or depth > 8 or (top_id, oid) in helpers:
            return
        if e["mesh"] is not None and len(e["mesh"][1]):
            v, f, paint = e["mesh"]
            emitted_faces[0] += len(f)
            if emitted_faces[0] > MAX_MESH_FACES:
                raise MeshTooLarge("This model has too many faces to open safely in the viewer.")
            vt = (v @ mat[:3, :3] + mat[3, :3]).astype(np.float32)
            out_t.append(vt[f])
            if (top_id, oid) in extruder or (top_id, None) in extruder:
                base = max(0, min(int(extruder.get((top_id, oid), extruder.get((top_id, None), 1))), 255))
            elif e["pid"] and e["pindex"] is not None and (file, e["pid"]) in base_mats:
                key = (file, e["pid"], e["pindex"])
                slot = bm_slots.get(key)
                if slot is None:
                    try:
                        pidx = int(e["pindex"])
                        col = base_mats[(file, e["pid"])][pidx]
                    except (ValueError, IndexError):
                        col = ""
                    slot = min(len(bm_colors) + 1, 255)
                    bm_slots[key] = slot
                    bm_colors.append(col)
                base = slot
            else:
                base = 1
            if paint is not None and len(paint) == len(f):
                out_s.append(np.where(paint, paint, np.uint8(base)))
            else:
                out_s.append(np.full(len(f), base, dtype=np.uint8))
        for (cf, cid, cm) in e["comps"]:
            emit(cf, cid, cm @ mat, top_id, depth + 1)

    if root_items:
        seen = {}
        for it in root_items:
            oid, first = it.get("objectid"), emitted_faces[0]
            emit(root_model, oid, _matrix(it.get("transform")), oid)
            if spans is not None:
                spans[(oid, seen.get(oid, 0))] = (first, emitted_faces[0])
                seen[oid] = seen.get(oid, 0) + 1
    else:
        for (file, oid) in list(objects):
            if file == root_model:
                emit(file, oid, np.eye(4), oid)
    objects.clear()
    if not out_t:
        raise MeshError(NO_MODEL)
    tris = out_t[0] if len(out_t) == 1 else np.concatenate(out_t)
    slots = out_s[0] if len(out_s) == 1 else np.concatenate(out_s)
    del out_t, out_s
    if unit[0] != 1.0:
        tris = tris * np.float32(unit[0])
    if not fil_colors and bm_colors:
        fil_colors = bm_colors
    palette = []
    for c in fil_colors:
        c = (c or "").lstrip("#")[:6]
        palette.append("#" + c.upper() if len(c) == 6 else "#B0B6BE")
    if spans is None and len(np.unique(slots)) < 2:
        return tris, None, []
    # painted but saved without filament colours (e.g. written by a script): stand-in colours so the parts still show
    while len(palette) < int(slots.max()):
        palette.append(_STAND_IN[len(palette) % len(_STAND_IN)])
    return tris, slots, palette


def slot_colors(slots, palette):
    """Per-face RGB from filament numbers and the file's palette (for thumbnails)."""
    if slots is None:
        return None
    table = np.tile(np.array(GREY, dtype=np.uint8), (256, 1))
    for i, h in enumerate(palette):
        table[i + 1] = [int(h[k:k + 2], 16) for k in (1, 3, 5)]
    return table[slots]


def thumbnail_from_3mf(data: bytes):
    """Embedded slicer thumbnail, if any (Orca/Bambu/Prusa)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        return None
    names = z.namelist()
    plates = sorted((int(m.group(1)), n) for n in names
                    for m in [re.fullmatch(r"Metadata/plate_(\d+)\.png", n)] if m)
    if plates:              # the slicer's own picture of its first plate, in the filament colours
        return z.read(plates[0][1])
    for cand in ("Metadata/thumbnail.png", "Thumbnails/thumbnail.png",
                 "Metadata/plate_1_small.png"):
        if cand in names:
            return z.read(cand)
    for n in names:
        if n.lower().endswith(".png") and "thumbnail" in n.lower():
            return z.read(n)
    return None


def sliced_plates(data: bytes):
    """[(plate number, seconds, grams, {filament number: grams})] of the plates of a 3MF that were sliced
    (Orca/Bambu Metadata/slice_info.config)."""
    try:
        root = ET.fromstring(zipfile.ZipFile(io.BytesIO(data)).read("Metadata/slice_info.config"))
    except Exception:
        return []
    out = []
    for nth, plate in enumerate(root.iter("plate"), 1):
        md = {m.get("key"): m.get("value") for m in plate.iter("metadata")}
        try:
            s, g = float(md.get("prediction") or 0), float(md.get("weight") or 0)
        except ValueError:
            continue
        if not (0 < s < 1e9 and 0 <= g < 1e9):
            continue
        try:
            n = int(md.get("index") or nth)
            per = {int(f.get("id")): float(f.get("used_g")) for f in plate.iter("filament")}
        except (TypeError, ValueError):
            n, per = nth, {}
        out.append((n, s, g, {k: v for k, v in per.items() if 0 < k < 256 and 0 <= v < 1e9}))
    return out


def sliced_3mf_facts(data: bytes):
    """Print time and filament of a sliced 3MF, summed over its plates: {"minutes", "grams", "plates"}, or None when
    it was not sliced."""
    found = sliced_plates(data)
    n, secs, grams = len(found), sum(p[1] for p in found), sum(p[2] for p in found)
    return {"minutes": round(secs / 60, 1), "grams": round(grams, 2), "plates": n} if n else None


# ---------------------------------------------------------------- simplify
def simplify(tris, cols, max_faces):  # cols: any per-face array (slots or colours) or None
    """Vertex clustering: snap vertices to a grid and drop collapsed faces. Fast, rough, fine for a preview.
    Processes in chunks so multi-million-face meshes stay well below memory limits."""
    n = len(tris)
    if n <= max_faces:
        return tris, cols
    lo = tris.reshape(-1, 3).min(0)
    hi = tris.reshape(-1, 3).max(0)
    ext = float((hi - lo).max()) or 1.0
    res = int(np.sqrt(max_faces / 2.2)) * 2
    chunk = 500_000
    cell = ext / max(res, 1)
    for _ in range(8):
        cell = ext / max(res, 1)
        inv_cell = np.float32(1.0 / cell)
        k = 0
        for s0 in range(0, n, chunk):
            q = np.floor((tris[s0:s0 + chunk] - lo) * inv_cell).astype(np.int32)
            keep = ~(np.all(q[:, 0] == q[:, 1], axis=1) | np.all(q[:, 1] == q[:, 2], axis=1) |
                     np.all(q[:, 0] == q[:, 2], axis=1))
            k += int(keep.sum())
        if k <= max_faces * 1.05:
            break
        res = max(1, int(res * np.sqrt(max_faces / max(k, 1)) * 0.97))
    inv_cell = np.float32(1.0 / cell)
    out_t, out_c = [], []
    for s0 in range(0, n, chunk):
        sl = slice(s0, s0 + chunk)
        q = np.floor((tris[sl] - lo) * inv_cell).astype(np.int32)
        keep = ~(np.all(q[:, 0] == q[:, 1], axis=1) | np.all(q[:, 1] == q[:, 2], axis=1) |
                 np.all(q[:, 0] == q[:, 2], axis=1))
        if np.any(keep):
            out_t.append(((q[keep].astype(np.float32) + np.float32(0.5)) * np.float32(cell) + lo).astype(np.float32))
            if cols is not None:
                out_c.append(cols[sl][keep])
    if not out_t:
        return tris[:0], (cols[:0] if cols is not None else None)
    t = out_t[0] if len(out_t) == 1 else np.concatenate(out_t)
    c = (out_c[0] if len(out_c) == 1 else np.concatenate(out_c)) if cols is not None else None
    return t, c


# ---------------------------------------------------------------- encode for the browser
def encode(tris, slots, palette, total_faces, cut=False):
    """b'PMSH', uint32 2, uint32 header length, JSON header (padded to 4), uint16 quantized positions.
    Faces are sorted by filament; header 'groups' = [{slot, start, count, hex}] (hex from the file, may be null)."""
    n = len(tris)
    groups = []
    if slots is not None:
        order = np.argsort(slots, kind="stable")
        tris = tris[order]
        s = slots[order]
        vals, starts, counts = np.unique(s, return_index=True, return_counts=True)
        for v, st, c in zip(vals.tolist(), starts.tolist(), counts.tolist()):
            groups.append({"slot": v, "start": st, "count": c,
                           "hex": palette[v - 1] if 1 <= v <= len(palette) else None})
    else:
        groups.append({"slot": 0, "start": 0, "count": n, "hex": None})
    flat = tris.reshape(-1, 3)
    lo = flat.min(0).astype(np.float32)
    hi = flat.max(0).astype(np.float32)
    scale = np.maximum(hi - lo, 1e-6).astype(np.float32) / 65535.0
    q = np.round((flat - lo) / scale).clip(0, 65535).astype("<u2")
    head = json.dumps({"n": n, "total": int(total_faces), "lo": lo.tolist(), "scale": scale.tolist(),
                       "groups": groups, "palette": palette, **({"cut": True} if cut else {})}).encode()
    head += b" " * ((-len(head)) % 4)
    return b"PMSH" + np.array([2, len(head)], dtype="<u4").tobytes() + head + q.tobytes()


# ---------------------------------------------------------------- AR (USDZ for iPhone Quick Look)
def usdz(tris, slots, colours, scale_pct):
    """USDZ (stored zip, 64-byte aligned) with one mesh per filament. colours: {slot: (hex, finish)}; the slot 0
    entry is used for faces without a filament. Millimetres to metres, Z-up to Y-up, sitting on the floor."""
    import struct
    k = scale_pct / 100.0 / 1000.0
    flat = tris.reshape(-1, 3).astype(np.float64)
    lo = flat.min(0)
    hi = flat.max(0)
    c = (lo + hi) / 2
    p = np.empty_like(flat)
    p[:, 0] = (flat[:, 0] - c[0]) * k
    p[:, 1] = (flat[:, 2] - lo[2]) * k
    p[:, 2] = -(flat[:, 1] - c[1]) * k
    p = p.reshape(-1, 3, 3)
    if slots is None:
        slots = np.zeros(len(tris), dtype=np.uint8)
    out = ['#usda 1.0', '(', '    defaultPrim = "Root"', '    metersPerUnit = 1', '    upAxis = "Y"', ')', '',
           'def Xform "Root"', '{']
    mats = []
    for i, sl in enumerate(np.unique(slots).tolist()):
        t = p[slots == sl]
        q = np.round(t.reshape(-1, 3) * 1e6).astype(np.int64)
        uq, inv = np.unique(q, axis=0, return_inverse=True)
        pts = uq / 1e6
        hexc, finish = colours.get(sl) or colours.get(0) or ("#B9BFC7", "plain")
        rgb = [((int(hexc[j:j + 2], 16) / 255) ** 2.2) for j in (1, 3, 5)]
        finish = (finish or "").lower()
        rough = 0.9 if "matte" in finish else 0.3 if "silk" in finish else 0.55
        metal = 0.35 if "silk" in finish else 0.0
        nf = len(t)
        out += [f'    def Mesh "part{i}" (', '        prepend apiSchemas = ["MaterialBindingAPI"]', '    )', '    {',
                '        int[] faceVertexCounts = [' + ",".join(["3"] * nf) + ']',
                '        int[] faceVertexIndices = [' + ",".join(map(str, inv.reshape(-1).tolist())) + ']',
                '        point3f[] points = [' + ",".join("(%.6f,%.6f,%.6f)" % tuple(v) for v in pts) + ']',
                '        uniform token subdivisionScheme = "none"',
                '        uniform bool doubleSided = 1',
                f'        rel material:binding = </Root/Materials/mat{i}>', '    }']
        mats.append((i, rgb, rough, metal))
    out += ['    def Scope "Materials"', '    {']
    for i, rgb, rough, metal in mats:
        out += [f'        def Material "mat{i}"', '        {',
                f'            token outputs:surface.connect = </Root/Materials/mat{i}/PBR.outputs:surface>',
                '            def Shader "PBR"', '            {',
                '                uniform token info:id = "UsdPreviewSurface"',
                '                color3f inputs:diffuseColor = (%.4f, %.4f, %.4f)' % tuple(rgb),
                f'                float inputs:roughness = {rough}', f'                float inputs:metallic = {metal}',
                '                token outputs:surface', '            }', '        }']
    out += ['    }', '}', '']
    body = "\n".join(out).encode()
    name = b"model.usda"
    extra_len = (-(30 + len(name))) % 64 or 64
    if extra_len < 4:
        extra_len += 64
    extra = struct.pack("<HH", 0x1986, extra_len - 4) + b"\0" * (extra_len - 4)
    import zlib
    crc = zlib.crc32(body) & 0xFFFFFFFF
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc, len(body), len(body), len(name), len(extra))
    data = local + name + extra + body
    cd = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0, crc, len(body), len(body), len(name),
                     0, 0, 0, 0, 0, 0) + name
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(cd), len(data), 0)
    return data + cd + end


# ---------------------------------------------------------------- render
def render(tris, cols, size=320):
    """Splat renderer: samples every face on a barycentric grid finer than a pixel, keeps the nearest sample
    per pixel. Returns an RGBA PIL image, Z-up model seen from the front-right, a little above."""
    from PIL import Image

    S = size * 2
    az, el = np.radians(-35.0), np.radians(22.0)
    rz = np.array([[np.cos(az), -np.sin(az), 0], [np.sin(az), np.cos(az), 0], [0, 0, 1]])
    # camera: x right, y up, z towards the viewer. Model front faces -Y.
    to_cam = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=np.float64)
    rx = np.array([[1, 0, 0], [0, np.cos(el), -np.sin(el)], [0, np.sin(el), np.cos(el)]])
    R = (rx @ to_cam @ rz).astype(np.float32)
    P = tris.reshape(-1, 3) @ R.T
    lo = P.min(0)
    hi = P.max(0)
    span = float(max(hi[0] - lo[0], hi[1] - lo[1])) or 1.0
    k = S * 0.88 / span
    cx = (lo[0] + hi[0]) / 2
    cy = (lo[1] + hi[1]) / 2
    X = (P[:, 0] - cx) * k + S / 2
    Y = S / 2 - (P[:, 1] - cy) * k
    Z = P[:, 2]
    V = np.stack([X, Y, Z], 1).reshape(-1, 3, 3).astype(np.float32)

    nrm = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]) @ R.T
    ln = np.linalg.norm(nrm, axis=1)
    ok = ln > 0
    nrm[ok] /= ln[ok, None]
    light1 = np.array([-0.35, 0.55, 0.76], dtype=np.float32)
    light1 /= np.linalg.norm(light1)
    light2 = np.array([0.6, -0.2, 0.5], dtype=np.float32)
    light2 /= np.linalg.norm(light2)
    facing = np.sign(nrm[:, 2])
    facing[facing == 0] = 1
    nn = nrm * facing[:, None]
    shade = 0.28 + 0.62 * np.clip(nn @ light1, 0, 1) + 0.22 * np.clip(nn @ light2, 0, 1)
    base = (cols.astype(np.float32) if cols is not None else np.tile(np.array(GREY, np.float32), (len(tris), 1)))
    fcol = np.clip(base * shade[:, None], 0, 255).astype(np.uint8)

    e = np.stack([V[:, 1, :2] - V[:, 0, :2], V[:, 2, :2] - V[:, 1, :2], V[:, 0, :2] - V[:, 2, :2]], 1)
    emax = np.sqrt((e ** 2).sum(2)).max(1)
    m = np.ceil(emax / 0.7).astype(np.int32)
    m = np.clip(m, 0, 900)

    zbuf = np.full(S * S, -np.inf, dtype=np.float32)
    cbuf = np.zeros((S * S, 3), dtype=np.uint8)

    def splat(px, py, pz, pc):
        ix = px.astype(np.int32)
        iy = py.astype(np.int32)
        inside = (ix >= 0) & (ix < S) & (iy >= 0) & (iy < S)
        idx = (iy * S + ix)[inside]
        pz = pz[inside]
        pc = pc[inside]
        if not len(idx):
            return
        order = np.lexsort((-pz, idx))
        idx = idx[order]
        pz = pz[order]
        pc = pc[order]
        first = np.r_[True, idx[1:] != idx[:-1]]
        idx, pz, pc = idx[first], pz[first], pc[first]
        better = pz > zbuf[idx]
        zbuf[idx[better]] = pz[better]
        cbuf[idx[better]] = pc[better]

    for mv in np.unique(m):
        sel = np.nonzero(m == mv)[0]
        if mv <= 1:
            # centroid plus corners
            pts = V[sel]
            for w in ((1 / 3, 1 / 3, 1 / 3), (1, 0, 0), (0, 1, 0), (0, 0, 1)):
                p = pts[:, 0] * w[0] + pts[:, 1] * w[1] + pts[:, 2] * w[2]
                splat(p[:, 0], p[:, 1], p[:, 2], fcol[sel])
            continue
        i, j = np.meshgrid(np.arange(mv + 1), np.arange(mv + 1), indexing="ij")
        keep = (i + j) <= mv
        a = (i[keep] / mv).astype(np.float32)
        b = (j[keep] / mv).astype(np.float32)
        c = 1 - a - b
        npts = len(a)
        step = max(1, int(4_000_000 // max(npts, 1)))
        for s0 in range(0, len(sel), step):
            ss = sel[s0:s0 + step]
            T = V[ss]
            p = (T[:, 0, None, :] * a[None, :, None] + T[:, 1, None, :] * b[None, :, None] +
                 T[:, 2, None, :] * c[None, :, None]).reshape(-1, 3)
            splat(p[:, 0], p[:, 1], p[:, 2], np.repeat(fcol[ss], npts, axis=0))

    alpha = np.where(np.isfinite(zbuf), 255, 0).astype(np.uint8)
    img = np.concatenate([cbuf, alpha[:, None]], 1).reshape(S, S, 4)
    im = Image.fromarray(img, "RGBA")
    return im.resize((size, size), Image.LANCZOS)
