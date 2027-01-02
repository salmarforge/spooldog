"""Read a 3MF project: its slicer and printer, its plates, its colours and the settings it changes.

Supports the Orca project format shared by OrcaSlicer, Snapmaker Orca, Bambu Studio, Creality Print, Anycubic Slicer
Next and QIDI Studio; prusa3mf rewrites a PrusaSlicer project to that first. Never modifies the file.
"""
import io
import json
import re
import zipfile
import zlib
import xml.etree.ElementTree as ET

import prusa3mf
from convert_settings import extract_changed_settings
from parts3mf import (
    COMPONENT, HEX_LUT, ITEM, MAX_META_BYTES, MAX_MODEL_BYTES, iter_objects, read_attrs, read_bounded, root_model,
)

DAMAGED = "This project could not be read. It may be damaged."

# What a cut-off or scrambled project makes the readers raise (ConvertError, a ValueError, is caught before these)
BROKEN = (ValueError, LookupError, EOFError, RuntimeError, zlib.error, zipfile.BadZipFile)

# Metadata keys on <object>/<part> in Metadata/model_settings.config that are structural, not print settings.
MODEL_SETTINGS_STRUCTURAL = frozenset({
    "name",
    "extruder",
    "source_file",
    "source_object_id",
    "source_volume_id",
    "source_offset_x",
    "source_offset_y",
    "source_offset_z",
    "matrix",
    "mesh_stat",
    "face_count",
    "locked",
    "printable",
    "assemble_item",
})
_HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{6})")
_NOZZLE_IN_NAME_RE = re.compile(r"(?:\b|\()(\d+(?:\.\d+)?)\s*(?:mm\s*)?nozzle\b", re.I)
_NOZZLE_STRIP_RE = re.compile(r"\s*\(?\s*\d+(?:\.\d+)?\s*(?:mm\s*)?nozzle\s*\)?", re.I)
_APP_META_RE = re.compile(rb'<(?:\w+:)?metadata\b[^>]*\bname="Application"[^>]*>([^<]*)</(?:\w+:)?metadata>', re.I)
PAINT_ATTR_RE = re.compile(rb'\b(paint_color|slic3rpe:mmu_segmentation)="([0-9A-Fa-f]+)"')


class ConvertError(ValueError):
    """Raised when a 3MF file cannot be read or converted."""


def norm_hex(value) -> str:
    m = _HEX_RE.match(str(value or "").strip())
    return ("#" + m.group(1).upper()) if m else ""


def parse_nozzle(cfg: dict, printer: str):
    raw = cfg.get("nozzle_diameter")
    if isinstance(raw, list) and raw:
        raw = raw[0]
    if raw not in (None, ""):
        try:
            val = float(raw)
            if 0.1 <= val <= 3.0:
                return round(val, 2)
        except (TypeError, ValueError):
            pass
    m = _NOZZLE_IN_NAME_RE.search(printer or "")
    if m:
        try:
            val = float(m.group(1))
            if 0.1 <= val <= 3.0:
                return round(val, 2)
        except ValueError:
            pass
    return None


def norm_printer(name: str) -> str:
    s = _NOZZLE_STRIP_RE.sub("", str(name or ""))
    return " ".join(s.lower().split())


def strip_nozzle(name: str) -> str:
    return " ".join(_NOZZLE_STRIP_RE.sub("", str(name or "")).split())


def parse_slot_int(val):
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def _detect_slicer(app_str: str, cfg: dict) -> str:
    raw = (app_str or "").strip()
    low = raw.lower()
    if "snapmaker" in low and "orca" in low:
        return "Snapmaker Orca"
    if "bambu" in low:
        return "Bambu Studio"
    if "orca" in low:
        return "OrcaSlicer"
    if "creality" in low:
        return "Creality Print"
    if "anycubic" in low:
        return "Anycubic Slicer Next"
    if "qidi" in low:
        return "QIDI Studio"
    if "prusa" in low:
        return "PrusaSlicer"
    if raw:
        return raw
    pid = str(cfg.get("printer_settings_id") or "").lower()
    if "snapmaker" in pid:
        return "Snapmaker Orca"
    if "bambu" in pid:
        return "Bambu Studio"
    if "creality" in pid:
        return "Creality Print"
    if "anycubic" in pid:
        return "Anycubic Slicer Next"
    if "qidi" in pid:
        return "QIDI Studio"
    return "OrcaSlicer" if cfg else "Unknown"


