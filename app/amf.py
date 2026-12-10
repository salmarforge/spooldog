"""AMF reader (Additive Manufacturing File, ISO/ASTM 52915): plain XML or the same XML inside a zip.

read_amf(data) -> (tris float32 (n,3,3), slots uint8 (n,) or None, palette ['#RRGGBB', ...]), the shape
meshio.read_mesh gives for 3MF. Each distinct colour (volume colour, else its material's, else its object's) or
slicer extruder number becomes one slot. Constellation instances are placed with their offsets and z turn.
"""
import io
import math
import zipfile
import xml.etree.ElementTree as ET

import numpy as np

UNITS = {"millimeter": 1.0, "millimetre": 1.0, "inch": 25.4, "feet": 304.8, "foot": 304.8,
         "meter": 1000.0, "metre": 1000.0, "micron": 0.001, "micrometer": 0.001}
STAND_IN = ["#C9A23A", "#B5231D", "#2B2B2E", "#F0F0EA", "#3A6EA5", "#6B7A3A", "#F28C28", "#8E9093"]
MAX_XML = 200 * 1024 * 1024
MAX_FACES = 8_000_000


class AmfError(Exception):
    pass


class AmfTooLarge(AmfError):
    pass


def _xml_bytes(data):
    if data[:2] == b"PK":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise AmfError("broken zipped AMF")
        names = [i for i in z.infolist() if not i.is_dir()]
        if not names:
            raise AmfError("empty zipped AMF")
        info = next((i for i in names if i.filename.lower().endswith(".amf")), names[0])
        if info.file_size > MAX_XML:
            raise AmfTooLarge("This AMF file expands too large to open safely in the viewer.")
        with z.open(info) as f:
            raw = f.read(MAX_XML + 1)
        if len(raw) > MAX_XML:
            raise AmfTooLarge("This AMF file expands too large to open safely in the viewer.")
        return raw
    if len(data) > MAX_XML:
        raise AmfTooLarge("This AMF file is too large to open safely in the viewer.")
    return data


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _kids(el, name):
    return [c for c in el if _local(c.tag) == name]


def _kid(el, name):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _num(el, name, default=0.0):
    c = _kid(el, name) if el is not None else None
    try:
        return float(c.text) if c is not None and c.text else default
    except ValueError:
        return default


def _color(el):
    """'#RRGGBB' from an element's <color><r/><g/><b/></color> (0..1), or None."""
    c = _kid(el, "color")
    if c is None:
        return None
    rgb = [max(0.0, min(1.0, _num(c, k, 0.0))) for k in ("r", "g", "b")]
    return "#" + "".join(f"{round(v * 255):02X}" for v in rgb)


def _extruder(el):
    for m in _kids(el, "metadata"):
        if (m.get("type") or "").lower() in ("slic3r.extruder", "extruder") and (m.text or "").strip().isdigit():
            return int(m.text.strip())
    return None


def read_amf(data: bytes):
    try:
        root = ET.fromstring(_xml_bytes(data))
    except ET.ParseError as e:
        raise AmfError(f"not an AMF ({e})")
    if _local(root.tag) != "amf":
        raise AmfError("not an AMF")
    unit = UNITS.get((root.get("unit") or "millimeter").lower(), 1.0)

    materials = {}      # id -> (colour or None, extruder or None)
    for m in _kids(root, "material"):
        materials[m.get("id")] = (_color(m), _extruder(m))

    objects = {}        # id -> (verts, [(faces, slot key)])
    for ob in _kids(root, "object"):
        mesh = _kid(ob, "mesh")
        if mesh is None:
            continue
        vs = _kid(mesh, "vertices")
        if vs is None:
            continue
        verts = []
        for v in _kids(vs, "vertex"):
            c = _kid(v, "coordinates")
            verts.append((_num(c, "x"), _num(c, "y"), _num(c, "z")))
        verts = np.array(verts, dtype=np.float64).reshape(-1, 3) * unit
        ocol, oext = _color(ob), _extruder(ob)
        parts = []
        for vol in _kids(mesh, "volume"):
            f = []
            for t in _kids(vol, "triangle"):
                try:
                    f.append((int(_kid(t, "v1").text), int(_kid(t, "v2").text), int(_kid(t, "v3").text)))
                except (AttributeError, TypeError, ValueError):
                    continue
            if not f:
                continue
            f = np.array(f, dtype=np.int64)
            if f.max() >= len(verts) or f.min() < 0:
                raise AmfError("triangle points at a missing vertex")
            mcol, mext = materials.get(vol.get("materialid"), (None, None))
            col = _color(vol) or mcol or ocol
            ext = _extruder(vol) or mext or oext
            key = ("c", col) if col else (("e", ext) if ext else None)
            parts.append((f, key))
        if parts:
            objects[ob.get("id")] = (verts, parts)
    if not objects:
        raise AmfError("AMF has no triangles")

    placed = []         # (object id, 4x4 row-vector matrix)
    for cons in _kids(root, "constellation"):
        for inst in _kids(cons, "instance"):
            oid = inst.get("objectid")
            if oid not in objects:
                continue
            a = math.radians(_num(inst, "rz"))
            m = np.eye(4)
            m[0, 0], m[0, 1], m[1, 0], m[1, 1] = math.cos(a), math.sin(a), -math.sin(a), math.cos(a)
            m[3, :3] = [_num(inst, "deltax") * unit, _num(inst, "deltay") * unit, _num(inst, "deltaz") * unit]
            placed.append((oid, m))
    if not placed:
        placed = [(oid, np.eye(4)) for oid in objects]

    out_t, out_k = [], []
    emitted = 0
    for oid, m in placed:
        verts, parts = objects[oid]
        vh = (verts @ m[:3, :3] + m[3, :3]).astype(np.float32)
        for f, key in parts:
            emitted += len(f)
            if emitted > MAX_FACES:
                raise AmfTooLarge("This model has too many faces to open safely in the viewer.")
            out_t.append(vh[f])
            out_k.append((len(f), key))
    tris = np.concatenate(out_t)

    keys = []
    for _, k in out_k:
        if k is not None and k not in keys:
            keys.append(k)
    if len(keys) < 2:
        return tris, None, []
    # extruder numbers keep their order so the same number means the same filament; colours follow
    keys.sort(key=lambda k: (k[0] != "e", k[1] if k[0] == "e" else 0))
    palette = []
    for i, k in enumerate(keys):
        palette.append(k[1] if k[0] == "c" else STAND_IN[i % len(STAND_IN)])
    slot = {k: i + 1 for i, k in enumerate(keys)}
    slots = np.concatenate([np.full(n, slot.get(k, 0), dtype=np.uint8) for n, k in out_k])
    if len(palette) > 255:
        raise AmfError("too many colours")
    return tris, slots, palette
