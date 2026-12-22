"""Rewrite a PrusaSlicer 3MF project as an Orca-layout project, which convert3mf then treats like any other.

PrusaSlicer keeps one mesh per object with its parts and modifiers as triangle ranges, lays several beds out
side by side in one coordinate space, and records its whole configuration as "; key = value" lines.
"""
import json
import math
import re
import zipfile
import xml.etree.ElementTree as ET

import numpy as np

CONFIG = "Metadata/Slic3r_PE.config"
MODEL_CONFIG = "Metadata/Slic3r_PE_model.config"
PLATE_GAP = 0.2  # Orca leaves a fifth of the bed between plates
_MAX_META = 16 * 1024 * 1024
_MAX_MODEL = 400 * 1024 * 1024
_CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"

_OBJ_RE = re.compile(rb"<(?:\w+:)?object\b([^>]*?)(?:/>|>(.*?)</(?:\w+:)?object>)", re.S)
_COMP_RE = re.compile(rb"<(?:\w+:)?component\b([^>]*?)/?>")
_ITEM_RE = re.compile(rb"<(?:\w+:)?item\b([^>]*?)/?>")
_VERT_RE = re.compile(rb"<(?:\w+:)?vertex\b([^>]*?)/?>")
_TRI_RE = re.compile(rb"<(?:\w+:)?triangle\b([^>]*?)/?>")
_ATTR_RE = re.compile(rb'([\w:.-]+)\s*=\s*"([^"]*)"')
_HEX_RE = re.compile(r"[0-9A-Fa-f]+\Z")

# PrusaSlicer triangle painting -> Orca's name for it (same encoding).
_PAINT = {"mmu_segmentation": "paint_color", "custom_supports": "paint_supports", "custom_seam": "paint_seam"}

_SUBTYPES = {
    "modelpart": "normal_part",
    "parametermodifier": "modifier_part",
    "negativevolume": "negative_part",
    "supportblocker": "support_blocker",
    "supportenforcer": "support_enforcer",
}

_PATTERNS = {"rectilinear": "zig-zag", "stars": "tri-hexagon"}
_SAME_PATTERNS = {"alignedrectilinear", "grid", "triangles", "cubic", "line", "concentric", "honeycomb", "3dhoneycomb",
                  "gyroid", "hilbertcurve", "archimedeanchords", "octagramspiral", "adaptivecubic", "supportcubic",
                  "lightning"}

# PrusaSlicer key -> Orca key, for settings whose value means the same in both.
_PLAIN_KEYS = {
    "perimeters": "wall_loops",
    "fill_density": "sparse_infill_density",
    "top_solid_layers": "top_shell_layers",
    "bottom_solid_layers": "bottom_shell_layers",
    "support_material": "enable_support",
    "spiral_vase": "spiral_mode",
    "layer_height": "layer_height",
    "first_layer_height": "initial_layer_print_height",
    "elefant_foot_compensation": "elefant_foot_compensation",
    "xy_size_compensation": "xy_contour_compensation",
}
_SUPPORT_KEYS = ("support_material_auto", "support_material_style")
_BRIM_KEYS = ("brim_type", "brim_width")
_BRIMS = ("no_brim", "outer_only", "inner_only", "outer_and_inner")
_VOLUME_META = {"name", "volume_type", "matrix", "extruder", "modifier", "source_file", "source_object_id",
                "source_volume_id", "source_offset_x", "source_offset_y", "source_offset_z", "source_in_inches",
                "source_in_meters"}

_EXTRA_FILES = (
    ("layer_config_ranges", "Settings for a range of heights"),
    ("layer_heights_profile", "Variable layer heights"),
    ("custom_gcode_per_print_z", "Colour changes and pauses at a set height"),
    ("sla_support_points", "Hand-placed support points"),
)


class PrusaError(ValueError):
    pass


def is_prusa(names) -> bool:
    return "Metadata/project_settings.config" not in names and (CONFIG in names or MODEL_CONFIG in names)


def _read(zf, name, limit):
    if zf.getinfo(name).file_size > limit:
        raise PrusaError(f"{name} is too large to read safely.")
    with zf.open(name) as f:
        buf = f.read(limit + 1)
    if len(buf) > limit:
        raise PrusaError(f"{name} is too large to read safely.")
    return buf


def _attrs(raw):
    return {k.decode("utf-8", "replace").split(":")[-1]: v.decode("utf-8", "replace") for k, v in _ATTR_RE.findall(raw)}


