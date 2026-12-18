"""Read Orca-family 3MF slicer projects and write converted copies for another printer/profile.

Supports the Orca project format shared by OrcaSlicer, Snapmaker Orca, Bambu Studio,
Creality Print, Anycubic Slicer Next and QIDI Studio. Pure standard-library I/O (zipfile,
xml.etree.ElementTree, json) plus Spooldog's own `profiles` and `spoolmatch` modules.
Never modifies the original 3MF file and never overwrites an existing file.
"""
import copy
import json
import os
import re
import tempfile
import zipfile
import xml.etree.ElementTree as ET

import profiles
import spoolmatch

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


def _extract_changed_settings(cfg: dict) -> dict:
    """Extract the changed settings a project carries from Metadata/project_settings.config."""
    if not isinstance(cfg, dict):
        return {}
    diff = cfg.get("different_settings_to_system")
    if isinstance(diff, list):
        keys = []
        if diff and isinstance(diff[0], str):
            keys.extend(k.strip() for k in diff[0].split(";") if k.strip())
        # Machine-level overrides sit in the last slot when the list has process + filaments + machine.
        fil_count = len(cfg.get("filament_colour") or cfg.get("filament_settings_id") or [])
        if len(diff) >= max(2, fil_count + 2) and isinstance(diff[-1], str):
            keys.extend(k.strip() for k in diff[-1].split(";") if k.strip())
        out = {}
        for k in keys:
            if k not in _STRUCTURAL_KEYS and k in cfg:
                out[k] = cfg[k]
        return out
    out = {}
    for k, v in cfg.items():
        if k in _STRUCTURAL_KEYS:
            continue
        if isinstance(v, list) and k not in _KNOWN_KEYS:
            continue
        out[k] = v
    return out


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
    return "not a portable print setting carried across slicers"


def read_project(path: str) -> dict:
    """Inspect an Orca-family 3MF project without modifying the file.

    Returns:
      {
        "slicer": str,
        "printer": str,
        "nozzle": float | None,
        "plates": [{"n": int, "objects": [str, ...]}, ...],
        "colours": [{"slot": int, "hex": str, "material": str, "objects": [str, ...]}, ...],
        "settings": {key: value, ...},
      }
    """
    try:
        zf = zipfile.ZipFile(path, "r")
    except (OSError, zipfile.BadZipFile) as e:
        raise ConvertError(f"Could not open 3MF project: {e}") from e

    with zf:
        names = zf.namelist()
        model_files = [n for n in names if n.lower().endswith(".model")]
        if not model_files:
            raise ConvertError("3MF archive has no .model file.")
        root_model = next((n for n in model_files if n.lower() == "3d/3dmodel.model"), model_files[0])

        cfg = {}
        if "Metadata/project_settings.config" in names:
            try:
                cfg = json.loads(_read_zip_bounded(zf, "Metadata/project_settings.config", MAX_META_BYTES))
            except Exception as e:
                raise ConvertError(f"Could not read project_settings.config: {e}") from e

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

        # Read Metadata/model_settings.config for object names, extruders and plates.
        obj_names = {}        # oid -> display name
        obj_extruders = {}    # oid -> set[int]
        plates = []
        if "Metadata/model_settings.config" in names:
            try:
                ms = ET.fromstring(_read_zip_bounded(zf, "Metadata/model_settings.config", MAX_META_BYTES))
            except ET.ParseError as e:
                raise ConvertError(f"Could not read model_settings.config: {e}") from e
            for ob in ms.findall("object"):
                oid = ob.get("id")
                if not oid:
                    continue
                name = ""
                exts = set()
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
                for part in ob.findall("part"):
                    for md in part.findall("metadata"):
                        if md.get("key") == "extruder" and md.get("value"):
                            try:
                                e = int(md.get("value"))
                                if e > 0:
                                    exts.add(e)
                            except ValueError:
                                pass
                obj_names[oid] = name or f"Object {oid}"
                obj_extruders[oid] = exts
            for idx, pl in enumerate(ms.findall("plate"), 1):
                pnum = idx
                for md in pl.findall("metadata"):
                    if md.get("key") == "plater_id" and md.get("value"):
                        try:
                            pnum = int(md.get("value"))
                        except ValueError:
                            pass
                p_objs = []
                for inst in pl.findall("model_instance"):
                    inst_oid = None
                    for md in inst.findall("metadata"):
                        if md.get("key") == "object_id":
                            inst_oid = md.get("value")
                            break
                    if inst_oid:
                        oname = obj_names.get(inst_oid, f"Object {inst_oid}")
                        if oname not in p_objs:
                            p_objs.append(oname)
                plates.append({"n": pnum, "objects": p_objs})
            plates.sort(key=lambda p: p["n"])

        all_oids = list(obj_names.keys()) or list(dict.fromkeys(root_item_ids))
        for oid in all_oids:
            obj_names.setdefault(oid, f"Object {oid}")
        if not plates:
            plates = [{"n": 1, "objects": [obj_names[oid] for oid in all_oids]}]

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
        n_slots = max(len(fil_colors), len(fil_types), max_used_slot)
        colours = []
        for s in range(1, n_slots + 1):
            hx = _norm_hex(fil_colors[s - 1]) if s <= len(fil_colors) else ""
            mat = str(fil_types[s - 1]).strip() if s <= len(fil_types) and fil_types[s - 1] else "PLA"
            colours.append({
                "slot": s,
                "hex": hx,
                "material": mat,
                "objects": slot_objects.get(s, []),
            })

        printer = str(cfg.get("printer_settings_id") or cfg.get("printer_model") or "").strip()
        return {
            "slicer": _detect_slicer(app_str, cfg),
            "printer": printer,
            "nozzle": _parse_nozzle(cfg, printer),
            "plates": plates,
            "colours": colours,
            "settings": _extract_changed_settings(cfg),
        }