def _paint_slots(raw_hex: bytes) -> set[int]:
    """Return all non-zero 1-based filament slots present in an Orca/Bambu paint_color string."""
    lut = HEX_LUT
    i = len(raw_hex) - 1
    slots = set()
    while i >= 0:
        nib = lut[raw_hex[i]]
        i -= 1
        if nib < 0 or (nib & 3):
            continue
        st = nib >> 2
        if st == 3 and i >= 0:
            nib2 = lut[raw_hex[i]]
            i -= 1
            if nib2 < 0:
                continue
            st = nib2 + 3
        if st > 0:
            slots.add(st)
    return slots


FINISH_PATTERNS = (
    (re.compile(r"(?<![a-z])silk", re.I), "silk"),
    (re.compile(r"(?<![a-z])matte(?![a-z])", re.I), "matte"),
    (re.compile(r"(?<![a-z])glow", re.I), "glow"),
    (re.compile(r"(?<![a-z])marble(?![a-z])", re.I), "marble"),
    (re.compile(r"(?<![a-z])wood", re.I), "wood"),
    (re.compile(r"(?<![a-z])(?:sparkle|galaxy)(?![a-z])", re.I), "sparkle"),
    (re.compile(r"(?<![a-z])translucent(?![a-z])", re.I), "translucent"),
    (re.compile(r"(?<![a-z])metal(?:lic)?(?![a-z])", re.I), "metal"),
)


def extract_finish(*texts) -> str:
    """Return a canonical finish ('silk', 'matte', 'glow', 'marble', 'wood', 'sparkle',
    'translucent', 'metal') from filament preset names or types, else ''."""
    for text in texts:
        s = str(text or "").strip()
        if not s:
            continue
        for pat, name in FINISH_PATTERNS:
            if pat.search(s):
                return name
    return ""


def plate_number(plate, default: int) -> int:
    for md in plate.findall("metadata"):
        if md.get("key") == "plater_id" and md.get("value"):
            try:
                return int(md.get("value"))
            except ValueError:
                pass
    return default


def plate_instances(plate) -> list[tuple[str, int]]:
    """[(object id, instance number)] on one <plate> of model_settings.config."""
    out = []
    for inst in plate.findall("model_instance"):
        values = {md.get("key"): md.get("value") for md in inst.findall("metadata")}
        if values.get("object_id"):
            number = str(values.get("instance_id") or "0")
            out.append((values["object_id"], int(number) if number.isdigit() else 0))
    return out