def parse_config(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        key, sep, value = line.lstrip("; \t").partition(" = ")
        if sep and re.fullmatch(r"\w+", key):
            out[key] = value.strip()
    return out


def _strings(value: str) -> list:
    """PrusaSlicer's ';' list, where an entry with spaces is quoted."""
    if not value:
        return []
    return [(q or p).strip() for q, p in re.findall(r'(?:^|;)(?:"((?:[^"\\]|\\.)*)"|([^;]*))', value)]


def bed_box(points) -> tuple | None:
    """(min x, min y, width, depth) of a bed given as "XxY" points."""
    try:
        xy = [tuple(float(v) for v in str(p).split("x")) for p in points]
        xs, ys = [p[0] for p in xy], [p[1] for p in xy]
        box = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    except (ValueError, IndexError):
        return None
    return box if box[2] > 0 and box[3] > 0 else None


def plate_origin(k: int, count: int, bed: tuple) -> tuple:
    """Where Orca puts the k-th (from 0) of `count` plates."""
    cols = max(1, math.ceil(math.sqrt(count)))
    return (k % cols) * bed[2] * (1 + PLATE_GAP), -(k // cols) * bed[3] * (1 + PLATE_GAP)


def map_setting(key: str, value: str) -> dict | None:
    """The Orca settings that say the same as one PrusaSlicer setting, or None when there is no counterpart."""
    value = str(value).strip()
    if key in _PLAIN_KEYS:
        if value.endswith("%") and key != "fill_density":
            return None
        return {_PLAIN_KEYS[key]: value}
    if key == "fill_pattern":
        pattern = _PATTERNS.get(value) or (value if value in _SAME_PATTERNS else None)
        return {"sparse_infill_pattern": pattern} if pattern else None
    if key == "seam_position":
        seam = {"nearest": "nearest", "aligned": "aligned", "rear": "back", "random": "random"}.get(value)
        return {"seam_position": seam} if seam else None
    if key == "ironing":
        return {"ironing_type": "top" if value == "1" else "no ironing"}
    if key == "fuzzy_skin":
        return {"fuzzy_skin": value} if value in ("none", "external", "all") else None
    if key == "support_material_threshold":
        return {"support_threshold_angle": value} if value not in ("", "0") else None
    return None


def map_settings(own: dict, project: dict) -> tuple:
    """(the Orca settings for `own`, the keys of `own` with no counterpart). Support type and brim each need two
    keys, so `project` supplies the one that `own` does not set."""
    out, unknown = {}, []
    for key, value in own.items():
        if key in _SUPPORT_KEYS or key in _BRIM_KEYS:
            continue
        mapped = map_setting(key, value)
        if mapped is None:
            unknown.append(key)
        else:
            out.update(mapped)
    both = {**project, **own}
    if any(k in own for k in _SUPPORT_KEYS):
        style = both.get("support_material_style") or "grid"
        if style in ("grid", "snug", "organic"):
            manual = both.get("support_material_auto") == "0"
            out["support_type"] = ("tree" if style == "organic" else "normal") + ("(manual)" if manual else "(auto)")
        else:
            unknown += [k for k in _SUPPORT_KEYS if k in own]
    if any(k in own for k in _BRIM_KEYS):
        kind = both.get("brim_type") or "outer_only"
        try:
            width = float(both.get("brim_width") or "nan")
        except ValueError:
            width = math.nan
        if kind in _BRIMS:
            out["brim_type"] = "no_brim" if width <= 0 else kind
            if "brim_width" in own:
                out["brim_width"] = own["brim_width"]
        else:
            unknown += [k for k in _BRIM_KEYS if k in own]
    return out, unknown


def _matrix(text):
    m = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
    if text:
        try:
            vals = [float(v) for v in text.split()]
        except ValueError:
            vals = []
        if len(vals) == 12 and all(map(math.isfinite, vals)):
            m = vals
    out = np.eye(4)
    out[:3, :3] = np.array(m[:9], dtype=float).reshape(3, 3)
    out[3, :3] = m[9:]
    return out


def _transform_text(m) -> str:
    return " ".join(f"{v:.9g}" for v in list(m[:3, :3].ravel()) + list(m[3, :3]))


def _mesh(body: bytes):
    """(vertices as an (n, 3) array, their text, triangles as [(v1, v2, v3, paint attribute text)])."""
    verts, texts, tris = [], [], []
    for m in _VERT_RE.finditer(body):
        a = _attrs(m.group(1))
        try:
            xyz = (float(a["x"]), float(a["y"]), float(a["z"]))
        except (KeyError, ValueError):
            raise PrusaError("The project has a broken vertex.")
        if not all(map(math.isfinite, xyz)):
            raise PrusaError("The project has a broken vertex.")
        verts.append(xyz)
        texts.append('<vertex x="%.9g" y="%.9g" z="%.9g"/>' % xyz)
    n = len(verts)
    for m in _TRI_RE.finditer(body):
        a = _attrs(m.group(1))
        try:
            v = (int(a["v1"]), int(a["v2"]), int(a["v3"]))
        except (KeyError, ValueError):
            raise PrusaError("The project has a broken triangle.")
        if min(v) < 0 or max(v) >= n:
            raise PrusaError("A triangle points past the vertex list.")
        paint = "".join(f' {orca}="{a[ours]}"' for ours, orca in _PAINT.items() if _HEX_RE.match(a.get(ours, "")))
        tris.append((*v, paint))
    return np.array(verts, dtype=float).reshape(-1, 3), texts, tris


def _mesh_xml(oid, texts, tris) -> str:
    used = sorted({i for t in tris for i in t[:3]})
    new = {old: i for i, old in enumerate(used)}
    out = [f'  <object id="{oid}" type="model"><mesh><vertices>']
    out.extend(texts[i] for i in used)
    out.append("</vertices><triangles>")
    out.extend(f'<triangle v1="{new[a]}" v2="{new[b]}" v3="{new[c]}"{p}/>' for a, b, c, p in tris)
    out.append("</triangles></mesh></object>\n")
    return "".join(out)


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _object_config(zf, names) -> dict:
    """{object id: ({key: value}, [(first triangle, last triangle, {key: value})])}."""
    if MODEL_CONFIG not in names:
        return {}
    try:
        root = ET.fromstring(_read(zf, MODEL_CONFIG, _MAX_META))
    except ET.ParseError as e:
        raise PrusaError(f"Could not read the object list: {e}")
    out = {}
    for ob in root.findall("object"):
        meta = {m.get("key"): m.get("value", "") for m in ob.findall("metadata") if m.get("key")}
        volumes = [(_int(v.get("firstid"), -1), _int(v.get("lastid"), -1),
                    {m.get("key"): m.get("value", "") for m in v.findall("metadata") if m.get("key")})
                   for v in ob.findall("volume")]
        out[ob.get("id")] = (meta, volumes)
    return out


def _find_beds(boxes: list, bed: tuple) -> tuple:
    """(the bed (column, row) each footprint stands on, the gap between beds in mm per axis, whether a spacing
    PrusaSlicer is known to use puts every footprint on a bed). The file records only positions."""
    x0, y0, w, d = bed

    def cells(gx, gy):
        out, inside = [], 0
        for lo_x, lo_y, hi_x, hi_y in boxes:
            i = round(((lo_x + hi_x) / 2 - x0 - w / 2) / (w + gx))
            j = round(((lo_y + hi_y) / 2 - y0 - d / 2) / (d + gy))
            out.append((i, j))
            left, front = x0 + i * (w + gx), y0 + j * (d + gy)
            inside += lo_x >= left - 1 and hi_x <= left + w + 1 and lo_y >= front - 1 and hi_y <= front + d + 1
        return inside, out

    now = min(100.0, 0.3 * math.hypot(w, d))
    known = [(now, now), (0.2 * w, 0.2 * d)]
    # max() keeps the first of equals, so the known spacings win a tie.
    tried = [(cells(*gap), gap) for gap in known + [(g, g) for g in range(0, int(max(w, d)) + 1)]]
    (_, found), gap = max(tried, key=lambda t: t[0][0])
    return found, gap, any(t[0][0] == len(boxes) for t in tried[:len(known)])


def translate(path: str, out, dest_bed: tuple = None) -> dict:
    """Write the PrusaSlicer project at `path` to `out` as an Orca-layout 3MF, laid out for `dest_bed`
    (the source bed when None). Returns {"printer", "notes": [(plain words, object name)], "skipped": [...]}."""
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        cfg = parse_config(_read(zf, CONFIG, _MAX_META).decode("utf-8", "replace")) if CONFIG in names else {}
        model_name = next((n for n in names if n.lower() == "3d/3dmodel.model"), None)
        if model_name is None:
            raise PrusaError("3MF archive has no model file.")
        raw = _read(zf, model_name, _MAX_MODEL)
        objects_cfg = _object_config(zf, names)

    notes = [(label, "") for stem, label in _EXTRA_FILES if any(stem in n.lower() for n in names)]

    bodies, links = {}, {}
    for m in _OBJ_RE.finditer(raw):
        oid, body = _attrs(m.group(1)).get("id"), m.group(2) or b""
        comp = _COMP_RE.search(body)
        if comp:
            a = _attrs(comp.group(1))
            links[oid] = (a.get("objectid"), _matrix(a.get("transform")))
        else:
            bodies[oid] = body

    items = []  # (mesh object id, matrix, printable)
    for m in _ITEM_RE.finditer(raw):
        a = _attrs(m.group(1))
        oid, mat = a.get("objectid"), _matrix(a.get("transform"))
        for _ in range(8):
            if oid not in links:
                break
            oid, inner = links[oid]
            mat = inner @ mat
        if oid in bodies:
            items.append((oid, mat, a.get("printable", "1") != "0"))
    if not items:
        raise PrusaError("The project has nothing on its bed.")

    meshes = {oid: _mesh(bodies[oid]) for oid in dict.fromkeys(i[0] for i in items)}
    del raw, bodies

    source_bed = bed_box(cfg.get("bed_shape", "").split(",")) or (0.0, 0.0, 250.0, 210.0)
    target_bed = dest_bed or source_bed

    boxes = []
    for oid, mat, _ in items:
        verts, _, tris = meshes[oid]
        # A modifier may reach far past the model, so only the model parts say where an object stands.
        volumes = objects_cfg.get(oid, ({}, []))[1]
        solid = [t[:3] for first, last, meta in volumes if _subtype(meta) == "normal_part"
                 for t in tris[max(first, 0):last + 1]] or [t[:3] for t in tris]
        if not solid:
            raise PrusaError("The project has an object with no faces.")
        at = verts[np.unique(np.array(solid))] @ mat[:3, :3] + mat[3, :3]
        lo, hi = at.min(axis=0), at.max(axis=0)
        boxes.append((lo[0], lo[1], hi[0], hi[1]))

    cells, (gap_x, gap_y), sure = _find_beds(boxes, source_bed)
    if not sure:
        notes.append(("Which bed each thing stands on is a guess here: check the places on the beds", ""))
    # Bed 1 first, then outwards ring by ring, as they were added.
    order = sorted(set(cells), key=lambda c: (max(abs(c[0]), abs(c[1])), abs(c[1]), -c[1], c[0]))

    resources, build, plates = [], [], [[] for _ in order]
    settings_root = ET.Element("config")
    next_id = 1
    parents = {}
    instance_count = {}
    object_skipped = []

    for oid, (verts, texts, tris) in meshes.items():
        meta, volumes = objects_cfg.get(oid, ({}, []))
        name = meta.get("name", "").strip() or f"Object {len(parents) + 1}"
        volumes = [v for v in volumes if 0 <= v[0] <= v[1] < len(tris)] or [(0, len(tris) - 1, {})]
        own = _int(meta.get("extruder")) or 1
        parts = []
        for first, last, vmeta in volumes:
            parts.append((next_id, vmeta, _subtype(vmeta)))
            resources.append(_mesh_xml(next_id, texts, tris[first:last + 1]))
            next_id += 1
        parent = next_id
        next_id += 1
        parents[oid] = (parent, name)
        resources.append(f'  <object id="{parent}" type="model"><components>'
                         + "".join(f'<component objectid="{pid}"/>' for pid, _, _ in parts)
                         + "</components></object>\n")

        ob = ET.SubElement(settings_root, "object", id=str(parent))
        solid = [_int(v.get("extruder")) or own for _, v, kind in parts if kind == "normal_part"]
        _md(ob, "name", name)
        _md(ob, "extruder", solid[0] if solid else own)
        _write_settings(ob, meta, cfg, name, object_skipped)
        for number, (pid, vmeta, kind) in enumerate(parts, 1):
            part = ET.SubElement(ob, "part", id=str(pid), subtype=kind)
            _md(part, "name", vmeta.get("name", "").strip() or f"{name} {number}")
            extruder = _int(vmeta.get("extruder")) or (own if kind == "normal_part" else 0)
            if extruder:
                _md(part, "extruder", extruder)
            _write_settings(part, vmeta, {**cfg, **meta}, name, object_skipped)

    for (oid, mat, printable), box, (i, j) in zip(items, boxes, cells):
        parent, name = parents[oid]
        plate = order.index((i, j))
        bed_x = source_bed[0] + i * (source_bed[2] + gap_x)
        bed_y = source_bed[1] + j * (source_bed[3] + gap_y)
        # Keep each thing as far from the middle of the bed as it was.
        dx = target_bed[0] + target_bed[2] / 2 - (bed_x + source_bed[2] / 2)
        dy = target_bed[1] + target_bed[3] / 2 - (bed_y + source_bed[3] / 2)
        if (box[0] + dx < target_bed[0] - 0.5 or box[2] + dx > target_bed[0] + target_bed[2] + 0.5
                or box[1] + dy < target_bed[1] - 0.5 or box[3] + dy > target_bed[1] + target_bed[3] + 0.5):
            notes.append((f"{name} reaches past the edge of the bed: arrange it in the slicer", ""))
        ox, oy = plate_origin(plate, len(order), target_bed)
        placed = mat.copy()
        placed[3, 0] += dx + ox
        placed[3, 1] += dy + oy
        instance = instance_count.get(parent, 0)
        instance_count[parent] = instance + 1
        build.append(f'  <item objectid="{parent}" transform="{_transform_text(placed)}" '
                     f'printable="{1 if printable else 0}"/>\n')
        plates[plate].append((parent, instance))

    for number, members in enumerate(plates, 1):
        pl = ET.SubElement(settings_root, "plate")
        _md(pl, "plater_id", number)
        for parent, instance in members:
            mi = ET.SubElement(pl, "model_instance")
            _md(mi, "object_id", parent)
            _md(mi, "instance_id", instance)

    project, general_notes = _project_settings(cfg, target_bed)
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             f'<model unit="millimeter" xml:lang="en-US" xmlns="{_CORE_NS}">\n'
             '  <metadata name="Application">BambuStudio-01.09.00.00</metadata>\n'
             '  <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
             '  <resources>\n' + "".join(resources) + '  </resources>\n  <build>\n' + "".join(build)
             + '  </build>\n</model>\n')
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?>\n'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                   '<Default Extension="config" ContentType="text/xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?>\n'
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
                   'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config",
                   b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(settings_root, encoding="utf-8"))
        z.writestr("Metadata/project_settings.config", json.dumps(project))
    return {
        "printer": cfg.get("printer_settings_id") or cfg.get("printer_model", ""),
        "notes": list(dict.fromkeys(notes + general_notes)),
        "skipped": object_skipped,
    }