def _spool_summary(row: dict) -> dict:
    out = {k: row.get(k, "") for k in ("colour", "hex", "material", "finish", "brand", "status")}
    if row.get("spoolman_id") is not None:
        out["spoolman_id"] = row["spoolman_id"]
    elif row.get("line") is not None:
        out["line"] = row["line"]
    return out


def _target_filament_profile(target: dict, material: str) -> str:
    target = target if isinstance(target, dict) else {}
    by_mat = target.get("filament_profiles")
    if isinstance(by_mat, dict):
        for k, v in by_mat.items():
            if str(k).strip().upper() == material.upper() and str(v or "").strip():
                return str(v).strip()
    fp = str(target.get("filament_profile") or "").strip()
    if fp:
        return fp
    printer = str(target.get("printer_profile") or target.get("printer") or "").strip()
    return f"Generic {material} @{printer}" if printer else f"Generic {material}"


def propose_mapping(project: dict, rows, target: dict = None, overrides: dict = None) -> list[dict]:
    """Propose one filament per colour slot: same material, spools on hand first
    (open before sealed, then nearest colour, matching spoolmatch.py's ranking idea).

    Any slot can be overridden via `overrides` ({slot: {...}}) or by editing the returned
    list before passing it to `convert()`.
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

    proposed = []
    for entry in (project.get("colours") or []):
        slot = int(entry["slot"])
        src_hex = _norm_hex(entry.get("hex")) or "#B0B6BE"
        mat = str(entry.get("material") or "PLA").strip() or "PLA"
        mat_up = mat.upper()
        default_prof = _target_filament_profile(target, mat)

        if slot in ov_map and isinstance(ov_map[slot], dict):
            ov = ov_map[slot]
            ov_spool = ov.get("spool")
            ov_hex = _norm_hex(ov.get("hex") or (ov_spool.get("hex") if isinstance(ov_spool, dict) else "")) or src_hex
            ov_mat = str(ov.get("material") or (ov_spool.get("material") if isinstance(ov_spool, dict) else "") or mat).strip()
            proposed.append({
                "slot": slot,
                "target_slot": int(ov.get("target_slot") or slot),
                "hex": ov_hex,
                "material": ov_mat,
                "filament_profile": str(ov.get("filament_profile") or _target_filament_profile(target, ov_mat)).strip(),
                "spool": _spool_summary(ov_spool) if isinstance(ov_spool, dict) else None,
                "reason": str(ov.get("reason") or "chosen by you").strip(),
            })
            continue

        candidates = []
        for r in rows:
            if not spoolmatch.usable(r):
                continue
            if str(r.get("material") or "").strip().upper() != mat_up:
                continue
            d = spoolmatch.hexdist(r.get("hex"), src_hex)
            candidates.append(((0 if spoolmatch.is_open(r) else 1, round(d, 3)), d, r))
        candidates.sort(key=lambda x: x[0])

        if candidates:
            key, d, best = candidates[0]
            open_flag = key[0] == 0
            if open_flag:
                how = "exact colour" if d == 0 else ("nearest colour" if d <= 80 else "closest colour on hand")
                reason = f"{mat}, open spool, {how}"
            else:
                how = "exact colour" if d == 0 else ("nearest colour" if d <= 80 else "closest colour on hand")
                reason = f"{mat}, sealed spool (no open one on hand), {how}"
            chosen_hex = _norm_hex(best.get("hex")) or src_hex
            proposed.append({
                "slot": slot,
                "target_slot": slot,
                "hex": chosen_hex,
                "material": mat,
                "filament_profile": default_prof,
                "spool": _spool_summary(best),
                "reason": reason,
            })
        else:
            proposed.append({
                "slot": slot,
                "target_slot": slot,
                "hex": src_hex,
                "material": mat,
                "filament_profile": default_prof,
                "spool": None,
                "reason": f"no {mat} spool on hand; kept original colour with target profile",
            })
    return proposed


def default_out_path(path: str, target: dict) -> str:
    """Default output path beside the original: `<name> (for <printer>).3mf`."""
    target = target if isinstance(target, dict) else {}
    printer = _strip_nozzle(target.get("printer") or target.get("printer_profile") or "converted")
    safe_printer = _SAFE_NAME_RE.sub("", printer).strip().lstrip(".") or "converted"
    folder = os.path.dirname(os.path.abspath(path))
    stem, ext = os.path.splitext(os.path.basename(path))
    ext = ext or ".3mf"
    return os.path.join(folder, f"{stem} (for {safe_printer}){ext}")


def _unique_out_path(candidate: str, forbid: str) -> str:
    """Return a path that does not exist and is not `forbid` (never overwrites)."""
    cand = os.path.abspath(candidate)
    forbid_abs = os.path.abspath(forbid)
    if cand != forbid_abs and not os.path.exists(cand):
        return cand
    stem, ext = os.path.splitext(cand)
    i = 2
    while True:
        alt = f"{stem} ({i}){ext}"
        if alt != forbid_abs and not os.path.exists(alt):
            return alt
        i += 1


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


def _rewrite_model_settings(raw: bytes, slot_map: dict[int, int]) -> bytes:
    """Remap `<metadata key="extruder" value="..."/>` in Metadata/model_settings.config."""
    root = ET.fromstring(raw)
    for md in root.iter("metadata"):
        if md.get("key") == "extruder" and md.get("value"):
            try:
                old = int(md.get("value"))
                if old in slot_map:
                    md.set("value", str(slot_map[old]))
            except ValueError:
                pass
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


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
    out = []
    for i, item in enumerate(mapping, 1):
        slot = int(item.get("slot") or i)
        tgt_slot = int(item.get("target_slot") or slot)
        mat = str(item.get("material") or "PLA").strip() or "PLA"
        hx = _norm_hex(item.get("hex")) or "#B0B6BE"
        prof = str(item.get("filament_profile") or _target_filament_profile(target, mat)).strip()
        out.append({
            "slot": slot,
            "target_slot": tgt_slot,
            "hex": hx,
            "material": mat,
            "filament_profile": prof,
            "spool": item.get("spool"),
            "reason": str(item.get("reason") or ""),
        })
    return out


def convert(path: str, target: dict, mapping=None, out_path: str = None, base_config: dict = None) -> dict:
    """Write a converted copy of an Orca-family 3MF beside the original and return a report.

    `target` is a dict:
      - printer: target printer name (e.g. "Snapmaker U1 (0.4 nozzle)")
      - nozzle: target nozzle diameter in mm (e.g. 0.4)
      - printer_profile: target printer preset name (defaults to `printer`)
      - filament_profile: default target filament preset name (and optional `filament_profiles` by material)
      - process_profile: optional target process preset name
    `base_config`: optional full Orca `project_settings.config` dict (e.g. from the watcher's
    profiles/<profile>.json) to layer the converted project settings onto.
    """
    if not isinstance(target, dict):
        raise ConvertError("target must be a dict describing the target printer and profiles.")

    project = read_project(path)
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

    # Classify changed settings using app/profiles.py's known keys (no second mapping).
    kept = {}
    skipped = []
    for k, v in (project.get("settings") or {}).items():
        if k in _STRUCTURAL_KEYS:
            continue
        if _is_printer_tuned(k):
            if same_machine:
                kept[k] = v
            else:
                skipped.append({
                    "key": k,
                    "value": v,
                    "reason": _skip_reason(k, same_machine, same_printer and not same_nozzle),
                })
        elif k in _KNOWN_KEYS:
            kept[k] = v
        else:
            skipped.append({
                "key": k,
                "value": v,
                "reason": _skip_reason(k, same_machine, same_printer and not same_nozzle),
            })

    # Build slot remapping and target filament arrays.
    slot_map = {m["slot"]: m["target_slot"] for m in norm_mapping}
    remap_needed = any(src != dst for src, dst in slot_map.items())
    n_out = max([m["target_slot"] for m in norm_mapping] + [len(norm_mapping), 1])

    fil_colours = ["#B0B6BE"] * n_out
    fil_types = ["PLA"] * n_out
    fil_profiles = [_target_filament_profile(target, "PLA")] * n_out
    for m in norm_mapping:
        idx = m["target_slot"] - 1
        fil_colours[idx] = m["hex"]
        fil_types[idx] = m["material"]
        fil_profiles[idx] = m["filament_profile"]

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

    new_cfg["different_settings_to_system"] = [";".join(sorted(kept.keys()))] + [""] * (n_out + 1)

    # Pick a non-overwriting output path and write atomically.
    raw_out = out_path if out_path else default_out_path(path, target)
    final_out = _unique_out_path(raw_out, forbid=path)
    out_dir = os.path.dirname(final_out) or "."
    os.makedirs(out_dir, exist_ok=True)

    dropped_files = []
    fd, tmp_path = tempfile.mkstemp(prefix=".convert3mf-", suffix=".tmp", dir=out_dir)
    os.close(fd)
    try:
        with zipfile.ZipFile(path, "r") as zin, \
             zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
            for info in zin.infolist():
                name = info.filename
                if _should_drop_entry(name):
                    if name.lower() != "metadata/project_settings.config":
                        dropped_files.append(name)
                    continue
                data = zin.read(name)
                if remap_needed:
                    if name.lower() == "metadata/model_settings.config":
                        data = _rewrite_model_settings(data, slot_map)
                    elif name.lower().endswith(".model"):
                        data = _rewrite_model_paint(data, slot_map)
                zout.writestr(name, data)
            zout.writestr("Metadata/project_settings.config", json.dumps(new_cfg, indent=1))
        os.replace(tmp_path, final_out)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise

    return {
        "source": os.path.abspath(path),
        "out_path": final_out,
        "slicer": project["slicer"],
        "source_printer": project["printer"],
        "source_nozzle": project["nozzle"],
        "target_printer": target_printer,
        "target_nozzle": target_nozzle,
        "same_machine": same_machine,
        "plates": len(project["plates"]),
        "mapping": norm_mapping,
        "kept": kept,
        "skipped": skipped,
        "dropped_files": dropped_files,
    }
