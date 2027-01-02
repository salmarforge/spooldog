"""Choose a spool and a filament profile for each colour of a 3MF project."""
import re

import spoolmatch
from convert_read import FINISH_PATTERNS, extract_finish, norm_hex


def packed_slot_order(project: dict) -> dict[int, int]:
    """Map each used 1-based source slot to its packed 1-based target head in original order."""
    order = {}
    nxt = 0
    for entry in (project.get("colours") or []):
        if entry.get("used", True):
            nxt += 1
            order[int(entry["slot"])] = nxt
    return order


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


def infer_material_from_profile(profile_name: str) -> str:
    for mat in _KNOWN_MATERIALS:
        if _material_in_name(mat, profile_name):
            return mat
    return ""


def resolve_filament_profile(target: dict, material: str) -> tuple[str, bool, str]:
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
            base_mat = infer_material_from_profile(fp)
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


def target_filament_profile(target: dict, material: str) -> str:
    return resolve_filament_profile(target, material)[0]


def append_note(reason: str, note: str) -> str:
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


def _row_finish(row: dict) -> str:
    """Normalised finish of a spool row for converter ranking; '' when unknown."""
    raw = str(row.get("finish") or "").strip()
    if raw:
        known = extract_finish(raw)
        return known or raw.lower()
    return extract_finish(row.get("colour"))


_EFFECT_FINISHES = frozenset(name for _pat, name in FINISH_PATTERNS) - {"matte"}


def shown_finish(row: dict) -> str:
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

    used_order = packed_slot_order(project)
    proposed = []
    for entry in (project.get("colours") or []):
        slot = int(entry["slot"])
        src_hex = norm_hex(entry.get("hex")) or "#B0B6BE"
        mat = str(entry.get("material") or "PLA").strip() or "PLA"
        finish = str(entry.get("finish") or "").strip()
        used = bool(entry.get("used", True))
        packed_slot = used_order.get(slot)
        default_prof, default_ok, default_note = resolve_filament_profile(target, mat)

        if slot in ov_map and isinstance(ov_map[slot], dict):
            ov = ov_map[slot]
            ov_spool = ov.get("spool")
            ov_hex = norm_hex(ov.get("hex") or (ov_spool.get("hex") if isinstance(ov_spool, dict) else "")) or src_hex
            ov_mat = str(ov.get("material") or (ov_spool.get("material") if isinstance(ov_spool, dict) else "") or mat).strip()
            ov_finish = str(ov.get("finish") if "finish" in ov else finish).strip()
            if str(ov.get("filament_profile") or "").strip():
                ov_prof = str(ov.get("filament_profile")).strip()
                ov_ok = bool(ov.get("profile_ok", True))
                ov_note = ""
            else:
                ov_prof, ov_ok, ov_note = resolve_filament_profile(target, ov_mat)
            ov_reason = str(ov.get("reason") or "chosen by you").strip()
            if not ov_ok and ov_note:
                ov_reason = append_note(ov_reason, ov_note)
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
                reason = append_note(reason, default_note)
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
                reason = append_note(reason, default_note)
            chosen_hex = norm_hex(best.get("hex")) or src_hex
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
                reason = append_note(f"no {mat} spool on hand; kept original colour", default_note)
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


def normalize_mapping(project: dict, target: dict, mapping) -> list[dict]:
    if mapping is None:
        return propose_mapping(project, [], target)
    if isinstance(mapping, dict):
        return propose_mapping(project, [], target, overrides=mapping)
    used_order = packed_slot_order(project)
    src_finish = {int(c["slot"]): str(c.get("finish") or "").strip() for c in (project.get("colours") or [])}
    out = []
    for i, item in enumerate(mapping, 1):
        slot = int(item.get("slot") or i)
        raw_tgt = item.get("target_slot")
        tgt_slot = int(raw_tgt) if raw_tgt else used_order.get(slot)
        mat = str(item.get("material") or "PLA").strip() or "PLA"
        finish = str(item.get("finish") if "finish" in item else src_finish.get(slot, "")).strip()
        hx = norm_hex(item.get("hex")) or "#B0B6BE"
        res_prof, res_ok, res_note = resolve_filament_profile(target, mat)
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
            reason = append_note(reason, prof_note)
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