def _subtype(meta: dict) -> str:
    if meta.get("modifier") == "1":
        return "modifier_part"
    return _SUBTYPES.get(meta.get("volume_type", "").lower(), "normal_part")


def _md(parent, key, value):
    ET.SubElement(parent, "metadata", key=key, value=str(value))


def _write_settings(el, meta: dict, inherited: dict, name: str, skipped: list):
    own = {k: v for k, v in meta.items() if k not in _VOLUME_META}
    mapped, unknown = map_settings(own, inherited)
    skipped.extend((name, k, own[k]) for k in unknown)
    for k, v in mapped.items():
        _md(el, k, v)


def _project_settings(cfg: dict, bed: tuple):
    types = _strings(cfg.get("filament_type", ""))
    colours = _strings(cfg.get("filament_colour", ""))
    shown = _strings(cfg.get("extruder_colour", ""))
    count = max(len(types), len(colours), 1)
    # PrusaSlicer shows the extruder's own colour when one is set, else the filament's.
    colours = [(shown[i] if i < len(shown) and shown[i] else colours[i] if i < len(colours) else "")
               for i in range(count)]
    project = {
        "printer_settings_id": cfg.get("printer_settings_id", ""),
        "printer_model": cfg.get("printer_model", ""),
        "nozzle_diameter": [v for v in cfg.get("nozzle_diameter", "").split(",") if v][:1],
        "printable_area": [f"{x:g}x{y:g}" for x, y in (
            (bed[0], bed[1]), (bed[0] + bed[2], bed[1]), (bed[0] + bed[2], bed[1] + bed[3]), (bed[0], bed[1] + bed[3]))],
        "filament_colour": colours,
        "filament_type": types,
        "filament_settings_id": _strings(cfg.get("filament_settings_id", "")),
    }
    changed, _ = map_settings(cfg, {})
    project.update(changed)
    project["different_settings_to_system"] = [";".join(changed)]
    notes = []
    if cfg:
        notes.append(("Speeds, temperatures, retraction and printer G-code: yours come from your own profiles", ""))
        notes.append(("PrusaSlicer's other settings, which have no certain counterpart", ""))
    else:
        notes.append(("The project records no print settings or colours", ""))
    return project, notes
