"""The printers a 3MF project can be converted for, from the slicing helper's profiles or the Setup page."""
import json
import os

import profiles
from convert_read import norm_printer, parse_nozzle, strip_nozzle
from convert_spools import infer_material_from_profile


def target_heads(cfg) -> int | None:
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


def fit_check(used_count: int, target: dict, base_config: dict | None = None) -> tuple[bool, str]:
    """Check whether `used_count` colours fit on `target`'s heads."""
    heads = target.get("heads") if isinstance(target, dict) else None
    if heads is None and isinstance(base_config, dict):
        heads = target_heads(base_config)
    if heads is None or used_count <= heads:
        return True, ""
    printer_label = strip_nozzle(
        (target.get("printer") or target.get("printer_profile") or "this printer")
        if isinstance(target, dict) else "this printer"
    ) or "this printer"
    return (
        False,
        f"This project uses {used_count} colours; the {printer_label} holds {heads}. "
        f"Convert keeps them, and the slicer will ask you to merge some.",
    )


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
    nozzle = parse_nozzle(cfg, printer) or 0.4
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
        fil_material = infer_material_from_profile(fil_profile)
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
        "heads": target_heads(cfg),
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
    mkey = (norm_printer(t["printer"]), round(float(t["nozzle"]), 2))
    # Support flat {material: profile_name} or nested {printer_label: {material: profile_name}}.
    flat = {k: v for k, v in extra.items() if isinstance(v, str)}
    if flat:
        _merge_filament_map(t["filament_profiles"], flat)
    for k, v in extra.items():
        if not isinstance(v, dict):
            continue
        k_nozzle = parse_nozzle({}, k)
        k_printer = norm_printer(k)
        if k == t["printer"] or k == t["printer_profile"] or k == t["id"]:
            _merge_filament_map(t["filament_profiles"], v)
        elif k_printer == mkey[0] and (k_nozzle is None or abs(float(k_nozzle) - mkey[1]) < 1e-3):
            _merge_filament_map(t["filament_profiles"], v)


def discover_targets() -> tuple[list[dict], dict[str, dict]]:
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
        mkey = (norm_printer(t["printer"]), round(float(t["nozzle"]), 2))
        pool = merged_fil_by_machine.setdefault(mkey, {})
        _merge_filament_map(pool, t["filament_profiles"])
        if mkey not in by_machine:
            by_machine[mkey] = t
    for t in ordered:
        mkey = (norm_printer(t["printer"]), round(float(t["nozzle"]), 2))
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
