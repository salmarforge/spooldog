"""Write a converted copy of a 3MF project for another printer. Never modifies the original and never overwrites an
existing file."""
import copy
import errno
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET

import profiles
import prusa3mf
from convert_printers import fit_check, target_heads
from convert_read import (
    MODEL_SETTINGS_STRUCTURAL, PAINT_ATTR_RE, ConvertError, norm_printer, parse_slot_int, plate_instances,
    plate_number, read_project, strip_nozzle,
)
from convert_settings import KNOWN_KEYS, STRUCTURAL_KEYS, is_printer_tuned, skip_reason
from convert_spools import normalize_mapping, target_filament_profile
from names import clip_name
from parts3mf import HEX_LUT, ITEM, MAX_META_BYTES, MAX_MODEL_BYTES, read_attrs, read_bounded

_SAFE_NAME_RE = re.compile(r'[\\/:*?"<>|]+')
_HEX_CHARS = "0123456789ABCDEF"


def remap_paint_color(raw_hex: bytes, slot_map: dict[int, int]) -> bytes:
    """Remap 1-based filament slots inside an Orca/Bambu paint_color hex string."""
    lut = HEX_LUT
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
    plates = sorted(((plate_number(pl, i), pl) for i, pl in enumerate(root.findall("plate"), 1)), key=lambda p: p[0])
    keep = [(old, pl) for old, (n, pl) in enumerate(plates) if n in wanted]
    moves = {}  # (object id, instance) -> (old plate index, new plate index)
    for new, (old, pl) in enumerate(keep):
        for key in plate_instances(pl):
            moves[key] = (old, new)

    seen, renumber, gone_items = {}, {}, set()

    def item(match):
        attrs = read_attrs(match.group(1))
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

    model = ITEM.sub(item, model)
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


def default_out_path(path: str, target: dict) -> str:
    """Default output path beside the original: `<name> (for <printer>).3mf`."""
    target = target if isinstance(target, dict) else {}
    printer = strip_nozzle(target.get("printer") or target.get("printer_profile") or "converted")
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
        number = parse_slot_int(info.get("id")) if info is not None else None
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
                elif k and k not in MODEL_SETTINGS_STRUCTURAL and not same_machine:
                    if is_printer_tuned(k) or "gcode" in k:
                        el.remove(md)
                        obj_skipped.append({
                            "key": f"{oname}: {k}",
                            "object": oname,
                            "setting": k,
                            "value": v,
                            "reason": skip_reason(k, same_machine, diff_nozzle),
                        })
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8"), obj_skipped


def _rewrite_model_paint(raw: bytes, slot_map: dict[int, int]) -> bytes:
    """Remap paint_color / slic3rpe:mmu_segmentation attributes in a .model file."""
    if b"paint_color" not in raw and b"mmu_segmentation" not in raw:
        return raw

    def repl(m):
        return m.group(1) + b'="' + remap_paint_color(m.group(2), slot_map) + b'"'

    return PAINT_ATTR_RE.sub(repl, raw)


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
    norm_mapping = normalize_mapping(project, target, mapping)

    target_printer = str(target.get("printer") or target.get("printer_profile") or "").strip()
    if not target_printer:
        raise ConvertError("target must specify a printer name or printer_profile.")
    target_printer_profile = str(target.get("printer_profile") or target_printer).strip()
    target_nozzle = profiles.clamp_nozzle(target.get("nozzle"), project["nozzle"] or 0.4)
    target_process_profile = str(target.get("process_profile") or "").strip()

    same_printer = bool(norm_printer(project["printer"]) and
                        norm_printer(project["printer"]) == norm_printer(target_printer))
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
        if k in STRUCTURAL_KEYS:
            continue
        if "gcode" in k:
            skipped.append({
                "key": k,
                "value": v,
                "reason": skip_reason(k, same_machine, same_printer and not same_nozzle),
            })
        elif is_printer_tuned(k):
            if same_machine:
                kept[k] = v
            else:
                skipped.append({
                    "key": k,
                    "value": v,
                    "reason": skip_reason(k, same_machine, same_printer and not same_nozzle),
                })
        elif k in machine_keys and not same_printer:
            skipped.append({
                "key": k,
                "value": v,
                "reason": "setting of the original printer; the target printer uses its own",
            })
        elif (k in base_config) if has_base else (k in KNOWN_KEYS):
            kept[k] = v
        else:
            skipped.append({
                "key": k,
                "value": v,
                "reason": skip_reason(k, same_machine, same_printer and not same_nozzle),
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
    fil_profiles = [target_filament_profile(target, "PLA")] * n_out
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

    fits, fit_note = fit_check(len(report_mapping), target, base_config)
    if not fits:
        heads = target.get("heads") if target.get("heads") is not None else target_heads(base_config)
        skipped.insert(0, {
            "key": "colours",
            "value": f"{len(report_mapping)} / {heads}",
            "reason": fit_note,
        })

    # Assemble Metadata/project_settings.config.
    new_cfg = copy.deepcopy(base_config) if isinstance(base_config, dict) else {}
    new_cfg["from"] = "project"
    new_cfg["printer_settings_id"] = target_printer_profile
    new_cfg["printer_model"] = strip_nozzle(target_printer) or target_printer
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
            raw_cfg = read_bounded(zf, "Metadata/project_settings.config", MAX_META_BYTES, ConvertError)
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
                read_bounded(zf, model_name, MAX_MODEL_BYTES, ConvertError),
                read_bounded(zf, settings_name, MAX_META_BYTES, ConvertError), wanted, source_bed, dest_bed)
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
                        raw = read_bounded(zin, name, MAX_META_BYTES, ConvertError)
                        for text in _height_notes(raw, wanted, len(numbers) > 1):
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
