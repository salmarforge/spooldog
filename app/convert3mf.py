"""Read Orca-family and PrusaSlicer 3MF projects and write converted copies for another printer/profile.

Supports the Orca project format shared by OrcaSlicer, Snapmaker Orca, Bambu Studio,
Creality Print, Anycubic Slicer Next and QIDI Studio. Pure standard-library I/O (zipfile,
xml.etree.ElementTree, json) plus Spooldog's own `profiles` and `spoolmatch` modules.
Never modifies the original 3MF file and never overwrites an existing file.
"""
import copy
import errno
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
import zlib
import xml.etree.ElementTree as ET

import profiles
import prusa3mf
import spoolmatch
from names import clip_name

DAMAGED = "This project could not be read. It may be damaged."
# What a cut-off or scrambled project makes the readers raise (ConvertError, a ValueError, is caught before these)
_BROKEN = (ValueError, LookupError, EOFError, RuntimeError, zlib.error, zipfile.BadZipFile)

MAX_META_BYTES = 16 * 1024 * 1024
MAX_MODEL_BYTES = 400 * 1024 * 1024

# Portable and printer-tuned Orca keys derived directly from app/profiles.py (no second mapping).
_MATH_KEYS = frozenset(profiles.computed_math(0.4, 0.2).keys())
_UNIVERSAL_KEYS = frozenset(profiles.resolve("fine")["settings"].keys()) - _MATH_KEYS
_OPTIONAL_KEYS = frozenset(okey for _pkey, okey, *_ in profiles.OPTIONAL_NUMBERS)
_KNOWN_KEYS = _UNIVERSAL_KEYS | _MATH_KEYS | _OPTIONAL_KEYS

# Keys that are rebuilt for the target printer/filaments rather than carried as changed settings.
_STRUCTURAL_KEYS = frozenset({
    "printer_settings_id",
    "printer_model",
    "print_settings_id",
    "filament_settings_id",
    "filament_colour",
    "filament_multi_colors",
    "filament_type",
    "nozzle_diameter",
    "different_settings_to_system",
    "from",
    "version",
    "inherits_group",
    "name",
    "inherits",
    "setting_id",
    "instantiation",
    "type",
    "compatible_printers",
    "compatible_printers_condition",
    "is_custom_defined",
    "description",
    "renamed_from",
})

_FILAMENT_THERMAL_KEYS = frozenset({
    "filament_flow_ratio",
    "nozzle_temperature",
    "hot_plate_temp",
})

