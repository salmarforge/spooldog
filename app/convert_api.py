"""The converter's two answers: what is in a project and what would be chosen for it, and the copy itself."""
import errno
import os

import spoolmatch
from convert_printers import discover_targets, fit_check
from convert_read import BROKEN, DAMAGED, ConvertError, norm_hex, parse_slot_int, read_project
from convert_settings import describe_left_out
from convert_spools import append_note, packed_slot_order, propose_mapping, resolve_filament_profile, shown_finish
from convert_write import convert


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
        "hex": norm_hex(row.get("hex")),
        "material": str(row.get("material") or "").strip(),
        "finish": shown_finish(row),
        "open": bool(spoolmatch.is_open(row)),
    }


def check_writable(rel: str, disk_path: str) -> tuple[bool, str]:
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
            "hex": norm_hex(r.get("hex")),
            "finish": shown_finish(r),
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
    numbers = [parse_slot_int(v) for v in raw] if isinstance(raw, list) else []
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
    except BROKEN as e:
        return _damaged(rel, e)
    numbers = [p["n"] for p in proj["plates"]]
    if wanted is not None and not wanted <= set(numbers):
        return 400, {"error": "That project has no such plate."}

    targets, all_by_id = discover_targets()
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
    writable, _ro_msg = check_writable(rel, disk)
    used_count = sum(1 for c in (proj.get("colours") or []) if c.get("used", True))
    fits, fit_note = fit_check(used_count, selected, selected.get("base_config"))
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

    writable, ro_msg = check_writable(rel, disk)
    if not writable:
        return 409, {"error": "read_only", "message": ro_msg}

    wanted, err = _requested_plates(body)
    if err is not None:
        return err
    try:
        proj = read_project(disk, wanted, require_orca=True)
    except ConvertError as e:
        return 400, {"error": str(e)}
    except BROKEN as e:
        return _damaged(rel, e)
    numbers = [p["n"] for p in proj["plates"]]
    if wanted is not None and not wanted <= set(numbers):
        return 400, {"error": "That project has no such plate."}

    targets, all_by_id = discover_targets()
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
    used_order = packed_slot_order(proj)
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
            slot = parse_slot_int(item.get("slot"))
            if slot is None or slot not in src_by_slot:
                return 400, {"error": f"Unknown colour slot: {item.get('slot')}."}
            if slot in seen_slots:
                return 400, {"error": f"Colour slot {slot} is listed more than once."}
            seen_slots.add(slot)

            if slot in used_slots:
                tgt_slot = parse_slot_int(item.get("target_slot")) if "target_slot" in item else used_order.get(slot, slot)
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
                hx = norm_hex(req_hex)
                if not hx:
                    return 400, {"error": f"Invalid colour hex for slot {slot}."}
            else:
                hx = (norm_hex(spool_row.get("hex")) if spool_row else "") or norm_hex(src_c.get("hex")) or "#B0B6BE"

            src_finish = str(src_c.get("finish") or "").strip()
            prof, prof_ok, prof_note = resolve_filament_profile(selected, src_mat)
            if slot not in used_slots:
                reason = "not used by any object"
                if not prof_ok and prof_note:
                    reason = append_note(reason, prof_note)
                norm_by_slot[slot] = {
                    "slot": slot,
                    "target_slot": None,
                    "hex": norm_hex(src_c.get("hex")) or "#B0B6BE",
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
                    reason = append_note(reason, prof_note)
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
                prof, prof_ok, prof_note = resolve_filament_profile(selected, mat)
                reason = "not used by any object" if s not in used_slots else "kept colour"
                if not prof_ok and prof_note:
                    reason = append_note(reason, prof_note)
                norm_mapping.append({
                    "slot": s,
                    "target_slot": used_order.get(s) if s in used_slots else None,
                    "hex": norm_hex(c.get("hex")) or "#B0B6BE",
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
    except BROKEN as e:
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
