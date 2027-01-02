"""The changed settings of a 3MF project: which ones go along to another printer, and the left-out ones in words."""
import re

import profiles

# Portable and printer-tuned Orca keys derived directly from app/profiles.py (no second mapping).
_MATH_KEYS = frozenset(profiles.computed_math(0.4, 0.2).keys())
_UNIVERSAL_KEYS = frozenset(profiles.resolve("fine")["settings"].keys()) - _MATH_KEYS
_OPTIONAL_KEYS = frozenset(okey for _pkey, okey, *_ in profiles.OPTIONAL_NUMBERS)
KNOWN_KEYS = _UNIVERSAL_KEYS | _MATH_KEYS | _OPTIONAL_KEYS

# Keys that are rebuilt for the target printer/filaments rather than carried as changed settings.
STRUCTURAL_KEYS = frozenset({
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


def extract_changed_settings(cfg: dict) -> tuple[dict, set[str]]:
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
            if k not in STRUCTURAL_KEYS and k in cfg:
                out[k] = cfg[k]
                proc_set.add(k)
        for k in mach_keys:
            if k not in STRUCTURAL_KEYS and k in cfg:
                out[k] = cfg[k]
                if k not in proc_set:
                    machine_set.add(k)
        return out, machine_set
    out = {}
    for k, v in cfg.items():
        if k in STRUCTURAL_KEYS:
            continue
        if isinstance(v, list) and k not in KNOWN_KEYS:
            continue
        out[k] = v
    return out, set(out.keys())


def is_printer_tuned(key: str) -> bool:
    """True when a setting is tuned to a specific printer and nozzle (speeds, line widths,
    layer heights, hole/contour/elephant-foot compensation, accelerations, flow/temps)."""
    if key in _MATH_KEYS or key in _FILAMENT_THERMAL_KEYS:
        return True
    if any(tok in key for tok in ("speed", "line_width", "layer_height", "layer_print_height",
                                  "compensation", "accel", "jerk", "retraction", "z_hop")):
        return True
    return False


def skip_reason(key: str, same_machine: bool, diff_nozzle: bool) -> str:
    if "gcode" in key:
        return "machine-specific G-code; replaced by the target printer"
    if is_printer_tuned(key):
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