# Metadata keys on <object>/<part> in Metadata/model_settings.config that are structural, not print settings.
_MODEL_SETTINGS_STRUCTURAL = frozenset({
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
_SAFE_NAME_RE = re.compile(r'[\\/:*?"<>|]+')
_APP_META_RE = re.compile(rb'<(?:\w+:)?metadata\b[^>]*\bname="Application"[^>]*>([^<]*)</(?:\w+:)?metadata>', re.I)
_OBJ_OPEN_RE = re.compile(rb"<((?:\w+:)?object)\b([^>]*)>")
_COMP_RE = re.compile(rb"<(?:\w+:)?component\b([^>]*?)/?>")
_ITEM_RE = re.compile(rb"<(?:\w+:)?item\b([^>]*?)/?>")
_ATTR_RE = re.compile(rb'([\w:.-]+)\s*=\s*"([^"]*)"')
_PAINT_ATTR_RE = re.compile(rb'\b(paint_color|slic3rpe:mmu_segmentation)="([0-9A-Fa-f]+)"')

_HEX_LUT = [-1] * 256
for _i, _ch in enumerate(b"0123456789ABCDEF"):
    _HEX_LUT[_ch] = _i
for _i, _ch in enumerate(b"abcdef", 10):
    _HEX_LUT[_ch] = _i
_HEX_CHARS = "0123456789ABCDEF"


class ConvertError(ValueError):
    """Raised when a 3MF file cannot be read or converted."""


def _read_zip_bounded(zf: zipfile.ZipFile, name: str, limit: int) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > limit:
        raise ConvertError(f"{name} is too large to read safely.")
    with zf.open(info) as f:
        buf = f.read(limit + 1)
    if len(buf) > limit:
        raise ConvertError(f"{name} is too large to read safely.")
    return buf


def _norm_hex(value) -> str:
    m = _HEX_RE.match(str(value or "").strip())
    return ("#" + m.group(1).upper()) if m else ""


def _parse_nozzle(cfg: dict, printer: str):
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


def _norm_printer(name: str) -> str:
    s = _NOZZLE_STRIP_RE.sub("", str(name or ""))
    return " ".join(s.lower().split())


def _strip_nozzle(name: str) -> str:
    return " ".join(_NOZZLE_STRIP_RE.sub("", str(name or "")).split())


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
    lut = _HEX_LUT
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


def remap_paint_color(raw_hex: bytes, slot_map: dict[int, int]) -> bytes:
    """Remap 1-based filament slots inside an Orca/Bambu paint_color hex string."""
    lut = _HEX_LUT
    i = len(raw_hex) - 1
    out_rev = []
    while i >= 0:
        nib = lut[raw_hex[i]]
        i -= 1
        if nib < 0:
            continue
        if nib & 3:
            out_rev.append(_HEX_CHARS[nib])
            continue
        st = nib >> 2
        if st == 3 and i >= 0:
            nib2 = lut[raw_hex[i]]
            i -= 1
            if nib2 < 0:
                continue
            st = nib2 + 3
        new_st = slot_map.get(st, st) if st > 0 else 0
        if new_st <= 2:
            out_rev.append(_HEX_CHARS[new_st << 2])
        else:
            out_rev.append("C")
            out_rev.append(_HEX_CHARS[min(new_st - 3, 15)])
    out_rev.reverse()
    return "".join(out_rev).encode("ascii")


def _iter_objects(raw: bytes):
    pos = 0
    while True:
        m = _OBJ_OPEN_RE.search(raw, pos)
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


def _parse_attrs(raw: bytes) -> dict[str, str]:
    return {k.decode("utf-8", "replace").split(":")[-1]: v.decode("utf-8", "replace")
            for k, v in _ATTR_RE.findall(raw)}


def _extract_changed_settings(cfg: dict) -> tuple[dict, set[str]]:
    """Extract the changed settings a project carries from Metadata/project_settings.config,
    along with the set of keys that came from the machine-overrides section."""
    if not isinstance(cfg, dict):
        return {}, set()
    diff = cfg.get("different_settings_to_system")
    if isinstance(diff, list):
        proc_keys = []
        if diff and isinstance(diff[0], str):
            proc_keys.extend(k.strip() for k in diff[0].split(";") if k.strip())
        # Machine-level overrides sit in the last slot when the list has process + filaments + machine.
        mach_keys = []
        fil_count = len(cfg.get("filament_colour") or cfg.get("filament_settings_id") or [])
        if len(diff) >= max(2, fil_count + 2) and isinstance(diff[-1], str):
            mach_keys.extend(k.strip() for k in diff[-1].split(";") if k.strip())
        out = {}
        proc_set = set()
        machine_set = set()
        for k in proc_keys:
            if k not in _STRUCTURAL_KEYS and k in cfg:
                out[k] = cfg[k]
                proc_set.add(k)
        for k in mach_keys:
            if k not in _STRUCTURAL_KEYS and k in cfg:
                out[k] = cfg[k]
                if k not in proc_set:
                    machine_set.add(k)
        return out, machine_set
    out = {}
    for k, v in cfg.items():
        if k in _STRUCTURAL_KEYS:
            continue
        if isinstance(v, list) and k not in _KNOWN_KEYS:
            continue
        out[k] = v
    return out, set(out.keys())


def _is_printer_tuned(key: str) -> bool:
    """True when a setting is tuned to a specific printer and nozzle (speeds, line widths,
    layer heights, hole/contour/elephant-foot compensation, accelerations, flow/temps)."""
    if key in _MATH_KEYS or key in _FILAMENT_THERMAL_KEYS:
        return True
    if any(tok in key for tok in ("speed", "line_width", "layer_height", "layer_print_height",
                                  "compensation", "accel", "jerk", "retraction", "z_hop")):
        return True
    return False


def _skip_reason(key: str, same_machine: bool, diff_nozzle: bool) -> str:
    if "gcode" in key:
        return "machine-specific G-code; replaced by the target printer"
    if _is_printer_tuned(key):
        why_target = "a different nozzle" if diff_nozzle else "a different printer"
        if "speed" in key:
            return f"speed tuned for the original printer; dropped for {why_target}"
        if "line_width" in key:
            return f"line width tuned for the original nozzle; dropped for {why_target}"
        if "layer_height" in key or "layer_print_height" in key or "support_top_z" in key or "support_bottom_z" in key:
            return f"layer height tuned for the original printer and nozzle; dropped for {why_target}"
        if "compensation" in key:
            return f"tolerance compensation tuned for the original printer; dropped for {why_target}"
        if key in _FILAMENT_THERMAL_KEYS:
            return f"filament flow or temperature from the original setup; dropped for {why_target}"
        return f"printer-tuned setting; dropped for {why_target}"
    return "the target printer's slicer has no such setting"


def _target_heads(cfg) -> int | None:
    """Infer how many filament heads/slots a target printer holds from its base profile."""
    if not isinstance(cfg, dict):
        return None
    extruder_lens = []
    for k in ("nozzle_diameter", "extruder_colour"):
        v = cfg.get(k)
        if isinstance(v, list) and v:
            extruder_lens.append(len(v))
    n = max(extruder_lens) if extruder_lens else 0
    if n > 1:
        return n
    fil_lens = []
    for k in ("filament_colour", "filament_settings_id", "filament_type"):
        v = cfg.get(k)
        if isinstance(v, list) and v:
            fil_lens.append(len(v))
    n_fil = max(fil_lens) if fil_lens else 0
    if n_fil > 1:
        return n_fil
    if n >= 1:
        return n
    if n_fil >= 1:
        return n_fil
    return None


def _fit_check(used_count: int, target: dict, base_config: dict | None = None) -> tuple[bool, str]:
    """Check whether `used_count` colours fit on `target`'s heads."""
    heads = target.get("heads") if isinstance(target, dict) else None
    if heads is None and isinstance(base_config, dict):
        heads = _target_heads(base_config)
    if heads is None or used_count <= heads:
        return True, ""
    printer_label = _strip_nozzle(
        (target.get("printer") or target.get("printer_profile") or "this printer")
        if isinstance(target, dict) else "this printer"
    ) or "this printer"
    return (
        False,
        f"This project uses {used_count} colours; the {printer_label} holds {heads}. "
        f"Convert keeps them, and the slicer will ask you to merge some.",
    )


def _packed_slot_order(project: dict) -> dict[int, int]:
    """Map each used 1-based source slot to its packed 1-based target head in original order."""
    order = {}
    nxt = 0
    for entry in (project.get("colours") or []):
        if entry.get("used", True):
            nxt += 1
            order[int(entry["slot"])] = nxt
    return order


def _plate_number(plate, default: int) -> int:
    for md in plate.findall("metadata"):
        if md.get("key") == "plater_id" and md.get("value"):
            try:
                return int(md.get("value"))
            except ValueError:
                pass
    return default


def _plate_instances(plate) -> list[tuple[str, int]]:
    """[(object id, instance number)] on one <plate> of model_settings.config."""
    out = []
    for inst in plate.findall("model_instance"):
        values = {md.get("key"): md.get("value") for md in inst.findall("metadata")}
        if values.get("object_id"):
            number = str(values.get("instance_id") or "0")
            out.append((values["object_id"], int(number) if number.isdigit() else 0))
    return out


# Files that point at objects by their position in the list, so removing objects would misapply them.
_BY_OBJECT_ORDER = {
    "metadata/layer_heights_profile.txt": "Variable layer heights",
    "metadata/layer_config_ranges.xml": "Settings for a range of heights",
    "metadata/cut_information.xml": "Cut connector details",
    "metadata/brim_ear_points.txt": "Hand-placed brim ears",
}


def _keep_plates(model: bytes, settings: bytes, wanted: set, source_bed: tuple, dest_bed: tuple):
    """Leave only the wanted plates: (model, model settings, names left behind, True if objects were removed).

    Orca places plates in a grid by their count, so what stays is moved to its new plate's spot."""
    root = ET.fromstring(settings)
    plates = sorted(((_plate_number(pl, i), pl) for i, pl in enumerate(root.findall("plate"), 1)), key=lambda p: p[0])
    keep = [(old, pl) for old, (n, pl) in enumerate(plates) if n in wanted]
    moves = {}  # (object id, instance) -> (old plate index, new plate index)
    for new, (old, pl) in enumerate(keep):
        for key in _plate_instances(pl):
            moves[key] = (old, new)

    seen, renumber, gone_items = {}, {}, set()

    def item(match):
        attrs = _parse_attrs(match.group(1))
        oid = attrs.get("objectid")
        number = seen.get(oid, 0)
        seen[oid] = number + 1
        if (oid, number) not in moves:
            gone_items.add(oid)
            return b""
        renumber[(oid, number)] = sum(1 for k in renumber if k[0] == oid)
        old, new = moves[(oid, number)]
        vals = (attrs.get("transform") or "1 0 0 0 1 0 0 0 1 0 0 0").split()
        if len(vals) != 12:
            raise ConvertError("The project has an object with a broken position.")
        was = prusa3mf.plate_origin(old, len(plates), source_bed)
        now = prusa3mf.plate_origin(new, len(keep), dest_bed)
        for axis in (0, 1):
            middle_was = source_bed[axis] + source_bed[axis + 2] / 2
            middle_now = dest_bed[axis] + dest_bed[axis + 2] / 2
            vals[9 + axis] = f"{float(vals[9 + axis]) - was[axis] - middle_was + now[axis] + middle_now:.9g}"
        text = " ".join(vals).encode("ascii", "replace")
        tag = match.group(0)
        if b"transform=" in tag:
            return re.sub(rb'transform="[^"]*"', b'transform="' + text + b'"', tag)
        return tag.replace(b"objectid=", b'transform="' + text + b'" objectid=', 1)

    model = _ITEM_RE.sub(item, model)
    removed = gone_items - {oid for oid, _ in renumber}
    left = []
    for ob in list(root.findall("object")):
        if ob.get("id") in removed:
            left.append(next((md.get("value") for md in ob.findall("metadata")
                              if md.get("key") == "name" and md.get("value")), f"Object {ob.get('id')}"))
            root.remove(ob)
    if removed:
        ids = b"|".join(re.escape(str(i).encode()) for i in removed)
        model = re.sub(rb'<(?:\w+:)?object\b[^>]*?\sid="(?:' + ids + rb')"[^>]*?(?<!/)>.*?</(?:\w+:)?object>\s*',
                       b"", model, flags=re.S)

    for _, pl in plates:
        root.remove(pl)
    for new, (_, pl) in enumerate(keep, 1):
        for md in pl.findall("metadata"):
            if md.get("key") == "plater_id":
                md.set("value", str(new))
        for inst in pl.findall("model_instance"):
            values = {md.get("key"): md for md in inst.findall("metadata")}
            if "object_id" in values and "instance_id" in values:
                key = (values["object_id"].get("value"), int(values["instance_id"].get("value") or 0))
                if key in renumber:
                    values["instance_id"].set("value", str(renumber[key]))
        root.append(pl)
    for assemble in root.findall("assemble"):
        for entry in list(assemble.findall("assemble_item")):
            key = (entry.get("object_id"), int(entry.get("instance_id") or 0))
            if key in renumber:
                entry.set("instance_id", str(renumber[key]))
            else:
                assemble.remove(entry)
    return model, ET.tostring(root, encoding="utf-8"), left, bool(removed)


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
        root_model = next((n for n in model_files if n.lower() == "3d/3dmodel.model"), model_files[0])

        cfg = {}
        has_project_cfg = "Metadata/project_settings.config" in names
        if has_project_cfg:
            try:
                cfg = json.loads(_read_zip_bounded(zf, "Metadata/project_settings.config", MAX_META_BYTES))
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
            raw = _read_zip_bounded(zf, mf, budget)
            budget = max(0, budget - len(raw))
            if mf == root_model:
                m_app = _APP_META_RE.search(raw[:16384])
                if m_app:
                    app_str = m_app.group(1).decode("utf-8", "replace").strip()
                for im in _ITEM_RE.finditer(raw):
                    oid = _parse_attrs(im.group(1)).get("objectid")
                    if oid:
                        root_item_ids.append(oid)
            for a_raw, body in _iter_objects(raw):
                oid = _parse_attrs(a_raw).get("id")
                if not oid:
                    continue
                p_slots = set()
                if b"paint_color" in body or b"mmu_segmentation" in body:
                    seen_hex = set()
                    for pm in _PAINT_ATTR_RE.finditer(body):
                        hx = pm.group(2)
                        if hx not in seen_hex:
                            seen_hex.add(hx)
                            p_slots |= _paint_slots(hx)
                obj_paint[(mf, oid)] = p_slots
                comps = []
                for cm in _COMP_RE.finditer(body):
                    ca = _parse_attrs(cm.group(1))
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
                ms = ET.fromstring(_read_zip_bounded(zf, "Metadata/model_settings.config", MAX_META_BYTES))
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
                    elif k and k not in _MODEL_SETTINGS_STRUCTURAL and v is not None:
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
                        elif k and k not in _MODEL_SETTINGS_STRUCTURAL and v is not None:
                            pending_settings.append((k, v))
                oname = name or f"Object {oid}"
                obj_names[oid] = oname
                obj_extruders[oid] = exts
                for k, v in pending_settings:
                    obj_settings.append((oname, k, v))
            for idx, pl in enumerate(ms.findall("plate"), 1):
                p_objs = []
                for inst_oid, _ in _plate_instances(pl):
                    oname = obj_names.get(inst_oid, f"Object {inst_oid}")
                    if oname not in p_objs:
                        p_objs.append(oname)
                plates.append({"n": _plate_number(pl, idx), "objects": p_objs})
                name = next((md.get("value") for md in pl.findall("metadata") if md.get("key") == "plater_name"), "")
                plate_items.append({"n": _plate_number(pl, idx), "name": (name or "").strip()[:200],
                                    "items": _plate_instances(pl)})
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
                if _plate_number(pl, idx) in plates_wanted:
                    on_wanted |= {i for i, _ in _plate_instances(pl)}
            if on_wanted:
                all_oids = [oid for oid in all_oids if oid in on_wanted]
                kept_names = {obj_names[oid] for oid in all_oids}
                obj_settings = [o for o in obj_settings if o[0] in kept_names]

        # Combine object/part extruders and painted slots per object.
        slot_objects = {}  # slot -> list[object_name]
        max_used_slot = 0
        for oid in all_oids:
            used = set(obj_extruders.get(oid, ())) | collect_paint(root_model, oid)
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
            hx = _norm_hex(fil_colors[s - 1]) if s <= len(fil_colors) else ""
            mat = str(fil_types[s - 1]).strip() if s <= len(fil_types) and fil_types[s - 1] else "PLA"
            fid = str(fil_ids[s - 1]).strip() if s <= len(fil_ids) and fil_ids[s - 1] else ""
            finish = _extract_finish(fid, mat)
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
        settings_map, machine_keys = _extract_changed_settings(cfg)
        return {
            "slicer": slicer,
            "printer": printer,
            "nozzle": _parse_nozzle(cfg, printer),
            "plates": plates,
            "plate_items": plate_items,
            "colours": colours,
            "settings": settings_map,
            "machine_keys": machine_keys,
            "object_settings": obj_settings,
        }


def _spool_summary(row: dict) -> dict:
    out = {k: row.get(k, "") for k in ("colour", "hex", "material", "finish", "brand", "status")}
    if row.get("spoolman_id") is not None:
        out["spoolman_id"] = row["spoolman_id"]
    elif row.get("line") is not None:
        out["line"] = row["line"]
    return out


_KNOWN_MATERIALS = (
    "PETG-CF", "PETG-GF", "PLA-CF", "PLA-GF", "PA-CF", "PA-GF", "ABS-GF", "ASA-CF",
    "PETG", "PLA", "TPU", "ABS", "ASA", "PVA", "HIPS", "NYLON", "PEEK", "PC", "PA", "PP",
)


def _material_in_name(material: str, text: str) -> bool:
    mat = str(material or "").strip()
    if not mat or not text:
        return False
    return bool(re.search(rf"(?<![A-Za-z0-9-]){re.escape(mat)}(?![A-Za-z0-9-])", text, re.I))


def _infer_material_from_profile(profile_name: str) -> str:
    for mat in _KNOWN_MATERIALS:
        if _material_in_name(mat, profile_name):
            return mat
    return ""


def _resolve_filament_profile(target: dict, material: str) -> tuple[str, bool, str]:
    """Return (profile_name, profile_ok, warning_sentence) for `material` on `target`.

    Never invents a profile name: if the target has no filament profile for `material`,
    keeps the target's base filament profile (or empty string if none) and marks
    `profile_ok = False` with a plain warning sentence.
    """
    target = target if isinstance(target, dict) else {}
    mat = str(material or "PLA").strip() or "PLA"
    mat_up = mat.upper()

    by_mat = target.get("filament_profiles")
    if isinstance(by_mat, dict):
        for k, v in by_mat.items():
            if str(k).strip().upper() == mat_up and str(v or "").strip():
                return str(v).strip(), True, ""

    fp = str(target.get("filament_profile") or "").strip()
    if fp:
        base_mat = str(target.get("filament_material") or "").strip()
        if not base_mat and isinstance(by_mat, dict):
            for k, v in by_mat.items():
                if str(v or "").strip() == fp and str(k or "").strip():
                    base_mat = str(k).strip()
                    break
        if not base_mat:
            base_mat = _infer_material_from_profile(fp)
        if base_mat and base_mat.upper() == mat_up:
            return fp, True, ""
        if not base_mat and _material_in_name(mat, fp):
            return fp, True, ""
        if base_mat:
            note = f"No {mat} profile for this printer yet: the copy uses the {base_mat} one, so check the temperatures in the slicer."
        else:
            note = f"No {mat} profile for this printer yet: the copy uses the printer's default profile, so check the temperatures in the slicer."
        return fp, False, note

    return "", False, f"No {mat} profile for this printer yet: pick one in the slicer and check the temperatures."


def _target_filament_profile(target: dict, material: str) -> str:
    return _resolve_filament_profile(target, material)[0]


def _append_note(reason: str, note: str) -> str:
    r = str(reason or "").strip()
    n = str(note or "").strip()
    if not n:
        return r
    if not r:
        return n
    if n in r:
        return r
    sep = " " if r.endswith((".", "!", "?")) else ". "
    return f"{r}{sep}{n}"


_FINISH_PATTERNS = (
    (re.compile(r"(?<![a-z])silk", re.I), "silk"),
    (re.compile(r"(?<![a-z])matte(?![a-z])", re.I), "matte"),
    (re.compile(r"(?<![a-z])glow", re.I), "glow"),
    (re.compile(r"(?<![a-z])marble(?![a-z])", re.I), "marble"),
    (re.compile(r"(?<![a-z])wood", re.I), "wood"),
    (re.compile(r"(?<![a-z])(?:sparkle|galaxy)(?![a-z])", re.I), "sparkle"),
    (re.compile(r"(?<![a-z])translucent(?![a-z])", re.I), "translucent"),
    (re.compile(r"(?<![a-z])metal(?:lic)?(?![a-z])", re.I), "metal"),
)


def _extract_finish(*texts) -> str:
    """Return a canonical finish ('silk', 'matte', 'glow', 'marble', 'wood', 'sparkle',
    'translucent', 'metal') from filament preset names or types, else ''."""
    for text in texts:
        s = str(text or "").strip()
        if not s:
            continue
        for pat, name in _FINISH_PATTERNS:
            if pat.search(s):
                return name
    return ""


def _row_finish(row: dict) -> str:
    """Normalised finish of a spool row for converter ranking; '' when unknown."""
    raw = str(row.get("finish") or "").strip()
    if raw:
        known = _extract_finish(raw)
        return known or raw.lower()
    return _extract_finish(row.get("colour"))


_EFFECT_FINISHES = frozenset(name for _pat, name in _FINISH_PATTERNS) - {"matte"}


def _shown_finish(row: dict) -> str:
    """A spool's finish worth naming beside it; '' for plain."""
    f = _row_finish(row)
    return "" if f in ("plain", "basic") else f


def _rank_for_slot(material: str, hx: str, rows: list, finish: str) -> list:
    """rank_spools, but a spool near the colour beats any far one, and a plain or matte colour isn't given a silk or
    other effect spool while a near ordinary one is there."""
    ranked = spoolmatch.rank_spools(material, hx, rows, finish=finish, finish_of=_row_finish)
    ranked.sort(key=lambda c: (c[1] > spoolmatch.CAP_FINISH,
                               finish not in _EFFECT_FINISHES and _row_finish(c[2]) in _EFFECT_FINISHES,
                               c[0]))
    return ranked


def propose_mapping(project: dict, rows, target: dict = None, overrides: dict = None) -> list[dict]:
    """Propose one filament per colour slot: same material, then same finish, then open before
    sealed, then nearest colour (reusing spoolmatch.rank_spools).

    Unused slots are left on their original colour with `spool: null` and reason
    "not used by any object". Any slot can be overridden via `overrides` ({slot: {...}})
    or by editing the returned list before passing it to `convert()`.
    """
    rows = list(rows or [])
    target = target if isinstance(target, dict) else {}
    ov_map = {}
    if isinstance(overrides, dict):
        for k, v in overrides.items():
            try:
                ov_map[int(k)] = v
            except (TypeError, ValueError):
                pass

    used_order = _packed_slot_order(project)
    proposed = []
    for entry in (project.get("colours") or []):
        slot = int(entry["slot"])
        src_hex = _norm_hex(entry.get("hex")) or "#B0B6BE"
        mat = str(entry.get("material") or "PLA").strip() or "PLA"
        finish = str(entry.get("finish") or "").strip()
        used = bool(entry.get("used", True))
        packed_slot = used_order.get(slot)
        default_prof, default_ok, default_note = _resolve_filament_profile(target, mat)

        if slot in ov_map and isinstance(ov_map[slot], dict):
            ov = ov_map[slot]
            ov_spool = ov.get("spool")
            ov_hex = _norm_hex(ov.get("hex") or (ov_spool.get("hex") if isinstance(ov_spool, dict) else "")) or src_hex
            ov_mat = str(ov.get("material") or (ov_spool.get("material") if isinstance(ov_spool, dict) else "") or mat).strip()
            ov_finish = str(ov.get("finish") if "finish" in ov else finish).strip()
            if str(ov.get("filament_profile") or "").strip():
                ov_prof = str(ov.get("filament_profile")).strip()
                ov_ok = bool(ov.get("profile_ok", True))
                ov_note = ""
            else:
                ov_prof, ov_ok, ov_note = _resolve_filament_profile(target, ov_mat)
            ov_reason = str(ov.get("reason") or "chosen by you").strip()
            if not ov_ok and ov_note:
                ov_reason = _append_note(ov_reason, ov_note)
            ov_tgt = ov.get("target_slot")
            proposed.append({
                "slot": slot,
                "target_slot": int(ov_tgt) if ov_tgt else packed_slot,
                "hex": ov_hex,
                "material": ov_mat,
                "finish": ov_finish,
                "filament_profile": ov_prof,
                "profile_ok": ov_ok,
                "spool": _spool_summary(ov_spool) if isinstance(ov_spool, dict) else None,
                "reason": ov_reason,
            })
            continue

        if not used:
            reason = "not used by any object"
            if not default_ok and default_note:
                reason = _append_note(reason, default_note)
            proposed.append({
                "slot": slot,
                "target_slot": None,
                "hex": src_hex,
                "material": mat,
                "finish": finish,
                "filament_profile": default_prof,
                "profile_ok": default_ok,
                "spool": None,
                "reason": reason,
            })
            continue

        candidates = _rank_for_slot(mat, src_hex, rows, finish)

        if candidates:
            key, d, best = candidates[0]
            same_finish = bool(finish and key[0] == 0)
            open_flag = key[1] == 0
            how = "exact colour" if d == 0 else ("nearest colour" if d <= 80 else "closest colour on hand")
            parts = [mat]
            if same_finish:
                parts.append(f"same finish ({finish})")
            elif finish and any(c[0][0] == 0 for c in candidates):
                parts.append(f"your {finish} {mat} is another colour")
            elif finish:
                parts.append(f"no {finish} {mat} on hand")
            parts.append("open spool" if open_flag else "sealed spool (no open one on hand)")
            parts.append(how)
            reason = ", ".join(parts)
            if not default_ok and default_note:
                reason = _append_note(reason, default_note)
            chosen_hex = _norm_hex(best.get("hex")) or src_hex
            proposed.append({
                "slot": slot,
                "target_slot": packed_slot,
                "hex": chosen_hex,
                "material": mat,
                "finish": finish,
                "filament_profile": default_prof,
                "profile_ok": default_ok,
                "spool": _spool_summary(best),
                "reason": reason,
            })
        else:
            if default_ok:
                reason = f"no {mat} spool on hand; kept original colour with target profile"
            else:
                reason = _append_note(f"no {mat} spool on hand; kept original colour", default_note)
            proposed.append({
                "slot": slot,
                "target_slot": packed_slot,
                "hex": src_hex,
                "material": mat,
                "finish": finish,
                "filament_profile": default_prof,
                "profile_ok": default_ok,
                "spool": None,
                "reason": reason,
            })
    return proposed


def default_out_path(path: str, target: dict) -> str:
    """Default output path beside the original: `<name> (for <printer>).3mf`."""
    target = target if isinstance(target, dict) else {}
    printer = _strip_nozzle(target.get("printer") or target.get("printer_profile") or "converted")
    printer = _SAFE_NAME_RE.sub("", printer).replace("(", " ").replace(")", " ")
    safe_printer = clip_name(" ".join(printer.split()).lstrip("."), 80, 100).strip() or "converted"
    folder = os.path.dirname(os.path.abspath(path))
    stem, ext = os.path.splitext(os.path.basename(path))
    ext = ext or ".3mf"
    end = f" (for {safe_printer}){ext}"
    # a disk takes names of 255 bytes; 8 stay free for the " (2)" of a second copy
    return os.path.join(folder, clip_name(stem, 255, 255 - 8 - len(end.encode("utf-8", "ignore"))) + end)


def _link_unique(tmp_path: str, candidate: str, forbid: str) -> str:
    """Atomically place tmp_path at candidate (or `stem (2).ext`, ...) without ever overwriting."""
    cand = os.path.abspath(candidate)
    forbid_abs = os.path.abspath(forbid)
    stem, ext = os.path.splitext(cand)
    i = 1
    while True:
        target = cand if i == 1 else f"{stem} ({i}){ext}"
        i += 1
        if target == forbid_abs:
            continue
        try:
            os.link(tmp_path, target)
            return target
        except FileExistsError:
            continue
        except OSError as e:
            if e.errno in (errno.EPERM, errno.EXDEV, errno.EOPNOTSUPP, errno.ENOTSUP, errno.ENOSYS):
                try:
                    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                except FileExistsError:
                    continue
                try:
                    with os.fdopen(fd, "wb") as dst, open(tmp_path, "rb") as src:
                        shutil.copyfileobj(src, dst)
                    return target
                except Exception:
                    try:
                        os.unlink(target)
                    except OSError:
                        pass
                    raise
            raise


def _should_drop_entry(name: str) -> bool:
    low = name.lower()
    if low == "metadata/project_settings.config":
        return True
    if low.endswith(".gcode") or low.endswith(".gcode.md5"):
        return True
    if low in ("metadata/slice_info.config", "metadata/custom_gcode_per_layer.xml"):
        return True
    if re.fullmatch(r"metadata/plate_\d+\.json", low):
        return True
    if (low.startswith("metadata/") or low.startswith("thumbnails/") or low.startswith("auxiliaries/.thumbnails/")) \
            and low.endswith((".png", ".jpg", ".jpeg", ".webp")):
        return True
    return False


_HEIGHT_KINDS = {"0": ("Colour change", "Colour changes"), "1": ("Pause", "Pauses"), "2": ("Filament change", "Filament changes")}


def _height_notes(raw: bytes, wanted: set, several: bool) -> list[str]:
    """In words, the pauses and colour changes set at a height on the wanted plates: the copy leaves them out."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return ["Pauses or colour changes set at a height: add them again in the slicer"]
    out = []
    for i, plate in enumerate(root.findall("plate"), 1):
        info = plate.find("plate_info")
        number = _parse_slot_int(info.get("id")) if info is not None else None
        number = number or i
        if number not in wanted:
            continue
        heights = {}
        for layer in plate.findall("layer"):
            kind = _HEIGHT_KINDS.get(layer.get("type"), ("Custom G-code", "Custom G-code"))
            try:
                z = float(layer.get("top_z"))
            except (TypeError, ValueError):
                continue
            heights.setdefault(kind, set()).add(f"{z:.2f}".rstrip("0").rstrip("."))
        on = f" on plate {number}" if several else ""
        for (one, many), at in heights.items():
            at = sorted(at, key=float)
            if len(at) == 1:
                out.append(f"{one} at {at[0]} mm{on}: add it again in the slicer")
            elif len(at) <= 6:
                out.append(f"{many} at {', '.join(at[:-1])} and {at[-1]} mm{on}: add them again in the slicer")
            else:
                out.append(f"{many} at {len(at)} heights, {at[0]} to {at[-1]} mm{on}: add them again in the slicer")
    return out


def _rewrite_model_settings(raw: bytes, slot_map: dict[int, int],
                            same_machine: bool = True, diff_nozzle: bool = False) -> tuple[bytes, list[dict]]:
    """Remap `<metadata key="extruder" value="..."/>` and drop printer-tuned per-object/part settings
    when converting to a different printer or nozzle."""
    root = ET.fromstring(raw)
    obj_skipped = []
    for ob in root.findall("object"):
        oname = f"Object {ob.get('id') or '?'}"
        for md in ob.findall("metadata"):
            if md.get("key") == "name" and md.get("value"):
                oname = md.get("value").strip()
                break
        containers = [ob] + list(ob.findall("part"))
        for el in containers:
            for md in list(el.findall("metadata")):
                k, v = md.get("key"), md.get("value")
                if k == "extruder" and v:
                    try:
                        old = int(v)
                        if old in slot_map:
                            md.set("value", str(slot_map[old]))
                    except ValueError:
                        pass
                elif k and k not in _MODEL_SETTINGS_STRUCTURAL and not same_machine:
                    if _is_printer_tuned(k) or "gcode" in k:
                        el.remove(md)
                        obj_skipped.append({
                            "key": f"{oname}: {k}",
                            "object": oname,
                            "setting": k,
                            "value": v,
                            "reason": _skip_reason(k, same_machine, diff_nozzle),
                        })
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8"), obj_skipped


def _rewrite_model_paint(raw: bytes, slot_map: dict[int, int]) -> bytes:
    """Remap paint_color / slic3rpe:mmu_segmentation attributes in a .model file."""
    if b"paint_color" not in raw and b"mmu_segmentation" not in raw:
        return raw

    def repl(m):
        return m.group(1) + b'="' + remap_paint_color(m.group(2), slot_map) + b'"'

    return _PAINT_ATTR_RE.sub(repl, raw)


def _normalize_mapping(project: dict, target: dict, mapping) -> list[dict]:
    if mapping is None:
        return propose_mapping(project, [], target)
    if isinstance(mapping, dict):
        return propose_mapping(project, [], target, overrides=mapping)
    used_order = _packed_slot_order(project)
    src_finish = {int(c["slot"]): str(c.get("finish") or "").strip() for c in (project.get("colours") or [])}
    out = []
    for i, item in enumerate(mapping, 1):
        slot = int(item.get("slot") or i)
        raw_tgt = item.get("target_slot")
        tgt_slot = int(raw_tgt) if raw_tgt else used_order.get(slot)
        mat = str(item.get("material") or "PLA").strip() or "PLA"
        finish = str(item.get("finish") if "finish" in item else src_finish.get(slot, "")).strip()
        hx = _norm_hex(item.get("hex")) or "#B0B6BE"
        res_prof, res_ok, res_note = _resolve_filament_profile(target, mat)
        if str(item.get("filament_profile") or "").strip():
            prof = str(item.get("filament_profile")).strip()
            prof_ok = bool(item["profile_ok"]) if "profile_ok" in item else res_ok
            prof_note = "" if prof_ok else res_note
        else:
            prof = res_prof
            prof_ok = bool(item["profile_ok"]) if "profile_ok" in item else res_ok
            prof_note = "" if prof_ok else res_note
        reason = str(item.get("reason") or "")
        if not prof_ok and prof_note:
            reason = _append_note(reason, prof_note)
        out.append({
            "slot": slot,
            "target_slot": tgt_slot,
            "hex": hx,
            "material": mat,
            "finish": finish,
            "filament_profile": prof,
            "profile_ok": prof_ok,
            "spool": item.get("spool"),
            "reason": reason,
        })
    return out


def convert(path: str, target: dict, mapping=None, out_path: str = None, base_config: dict = None,
            plates=None) -> dict:
    """Write a converted copy of an Orca-family or PrusaSlicer 3MF beside the original and return a report.

    `target` is a dict:
      - printer: target printer name (e.g. "Snapmaker U1 (0.4 nozzle)")
      - nozzle: target nozzle diameter in mm (e.g. 0.4)
      - printer_profile: target printer preset name (defaults to `printer`)
      - filament_profile: default target filament preset name (and optional `filament_profiles` by material)
      - process_profile: optional target process preset name
    `plates`: plate numbers to bring along; all of them when None.
    `base_config`: optional full Orca `project_settings.config` dict (e.g. from the watcher's
    profiles/<profile>.json) to layer the converted project settings onto.
    """
    if not isinstance(target, dict):
        raise ConvertError("target must be a dict describing the target printer and profiles.")

    project = read_project(path, plates)
    numbers = [p["n"] for p in project["plates"]]
    wanted = set(numbers) if plates is None else set(plates) & set(numbers)
    if not wanted:
        raise ConvertError("Choose at least one plate to bring along.")
    norm_mapping = _normalize_mapping(project, target, mapping)

    target_printer = str(target.get("printer") or target.get("printer_profile") or "").strip()
    if not target_printer:
        raise ConvertError("target must specify a printer name or printer_profile.")
    target_printer_profile = str(target.get("printer_profile") or target_printer).strip()
    target_nozzle = profiles.clamp_nozzle(target.get("nozzle"), project["nozzle"] or 0.4)
    target_process_profile = str(target.get("process_profile") or "").strip()

    same_printer = bool(_norm_printer(project["printer"]) and
                        _norm_printer(project["printer"]) == _norm_printer(target_printer))
    same_nozzle = (project["nozzle"] is not None and abs(float(project["nozzle"]) - float(target_nozzle)) < 1e-3)
    same_machine = same_printer and same_nozzle

    # Classify changed settings: carry keys the target's base profile knows (unless printer-tuned,
    # machine G-code, or a machine-section override from a different printer); without a base profile,
    # fall back to app/profiles.py's known keys.
    has_base = isinstance(base_config, dict)
    machine_keys = set(project.get("machine_keys") or ())
    kept = {}
    skipped = []
    for k, v in (project.get("settings") or {}).items():
        if k in _STRUCTURAL_KEYS:
            continue
        if "gcode" in k:
            skipped.append({
                "key": k,
                "value": v,
                "reason": _skip_reason(k, same_machine, same_printer and not same_nozzle),
            })
        elif _is_printer_tuned(k):
            if same_machine:
                kept[k] = v
            else:
                skipped.append({
                    "key": k,
                    "value": v,
                    "reason": _skip_reason(k, same_machine, same_printer and not same_nozzle),
                })
        elif k in machine_keys and not same_printer:
            skipped.append({
                "key": k,
                "value": v,
                "reason": "setting of the original printer; the target printer uses its own",
            })
        elif (k in base_config) if has_base else (k in _KNOWN_KEYS):
            kept[k] = v
        else:
            skipped.append({
                "key": k,
                "value": v,
                "reason": _skip_reason(k, same_machine, same_printer and not same_nozzle),
            })

    # Build slot remapping and packed target filament arrays (unused slots are dropped from the copy).
    src_colours = project.get("colours") or []
    src_by_slot = {int(c["slot"]): c for c in src_colours}
    used_slots = {int(c["slot"]) for c in src_colours if c.get("used", True)}
    report_mapping = [m for m in norm_mapping if m["slot"] in used_slots or m["slot"] not in src_by_slot]
    for pos, m in enumerate(report_mapping, 1):
        if not m.get("target_slot"):
            m["target_slot"] = pos

    slot_map = {m["slot"]: m["target_slot"] for m in report_mapping}
    remap_needed = any(src != dst for src, dst in slot_map.items())
    n_out = max([m["target_slot"] for m in report_mapping] + [1])

    fil_colours = ["#B0B6BE"] * n_out
    fil_types = ["PLA"] * n_out
    fil_profiles = [_target_filament_profile(target, "PLA")] * n_out
    for m in report_mapping:
        idx = m["target_slot"] - 1
        fil_colours[idx] = m["hex"]
        fil_types[idx] = m["material"]
        fil_profiles[idx] = m["filament_profile"]
        if not m.get("profile_ok", True):
            skipped.append({
                "key": f"filament profile (slot {m['slot']})",
                "value": m["material"],
                "reason": f"no {m['material']} profile for this printer yet",
            })

    fits, fit_note = _fit_check(len(report_mapping), target, base_config)
    if not fits:
        heads = target.get("heads") if target.get("heads") is not None else _target_heads(base_config)
        skipped.insert(0, {
            "key": "colours",
            "value": f"{len(report_mapping)} / {heads}",
            "reason": fit_note,
        })

    # Assemble Metadata/project_settings.config.
    new_cfg = copy.deepcopy(base_config) if isinstance(base_config, dict) else {}
    new_cfg["from"] = "project"
    new_cfg["printer_settings_id"] = target_printer_profile
    new_cfg["printer_model"] = _strip_nozzle(target_printer) or target_printer
    nozzle_str = profiles._fmt(target_nozzle)
    if isinstance(new_cfg.get("nozzle_diameter"), list) and len(new_cfg["nozzle_diameter"]) > 1:
        new_cfg["nozzle_diameter"] = [nozzle_str] * len(new_cfg["nozzle_diameter"])
    else:
        new_cfg["nozzle_diameter"] = [nozzle_str]
    if target_process_profile:
        new_cfg["print_settings_id"] = target_process_profile
    elif "print_settings_id" not in new_cfg:
        new_cfg["print_settings_id"] = ""

    new_cfg["filament_settings_id"] = fil_profiles
    new_cfg["filament_colour"] = list(fil_colours)
    new_cfg["filament_multi_colors"] = list(fil_colours)
    new_cfg["filament_type"] = fil_types

    for k, v in kept.items():
        cur = new_cfg.get(k)
        if isinstance(cur, list) and not isinstance(v, list):
            new_cfg[k] = [str(v)] * len(cur)
        else:
            new_cfg[k] = v

    kept_proc = sorted(k for k in kept if k not in machine_keys)
    kept_mach = sorted(k for k in kept if k in machine_keys)
    new_cfg["different_settings_to_system"] = [";".join(kept_proc)] + [""] * n_out + [";".join(kept_mach)]

    # Pick a non-overwriting output path and write atomically (os.link / O_EXCL).
    raw_out = out_path if out_path else default_out_path(path, target)
    out_dir = os.path.dirname(os.path.abspath(raw_out)) or "."
    os.makedirs(out_dir, exist_ok=True)

    dest_bed = prusa3mf.bed_box((base_config or {}).get("printable_area") or [])
    translated, source_bed = None, None
    with zipfile.ZipFile(path, "r") as zf:
        if prusa3mf.is_prusa(zf.namelist()):
            translated = io.BytesIO()
        elif "Metadata/project_settings.config" in zf.namelist():
            raw_cfg = _read_zip_bounded(zf, "Metadata/project_settings.config", MAX_META_BYTES)
            source_bed = prusa3mf.bed_box(json.loads(raw_cfg).get("printable_area") or [])
    if translated is not None:
        try:
            extra = prusa3mf.translate(path, translated, dest_bed)
        except prusa3mf.PrusaError as e:
            raise ConvertError(str(e)) from e
        with zipfile.ZipFile(translated) as zf:
            source_bed = prusa3mf.bed_box(json.loads(zf.read("Metadata/project_settings.config"))["printable_area"])
        skipped.extend({"key": "note", "group": "prusa", "name": text, "reason": text} for text, _ in extra["notes"])
        skipped.extend({"key": f"{name}: {key}", "object": name, "setting": key, "value": value, "group": "prusa",
                        "reason": "PrusaSlicer setting with no certain counterpart"}
                       for name, key, value in extra["skipped"])
    source_bed = source_bed or dest_bed or (0.0, 0.0, 256.0, 256.0)
    dest_bed = dest_bed or source_bed
    source = translated if translated is not None else path

    left_plates = [n for n in numbers if n not in wanted]
    rewritten, left_files = {}, {}
    if left_plates:
        with zipfile.ZipFile(source, "r") as zf:
            by_low = {n.lower(): n for n in zf.namelist()}
            model_name = by_low.get("3d/3dmodel.model")
            settings_name = by_low.get("metadata/model_settings.config")
            if not model_name or not settings_name:
                raise ConvertError("This project does not say what is on which plate.")
            model, settings, left_names, removed = _keep_plates(
                _read_zip_bounded(zf, model_name, MAX_MODEL_BYTES),
                _read_zip_bounded(zf, settings_name, MAX_META_BYTES), wanted, source_bed, dest_bed)
        rewritten = {model_name: model, settings_name: settings}
        for n in left_plates:
            text = f"Plate {n}"
            skipped.append({"key": "note", "group": "plates", "name": text, "reason": "plate not chosen"})
        for name in left_names:
            skipped.append({"key": "note", "group": "plates", "name": name, "reason": "on a plate not chosen"})
        if removed:
            left_files = _BY_OBJECT_ORDER

    dropped_files = []
    fd, tmp_path = tempfile.mkstemp(prefix=".convert3mf-", suffix=".tmp", dir=out_dir)
    os.close(fd)
    try:
        with zipfile.ZipFile(source, "r") as zin, \
             zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
            for info in zin.infolist():
                name = info.filename
                if _should_drop_entry(name):
                    if name.lower() == "metadata/custom_gcode_per_layer.xml":
                        for text in _height_notes(_read_zip_bounded(zin, name, MAX_META_BYTES), wanted, len(numbers) > 1):
                            skipped.append({"key": "note", "group": "check", "name": text, "reason": "set at a height"})
                    if name.lower() != "metadata/project_settings.config":
                        dropped_files.append(name)
                    continue
                if name.lower() in left_files:
                    skipped.append({"key": "note", "group": "plates", "name": left_files[name.lower()],
                                    "reason": "left out because plates were removed"})
                    dropped_files.append(name)
                    continue
                data = rewritten[name] if name in rewritten else zin.read(name)
                if name.lower() == "metadata/model_settings.config":
                    if remap_needed or not same_machine:
                        data, obj_skipped = _rewrite_model_settings(
                            data, slot_map, same_machine=same_machine, diff_nozzle=same_printer and not same_nozzle
                        )
                        skipped.extend(obj_skipped)
                elif remap_needed and name.lower().endswith(".model"):
                    data = _rewrite_model_paint(data, slot_map)
                zout.writestr(name, data)
            zout.writestr("Metadata/project_settings.config", json.dumps(new_cfg, indent=1))
        try:
            os.chmod(tmp_path, 0o666)
        except OSError:
            pass
        final_out = _link_unique(tmp_path, raw_out, forbid=path)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    return {
        "source": os.path.abspath(path),
        "out_path": final_out,
        "slicer": project["slicer"],
        "source_printer": project["printer"],
        "source_nozzle": project["nozzle"],
        "target_printer": target_printer,
        "target_nozzle": target_nozzle,
        "same_machine": same_machine,
        "plates": len(wanted),
        "mapping": report_mapping,
        "kept": kept,
        "skipped": skipped,
        "dropped_files": dropped_files,
    }


# ------------------------------------------------------------------ what was not carried over, in words

_LEFT_OUT_GROUPS = (
    ("check", "Check these in the slicer", "The copy is saved, but these may need a choice from you."),
    ("speed", "Speed and acceleration", "Tuned to the old printer. Yours prints at its own speeds."),
    ("layers", "Layers and line widths", "Tied to the old printer and nozzle. Your profile's sizes are used."),
    ("fit", "Fit and tolerance corrections",
     "Small size corrections measured on the old printer. Test the fit if parts must slot together."),
    ("heat", "Temperatures and flow", "Set for the old printer and its filament. Your filament profile is used."),
    ("retract", "Retraction", "Depends on the old printer's extruder. Yours keeps its own."),
    ("gcode", "Printer commands (G-code)", "Written for the old printer. Yours uses its own."),
    ("printer", "Other settings of the old printer", "These describe the old machine, not your print."),
    ("other", "Not available on your printer", "Your printer's slicer profile has no such setting."),
    ("prusa", "From PrusaSlicer", "Your slicer has its own way of doing these."),
    ("plates", "Plates you did not choose", "They are still in the original file."),
)

_SETTING_NAMES = {
    "elefant_foot_compensation": "Elephant foot compensation",
    "xy_hole_compensation": "Hole size correction",
    "xy_contour_compensation": "Outline size correction",
    "sparse_infill_speed": "Infill speed",
    "initial_layer_speed": "First layer speed",
    "initial_layer_print_height": "First layer height",
    "support_top_z_distance": "Gap above supports",
    "support_bottom_z_distance": "Gap below supports",
    "filament_flow_ratio": "Flow ratio",
    "hot_plate_temp": "Bed temperature",
    "machine_start_gcode": "Printer start G-code",
    "machine_end_gcode": "Printer end G-code",
    "elefant_foot_compensation_layers": "Elephant foot correction layers",
    "overhang_1_4_speed": "Overhang speed, level 1 of 4",
    "overhang_2_4_speed": "Overhang speed, level 2 of 4",
    "overhang_3_4_speed": "Overhang speed, level 3 of 4",
    "overhang_4_4_speed": "Overhang speed, level 4 of 4",
}

# Settings stored as 1 or 0 that mean on or off; "enable_..." and "..._enable" are recognised by name.
_SWITCH_KEYS = frozenset({
    "adaptive_layer_height", "independent_support_layer_height", "role_based_wipe_speed", "wipe",
    "reduce_crossing_wall", "reduce_infill_retraction", "overhang_speed_classic", "z_hop_when_prime",
    "detect_thin_wall", "detect_overhang_wall", "only_one_wall_first_layer", "only_one_wall_top",
})


def _left_out_group(key: str, reason: str) -> str:
    if key in ("colours", "base_profile") or key.startswith("filament profile ("):
        return "check"
    if "gcode" in key:
        return "gcode"
    if key in _FILAMENT_THERMAL_KEYS or "volumetric" in key or "temperature" in key or key.endswith("_temp"):
        return "heat"
    if any(t in key for t in ("speed", "accel", "jerk")):
        return "speed"
    if any(t in key for t in ("line_width", "layer_height", "layer_print_height", "support_top_z",
                              "support_bottom_z")):
        return "layers"
    if "compensation" in key:
        return "fit"
    if "retraction" in key or "z_hop" in key:
        return "retract"
    return "printer" if reason.startswith("setting of the original printer") else "other"


def _setting_value(key: str, value) -> str:
    """The old value with its unit; '' for G-code and anything too long to read."""
    if "gcode" in key:
        return ""
    parts = value if isinstance(value, list) else [value]
    text = ", ".join(dict.fromkeys(str(v).strip() for v in parts if str(v if v is not None else "").strip()))
    if not text or len(text) > 40:
        return ""
    values = text.split(", ")
    if (key in _SWITCH_KEYS or key.startswith("enable_") or key.endswith(("_enable", "_enabled"))) \
            and set(values) <= {"0", "1"}:
        return ", ".join("on" if v == "1" else "off" for v in values)
    if not all(re.fullmatch(r"-?\d+(\.\d+)?", v) for v in values):
        return text
    if key.endswith("_layers"):
        return f"{text} layer" if text == "1" else f"{text} layers"
    unit = _setting_unit(key)
    return f"{text} {unit}" if unit else text


def _setting_unit(key: str) -> str:
    """'' unless the key's name makes the unit certain."""
    if "volumetric_speed" in key:
        return "mm³/s"
    if key.endswith("_acceleration") or key.startswith("machine_max_acceleration_"):
        return "mm/s²"
    if (key.endswith("_speed") or key.startswith("machine_max_speed_")) and "fan" not in key:
        return "mm/s"
    if key.endswith(("line_width", "layer_height", "layer_print_height", "_compensation", "_z_distance",
                     "retraction_length", "z_hop")):
        return "mm"
    if "temperature" in key or key.endswith("_temp"):
        return "°C"
    return ""


def describe_left_out(skipped: list) -> list[dict]:
    """The left-out list grouped by why, each setting named in words with its old value."""
    items = {}
    no_profile = {}  # material -> colour numbers, said once
    for s in skipped:
        if s.get("name"):
            items.setdefault(s["group"], []).append({"name": s["name"], "value": "", "object": ""})
            continue
        key = str(s.get("setting") or s.get("key") or "")
        reason = str(s.get("reason") or "")
        group = s.get("group") or _left_out_group(key, reason)
        if key.startswith("filament profile ("):
            no_profile.setdefault(str(s.get("value")), []).append(key.rstrip(")").rsplit(" ", 1)[-1])
            continue
        if group == "check":
            if key == "colours":
                used, _, heads = str(s.get("value")).partition(" / ")
                name = f"{used} colours, {heads} print heads: the slicer will ask you to merge some"
            else:
                name = "No slicing helper is set up, so the copy may estimate in one colour only"
            item = {"name": name, "value": "", "object": ""}
        else:
            name = _SETTING_NAMES.get(key) or key.replace("_", " ").capitalize()
            item = {"name": name, "value": _setting_value(key, s.get("value")), "object": str(s.get("object") or "")}
        items.setdefault(group, []).append(item)
    for material, slots in no_profile.items():
        which = f"colour {slots[0]}" if len(slots) == 1 else f"colours {', '.join(slots[:-1])} and {slots[-1]}"
        items.setdefault("check", []).append({"name": f"No {material} profile for {which}", "value": "", "object": ""})
    return [{"title": title, "why": why, "items": items[gid]}
            for gid, title, why in _LEFT_OUT_GROUPS if gid in items]


# ------------------------------------------------------------------ HTTP API helpers

def _spool_id(row: dict) -> str:
    if row.get("spoolman_id") is not None:
        return f"sm:{row['spoolman_id']}"
    if row.get("line") is not None:
        return f"line:{row['line']}"
    return f"spool:{str(row.get('colour') or '').strip()}:{str(row.get('material') or '').strip()}"


def _spool_name(row: dict) -> str:
    colour = str(row.get("colour") or "").strip()
    brand = str(row.get("brand") or "").strip()
    if brand and colour and brand.lower() not in colour.lower():
        return f"{brand} {colour}"
    return colour or brand or "Spool"


def _api_spool(row: dict | None) -> dict | None:
    if not isinstance(row, dict):
        return None
    return {
        "id": _spool_id(row),
        "name": _spool_name(row),
        "hex": _norm_hex(row.get("hex")),
        "material": str(row.get("material") or "").strip(),
        "finish": _shown_finish(row),
        "open": bool(spoolmatch.is_open(row)),
    }


def _merge_filament_map(dst: dict, src: dict) -> None:
    if not isinstance(src, dict):
        return
    seen = {k.upper() for k in dst}
    for k, v in src.items():
        mat = str(k or "").strip()
        fstr = str(v or "").strip()
        if mat and fstr and mat.upper() not in seen:
            dst[mat] = fstr
            seen.add(mat.upper())


def _target_from_profile_json(stem: str, cfg: dict) -> dict:
    printer = str(cfg.get("printer_settings_id") or cfg.get("printer_model") or stem).strip()
    nozzle = _parse_nozzle(cfg, printer) or 0.4
    fil_ids = cfg.get("filament_settings_id")
    if isinstance(fil_ids, str):
        fil_ids = [fil_ids]
    elif not isinstance(fil_ids, list):
        fil_ids = []
    fil_types = cfg.get("filament_type")
    if isinstance(fil_types, str):
        fil_types = [fil_types]
    elif not isinstance(fil_types, list):
        fil_types = []
    fil_profile = ""
    fil_material = ""
    for idx, x in enumerate(fil_ids):
        fstr = str(x or "").strip()
        if fstr:
            fil_profile = fstr
            if idx < len(fil_types) and str(fil_types[idx] or "").strip():
                fil_material = str(fil_types[idx]).strip()
            break
    if not fil_material and fil_types:
        fil_material = next((str(x).strip() for x in fil_types if str(x or "").strip()), "")
    if not fil_material and fil_profile:
        fil_material = _infer_material_from_profile(fil_profile)
    fil_by_mat = {}
    for ft, fid in zip(fil_types, fil_ids):
        mat = str(ft or "").strip()
        fstr = str(fid or "").strip()
        if mat and fstr and mat.upper() not in {k.upper() for k in fil_by_mat}:
            fil_by_mat[mat] = fstr
    _merge_filament_map(fil_by_mat, cfg.get("filament_profiles"))
    return {
        "id": stem,
        "printer": printer,
        "nozzle": nozzle,
        "heads": _target_heads(cfg),
        "printer_profile": str(cfg.get("printer_settings_id") or printer).strip(),
        "process_profile": str(cfg.get("print_settings_id") or "").strip(),
        "filament_profile": fil_profile,
        "filament_material": fil_material,
        "filament_profiles": fil_by_mat,
        "base_config": cfg,
        "default": False,
    }


def _load_extra_filaments(est_dir: str, prof_dir: str) -> dict:
    """Read optional filaments.json (in estimate/ or estimate/profiles/) if present."""
    for p in (os.path.join(prof_dir, "filaments.json") if prof_dir else "",
              os.path.join(est_dir, "filaments.json") if est_dir else ""):
        if p and os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
    return {}


def _apply_extra_filaments(t: dict, extra: dict) -> None:
    if not isinstance(extra, dict) or not extra:
        return
    mkey = (_norm_printer(t["printer"]), round(float(t["nozzle"]), 2))
    # Support flat {material: profile_name} or nested {printer_label: {material: profile_name}}.
    flat = {k: v for k, v in extra.items() if isinstance(v, str)}
    if flat:
        _merge_filament_map(t["filament_profiles"], flat)
    for k, v in extra.items():
        if not isinstance(v, dict):
            continue
        k_nozzle = _parse_nozzle({}, k)
        k_printer = _norm_printer(k)
        if k == t["printer"] or k == t["printer_profile"] or k == t["id"]:
            _merge_filament_map(t["filament_profiles"], v)
        elif k_printer == mkey[0] and (k_nozzle is None or abs(float(k_nozzle) - mkey[1]) < 1e-3):
            _merge_filament_map(t["filament_profiles"], v)


def _discover_targets() -> tuple[list[dict], dict[str, dict]]:
    """Return (targets_list, all_by_id) from estimate's profiles/*.json or Setup's fallback printer."""
    import config
    import settings

    default_nozzle = profiles.resolve("everyday")["nozzle"]
    est_dir = config.estimate._p("") if getattr(config, "estimate", None) is not None else ""
    prof_dir = config.estimate._p("profiles") if getattr(config, "estimate", None) is not None else ""
    raw_targets = []
    all_by_id = {}

    if prof_dir and os.path.isdir(prof_dir):
        try:
            entries = sorted(os.listdir(prof_dir))
        except OSError:
            entries = []
        for fname in entries:
            if fname.startswith(".") or not fname.lower().endswith(".json"):
                continue
            if fname.lower() == "filaments.json":
                continue
            fpath = os.path.join(prof_dir, fname)
            if not os.path.isfile(fpath):
                continue
            try:
                with open(fpath, encoding="utf-8") as f:
                    cfg = json.load(f)
            except (OSError, ValueError):
                continue
            if not isinstance(cfg, dict):
                continue
            stem = os.path.splitext(fname)[0]
            t = _target_from_profile_json(stem, cfg)
            raw_targets.append(t)
            all_by_id[stem] = t

    if not raw_targets:
        printer_name = (config.PRINTER_NAME or settings._printer_label() or "My Printer").strip()
        fallback = {
            "id": "setup",
            "printer": printer_name,
            "nozzle": default_nozzle,
            "heads": None,
            "printer_profile": printer_name,
            "process_profile": "",
            "filament_profile": "",
            "filament_material": "",
            "filament_profiles": {},
            "base_config": None,
            "default": True,
        }
        return [fallback], {"setup": fallback}

    # Deduplicate profiles that describe the same printer and nozzle, preferring "standard" / "everyday",
    # while pooling filament profiles by material across all base profile files for that printer + nozzle.
    def _rank(t):
        low = t["id"].lower()
        return (0 if low == "standard" else (1 if low == "everyday" else 2), low)

    ordered = sorted(raw_targets, key=_rank)
    extra_fils = _load_extra_filaments(est_dir, prof_dir)
    by_machine = {}
    merged_fil_by_machine = {}
    for t in ordered:
        mkey = (_norm_printer(t["printer"]), round(float(t["nozzle"]), 2))
        pool = merged_fil_by_machine.setdefault(mkey, {})
        _merge_filament_map(pool, t["filament_profiles"])
        if mkey not in by_machine:
            by_machine[mkey] = t
    for t in ordered:
        mkey = (_norm_printer(t["printer"]), round(float(t["nozzle"]), 2))
        t["filament_profiles"] = dict(merged_fil_by_machine[mkey])
        _apply_extra_filaments(t, extra_fils)
    targets = list(by_machine.values())

    # Pick default target: prefer "standard", else first matching Setup's default nozzle, else first.
    default_t = next((t for t in targets if t["id"].lower() == "standard"), None)
    if default_t is None:
        default_t = next((t for t in targets if abs(float(t["nozzle"]) - float(default_nozzle)) < 1e-3), None)
    if default_t is None:
        default_t = targets[0]
    default_t["default"] = True
    return targets, all_by_id


def _check_writable(rel: str, disk_path: str) -> tuple[bool, str]:
    import library
    import settings
    import sources

    sources.assert_not_source(rel)      # inside an extra source: 409 read_only_source
    lib = settings.protected_for(rel)
    if lib is not None:
        return False, f"Files in the {lib['label']} library cannot be changed from here."
    folder = os.path.dirname(os.path.abspath(disk_path))
    if not os.access(folder, os.W_OK):
        return False, "This folder is read-only, so a converted copy cannot be saved here."
    try:
        if os.statvfs(folder).f_flag & os.ST_RDONLY:
            return False, "This folder is mounted read-only, so a converted copy cannot be saved here."
    except OSError:
        pass
    return True, ""


def _resolve_3mf(path_arg) -> tuple[str | None, str | None, tuple[int, dict] | None]:
    import config
    import library

    rel = str(path_arg or "").strip().strip("/")
    if not rel:
        return None, None, (400, {"error": "No 3MF file path was given."})
    try:
        disk, inner = library.resolve(rel)
    except config.NotFound:
        return None, None, (400, {"error": "That 3MF file could not be found."})
    if inner is not None:
        return None, None, (400, {"error": "Only standalone .3mf project files can be converted."})
    if not os.path.isfile(disk) or not disk.lower().endswith(".3mf"):
        return None, None, (400, {"error": "Only .3mf project files can be converted."})
    return rel, disk, None


def _parse_slot_int(val):
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def _build_choices(project: dict, usable_rows: list[dict]) -> dict[str, list[dict]]:
    choices = {}
    key_by_upper = {}
    for c in (project.get("colours") or []):
        mat = str(c.get("material") or "PLA").strip() or "PLA"
        if mat.upper() not in key_by_upper:
            key_by_upper[mat.upper()] = mat
            choices[mat] = []
    for r in usable_rows:
        mat = str(r.get("material") or "").strip()
        if not mat:
            continue
        key = key_by_upper.get(mat.upper(), mat)
        key_by_upper.setdefault(mat.upper(), key)
        choices.setdefault(key, []).append({
            "id": _spool_id(r),
            "name": _spool_name(r),
            "hex": _norm_hex(r.get("hex")),
            "finish": _shown_finish(r),
            "open": bool(spoolmatch.is_open(r)),
        })
    for key in choices:
        choices[key].sort(key=lambda s: (0 if s["open"] else 1, s["name"].lower()))
    return choices


def _requested_plates(body: dict):
    """(plate numbers or None, error response or None)."""
    raw = body.get("plates")
    if raw is None:
        return None, None
    numbers = [_parse_slot_int(v) for v in raw] if isinstance(raw, list) else []
    if not numbers or None in numbers:
        return None, (400, {"error": "Choose at least one plate to bring along."})
    return set(numbers), None


def _damaged(rel: str, err: Exception) -> tuple[int, dict]:
    from config import log
    log("convert: could not read", rel, repr(err)[:200])
    return 400, {"error": DAMAGED}


def api_inspect(body: dict) -> tuple[int, dict]:
    """Handle POST /api/convert/inspect."""
    import queue_service

    rel, disk, err = _resolve_3mf(body.get("path"))
    if err is not None:
        return err
    wanted, err = _requested_plates(body)
    if err is not None:
        return err
    try:
        proj = read_project(disk, wanted, require_orca=True)
    except ConvertError as e:
        return 400, {"error": str(e)}
    except _BROKEN as e:
        return _damaged(rel, e)
    numbers = [p["n"] for p in proj["plates"]]
    if wanted is not None and not wanted <= set(numbers):
        return 400, {"error": "That project has no such plate."}

    targets, all_by_id = _discover_targets()
    req_target = str(body.get("target") or "").strip()
    if req_target:
        selected = all_by_id.get(req_target)
        if selected is None:
            return 400, {"error": f"Unknown target printer profile: {req_target}."}
    else:
        selected = next((t for t in targets if t["default"]), targets[0])

    all_rows = queue_service.spool_rows()[0]
    usable_rows = [r for r in all_rows if spoolmatch.usable(r)]
    proposed = propose_mapping(proj, usable_rows, selected)
    api_mapping = [
        {
            "slot": m["slot"],
            "target_slot": m["target_slot"],
            "hex": m["hex"],
            "material": m["material"],
            "finish": str(m.get("finish") or ""),
            "filament_profile": m["filament_profile"],
            "profile_ok": bool(m.get("profile_ok", True)),
            "spool": _api_spool(m.get("spool")),
            "reason": m["reason"],
        }
        for m in proposed
    ]
    writable, _ro_msg = _check_writable(rel, disk)
    used_count = sum(1 for c in (proj.get("colours") or []) if c.get("used", True))
    fits, fit_note = _fit_check(used_count, selected, selected.get("base_config"))
    return 200, {
        "project": {
            "slicer": proj["slicer"],
            "printer": proj["printer"],
            "nozzle": proj["nozzle"],
            "plates": proj["plates"],
            "selected_plates": sorted(wanted or numbers),
            "colours": proj["colours"],
            "settings_changed": len(proj["settings"]) + len(proj.get("object_settings") or ()),
        },
        "targets": [
            {
                "id": t["id"],
                "printer": t["printer"],
                "nozzle": t["nozzle"],
                "heads": t.get("heads"),
                "default": bool(t["default"]),
            }
            for t in targets
        ],
        "target": selected["id"],
        "fits": fits,
        "note": fit_note,
        "mapping": api_mapping,
        "choices": _build_choices(proj, usable_rows),
        "writable": writable,
    }


def api_convert(body: dict) -> tuple[int, dict]:
    """Handle POST /api/convert."""
    import config
    import library
    import queue_service
    import versions

    rel, disk, err = _resolve_3mf(body.get("path"))
    if err is not None:
        return err

    writable, ro_msg = _check_writable(rel, disk)
    if not writable:
        return 409, {"error": "read_only", "message": ro_msg}

    wanted, err = _requested_plates(body)
    if err is not None:
        return err
    try:
        proj = read_project(disk, wanted, require_orca=True)
    except ConvertError as e:
        return 400, {"error": str(e)}
    except _BROKEN as e:
        return _damaged(rel, e)
    numbers = [p["n"] for p in proj["plates"]]
    if wanted is not None and not wanted <= set(numbers):
        return 400, {"error": "That project has no such plate."}

    targets, all_by_id = _discover_targets()
    req_target = str(body.get("target") or "").strip()
    if req_target:
        selected = all_by_id.get(req_target)
        if selected is None:
            return 400, {"error": f"Unknown target printer profile: {req_target}."}
    else:
        selected = next((t for t in targets if t["default"]), targets[0])

    all_rows = queue_service.spool_rows()[0]
    usable_rows = [r for r in all_rows if spoolmatch.usable(r)]
    spools_by_id = {_spool_id(r): r for r in usable_rows}

    src_colours = proj.get("colours") or []
    src_by_slot = {int(c["slot"]): c for c in src_colours}
    used_slots = {int(c["slot"]) for c in src_colours if c.get("used", True)}
    used_order = _packed_slot_order(proj)
    n_slots = max(len(src_colours), 1)

    req_mapping = body.get("mapping")
    if req_mapping is None:
        norm_mapping = propose_mapping(proj, usable_rows, selected)
        api_mapping = [
            {
                "slot": m["slot"],
                "target_slot": m["target_slot"],
                "hex": m["hex"],
                "material": m["material"],
                "finish": str(m.get("finish") or ""),
                "filament_profile": m["filament_profile"],
                "profile_ok": bool(m.get("profile_ok", True)),
                "spool": _api_spool(m.get("spool")),
                "reason": m["reason"],
            }
            for m in norm_mapping
            if m["slot"] in used_slots
        ]
    else:
        if not isinstance(req_mapping, list) or (src_colours and used_slots and not req_mapping):
            return 400, {"error": "Mapping must be a list of colour slot entries."}
        seen_slots = set()
        norm_by_slot = {}
        for item in req_mapping:
            if not isinstance(item, dict):
                return 400, {"error": "Each mapping entry must be an object."}
            slot = _parse_slot_int(item.get("slot"))
            if slot is None or slot not in src_by_slot:
                return 400, {"error": f"Unknown colour slot: {item.get('slot')}."}
            if slot in seen_slots:
                return 400, {"error": f"Colour slot {slot} is listed more than once."}
            seen_slots.add(slot)

            if slot in used_slots:
                tgt_slot = _parse_slot_int(item.get("target_slot")) if "target_slot" in item else used_order.get(slot, slot)
                if tgt_slot is None or not (1 <= tgt_slot <= n_slots):
                    return 400, {"error": f"Target slot {item.get('target_slot')} must be between 1 and {n_slots}."}
            else:
                tgt_slot = None

            src_c = src_by_slot[slot]
            src_mat = str(src_c.get("material") or "PLA").strip() or "PLA"
            req_mat = str(item.get("material") or "").strip()
            if req_mat and req_mat.upper() != src_mat.upper():
                return 400, {"error": f"Slot {slot} requires {src_mat}, not {req_mat}."}

            spool_id = item.get("spool_id")
            spool_row = None
            if spool_id not in (None, ""):
                spool_row = spools_by_id.get(str(spool_id))
                if spool_row is None:
                    return 400, {"error": "Selected spool is not available."}
                sp_mat = str(spool_row.get("material") or "").strip()
                if sp_mat.upper() != src_mat.upper():
                    return 400, {"error": f"Selected spool is {sp_mat}, not {src_mat}."}

            req_hex = item.get("hex")
            if req_hex not in (None, ""):
                hx = _norm_hex(req_hex)
                if not hx:
                    return 400, {"error": f"Invalid colour hex for slot {slot}."}
            else:
                hx = (_norm_hex(spool_row.get("hex")) if spool_row else "") or _norm_hex(src_c.get("hex")) or "#B0B6BE"

            src_finish = str(src_c.get("finish") or "").strip()
            prof, prof_ok, prof_note = _resolve_filament_profile(selected, src_mat)
            if slot not in used_slots:
                reason = "not used by any object"
                if not prof_ok and prof_note:
                    reason = _append_note(reason, prof_note)
                norm_by_slot[slot] = {
                    "slot": slot,
                    "target_slot": None,
                    "hex": _norm_hex(src_c.get("hex")) or "#B0B6BE",
                    "material": src_mat,
                    "finish": src_finish,
                    "filament_profile": prof,
                    "profile_ok": prof_ok,
                    "spool": None,
                    "reason": reason,
                }
            else:
                reason = "chosen spool" if spool_row else "kept colour"
                if not prof_ok and prof_note:
                    reason = _append_note(reason, prof_note)
                norm_by_slot[slot] = {
                    "slot": slot,
                    "target_slot": tgt_slot,
                    "hex": hx,
                    "material": src_mat,
                    "finish": src_finish,
                    "filament_profile": prof,
                    "profile_ok": prof_ok,
                    "spool": _api_spool(spool_row),
                    "reason": reason,
                }
        # Fill any unmentioned source slots with their original colour/material.
        norm_mapping = []
        for c in src_colours:
            s = int(c["slot"])
            if s in norm_by_slot:
                norm_mapping.append(norm_by_slot[s])
            else:
                mat = str(c.get("material") or "PLA").strip() or "PLA"
                prof, prof_ok, prof_note = _resolve_filament_profile(selected, mat)
                reason = "not used by any object" if s not in used_slots else "kept colour"
                if not prof_ok and prof_note:
                    reason = _append_note(reason, prof_note)
                norm_mapping.append({
                    "slot": s,
                    "target_slot": used_order.get(s) if s in used_slots else None,
                    "hex": _norm_hex(c.get("hex")) or "#B0B6BE",
                    "material": mat,
                    "finish": str(c.get("finish") or "").strip(),
                    "filament_profile": prof,
                    "profile_ok": prof_ok,
                    "spool": None,
                    "reason": reason,
                })
        api_mapping = [m for m in norm_mapping if m["slot"] in used_slots]

    try:
        rep = convert(disk, selected, norm_mapping, base_config=selected.get("base_config"), plates=wanted)
    except PermissionError:
        return 409, {"error": "read_only", "message": "This folder is read-only, so a converted copy cannot be saved here."}
    except OSError as e:
        if e.errno in (errno.EACCES, errno.EROFS, errno.EPERM):
            return 409, {"error": "read_only", "message": "This folder is read-only, so a converted copy cannot be saved here."}
        return 400, {"error": f"The converted copy could not be saved: {e.strerror or 'the disk refused it'}."}
    except ConvertError as e:
        return 400, {"error": str(e)}
    except _BROKEN as e:
        return _damaged(rel, e)

    library.INDEX_WAKE.set()
    rel_out = os.path.relpath(rep["out_path"], config.ROOT).replace(os.sep, "/")
    versions.link(rel_out, rel, "converted")
    skipped = list(rep["skipped"])
    if selected.get("base_config") is None:
        skipped.append({
            "key": "base_profile",
            "reason": "Slicing helper is not set up; the copy may only estimate in one colour until the slicing helper is set up.",
        })
    skipped_out = [{"key": s["key"], "why": s["reason"]} for s in skipped]
    return 200, {
        "ok": True,
        "path": rel_out,
        "report": {
            "target_printer": rep["target_printer"],
            "target_nozzle": rep["target_nozzle"],
            "same_machine": rep["same_machine"],
            "plates": rep["plates"],
            "mapping": api_mapping,
            "kept": rep["kept"],
            "skipped": skipped_out,
            "left_out": describe_left_out(skipped),
            "dropped_files": rep["dropped_files"],
        },
    }