def read_project(path: str, plates_wanted=None, require_orca: bool = False) -> dict:
    """Inspect an Orca-family or PrusaSlicer 3MF project without modifying the file.

    With `plates_wanted` (plate numbers), colours and object settings are those of these plates only.

    Returns:
      {
        "slicer": str,
        "printer": str,
        "nozzle": float | None,
        "plates": [{"n": int, "objects": [str, ...]}, ...],
        "plate_items": [{"n": int, "name": str, "items": [(object id, instance), ...]}, ...],
        "colours": [{"slot": int, "hex": str, "material": str, "objects": [str, ...]}, ...],
        "settings": {key: value, ...},
      }
    """
    try:
        zf = zipfile.ZipFile(path, "r")
        if prusa3mf.is_prusa(zf.namelist()):
            zf.close()
            translated = io.BytesIO()
            extra = prusa3mf.translate(path, translated)
            project = read_project(translated, plates_wanted)
            project.update(slicer="PrusaSlicer", printer=extra["printer"])
            return project
    except prusa3mf.PrusaError as e:
        raise ConvertError(str(e)) from e
    except (OSError, zipfile.BadZipFile) as e:
        raise ConvertError(f"Could not open 3MF project: {e}") from e

    with zf:
        names = zf.namelist()
        model_files = [n for n in names if n.lower().endswith(".model")]
        if not model_files:
            raise ConvertError("3MF archive has no .model file.")
        model_root = root_model(model_files)

        cfg = {}
        has_project_cfg = "Metadata/project_settings.config" in names
        if has_project_cfg:
            try:
                cfg = json.loads(read_bounded(zf, "Metadata/project_settings.config", MAX_META_BYTES, ConvertError))
            except Exception as e:
                raise ConvertError(DAMAGED) from e
            if not isinstance(cfg, dict):
                raise ConvertError("project_settings.config is not a valid Orca project config.")
        if require_orca and (not has_project_cfg or not cfg):
            raise ConvertError("This file is not an Orca-family or PrusaSlicer project.")

        # Scan .model files for Application metadata, build items, components and painted triangles.
        app_str = ""
        root_item_ids = []
        obj_paint = {}   # (model_file, oid) -> set[int]
        obj_comps = {}   # (model_file, oid) -> list[(target_file, target_oid)]
        budget = MAX_MODEL_BYTES
        for mf in model_files:
            raw = read_bounded(zf, mf, budget, ConvertError)
            budget = max(0, budget - len(raw))
            if mf == model_root:
                m_app = _APP_META_RE.search(raw[:16384])
                if m_app:
                    app_str = m_app.group(1).decode("utf-8", "replace").strip()
                for im in ITEM.finditer(raw):
                    oid = read_attrs(im.group(1)).get("objectid")
                    if oid:
                        root_item_ids.append(oid)
            for a_raw, body in iter_objects(raw):
                oid = read_attrs(a_raw).get("id")
                if not oid:
                    continue
                p_slots = set()
                if b"paint_color" in body or b"mmu_segmentation" in body:
                    seen_hex = set()
                    for pm in PAINT_ATTR_RE.finditer(body):
                        hx = pm.group(2)
                        if hx not in seen_hex:
                            seen_hex.add(hx)
                            p_slots |= _paint_slots(hx)
                obj_paint[(mf, oid)] = p_slots
                comps = []
                for cm in COMPONENT.finditer(body):
                    ca = read_attrs(cm.group(1))
                    cf = (ca.get("path") or mf).lstrip("/")
                    cid = ca.get("objectid")
                    if cid:
                        comps.append((cf, cid))
                obj_comps[(mf, oid)] = comps

        def collect_paint(mf: str, oid: str, depth: int = 0) -> set[int]:
            if depth > 8:
                return set()
            slots = set(obj_paint.get((mf, oid), ()))
            for cf, cid in obj_comps.get((mf, oid), ()):
                slots |= collect_paint(cf, cid, depth + 1)
            return slots

        # Read Metadata/model_settings.config for object names, extruders, per-object settings and plates.
        obj_names = {}        # oid -> display name
        obj_extruders = {}    # oid -> set[int]
        obj_settings = []     # list[(obj_name, key, value)]
        plates, plate_items = [], []
        if "Metadata/model_settings.config" in names:
            try:
                ms = ET.fromstring(read_bounded(zf, "Metadata/model_settings.config", MAX_META_BYTES, ConvertError))
            except ET.ParseError as e:
                raise ConvertError(DAMAGED) from e
            for ob in ms.findall("object"):
                oid = ob.get("id")
                if not oid:
                    continue
                name = ""
                exts = set()
                pending_settings = []
                for md in ob.findall("metadata"):
                    k, v = md.get("key"), md.get("value")
                    if k == "name" and v:
                        name = v.strip()
                    elif k == "extruder" and v:
                        try:
                            e = int(v)
                            if e > 0:
                                exts.add(e)
                        except ValueError:
                            pass
                    elif k and k not in MODEL_SETTINGS_STRUCTURAL and v is not None:
                        pending_settings.append((k, v))
                for part in ob.findall("part"):
                    for md in part.findall("metadata"):
                        k, v = md.get("key"), md.get("value")
                        if k == "extruder" and v:
                            try:
                                e = int(v)
                                if e > 0:
                                    exts.add(e)
                            except ValueError:
                                pass
                        elif k and k not in MODEL_SETTINGS_STRUCTURAL and v is not None:
                            pending_settings.append((k, v))
                oname = name or f"Object {oid}"
                obj_names[oid] = oname
                obj_extruders[oid] = exts
                for k, v in pending_settings:
                    obj_settings.append((oname, k, v))
            for idx, pl in enumerate(ms.findall("plate"), 1):
                p_objs = []
                for inst_oid, _ in plate_instances(pl):
                    oname = obj_names.get(inst_oid, f"Object {inst_oid}")
                    if oname not in p_objs:
                        p_objs.append(oname)
                plates.append({"n": plate_number(pl, idx), "objects": p_objs})
                name = next((md.get("value") for md in pl.findall("metadata") if md.get("key") == "plater_name"), "")
                plate_items.append({"n": plate_number(pl, idx), "name": (name or "").strip()[:200],
                                    "items": plate_instances(pl)})
            plates.sort(key=lambda p: p["n"])
            plate_items.sort(key=lambda p: p["n"])

        all_oids = list(obj_names.keys()) or list(dict.fromkeys(root_item_ids))
        for oid in all_oids:
            obj_names.setdefault(oid, f"Object {oid}")
        if not plates:
            plates = [{"n": 1, "objects": [obj_names[oid] for oid in all_oids]}]
        if plates_wanted and "Metadata/model_settings.config" in names:
            on_wanted = set()
            for idx, pl in enumerate(ms.findall("plate"), 1):
                if plate_number(pl, idx) in plates_wanted:
                    on_wanted |= {i for i, _ in plate_instances(pl)}
            if on_wanted:
                all_oids = [oid for oid in all_oids if oid in on_wanted]
                kept_names = {obj_names[oid] for oid in all_oids}
                obj_settings = [o for o in obj_settings if o[0] in kept_names]

        # Combine object/part extruders and painted slots per object.
        slot_objects = {}  # slot -> list[object_name]
        max_used_slot = 0
        for oid in all_oids:
            used = set(obj_extruders.get(oid, ())) | collect_paint(model_root, oid)
            if not used:
                used = {1}
            oname = obj_names[oid]
            for s in sorted(used):
                if s > max_used_slot:
                    max_used_slot = s
                lst = slot_objects.setdefault(s, [])
                if oname not in lst:
                    lst.append(oname)

        fil_colors = cfg.get("filament_colour") or cfg.get("filament_multi_colors") or []
        fil_types = cfg.get("filament_type") or []
        if isinstance(fil_types, str):
            fil_types = [fil_types]
        fil_ids = cfg.get("filament_settings_id") or []
        if isinstance(fil_ids, str):
            fil_ids = [fil_ids]
        n_slots = max(len(fil_colors), len(fil_types), max_used_slot)
        colours = []
        for s in range(1, n_slots + 1):
            hx = norm_hex(fil_colors[s - 1]) if s <= len(fil_colors) else ""
            mat = str(fil_types[s - 1]).strip() if s <= len(fil_types) and fil_types[s - 1] else "PLA"
            fid = str(fil_ids[s - 1]).strip() if s <= len(fil_ids) and fil_ids[s - 1] else ""
            finish = extract_finish(fid, mat)
            objs = slot_objects.get(s, [])
            colours.append({
                "slot": s,
                "hex": hx,
                "material": mat,
                "finish": finish,
                "used": bool(objs),
                "objects": objs,
            })

        slicer = _detect_slicer(app_str, cfg)
        printer = str(cfg.get("printer_settings_id") or cfg.get("printer_model") or "").strip()
        settings_map, machine_keys = extract_changed_settings(cfg)
        return {
            "slicer": slicer,
            "printer": printer,
            "nozzle": parse_nozzle(cfg, printer),
            "plates": plates,
            "plate_items": plate_items,
            "colours": colours,
            "settings": settings_map,
            "machine_keys": machine_keys,
            "object_settings": obj_settings,
        }
