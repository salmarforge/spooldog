"""Writes finished nameplates as a 3MF: one tag, or many laid out on as many plates of the printer as they need."""
import json
import math
from xml.sax.saxutils import escape as _xml_escape
import zipfile

import numpy as np

_BATCH_GAP_MM = 3.0
_BATCH_EDGE_MARGIN_MM = 5.0
FALLBACK_BED_MM = (220.0, 220.0)
DEFAULT_NOZZLE_MM = 0.4
_MIN_NOZZLE_MM = 0.1
_MAX_NOZZLE_MM = 2.0


# ---------------------------------------------------------------- Core-spec 3MF writer

_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml" />
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml" />
</Types>
"""
_RELS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" />
</Relationships>
"""


def _mesh_xml(verts: np.ndarray, tris: np.ndarray) -> str:
    corners = '          <vertex x="%.4f" y="%.4f" z="%.4f" />\n' * len(verts) % tuple(verts.ravel().tolist())
    faces = '          <triangle v1="%d" v2="%d" v3="%d" />\n' * len(tris) % tuple(tris.ravel().tolist())
    return ("      <mesh>\n        <vertices>\n" + corners + "        </vertices>\n        <triangles>\n" + faces
            + "        </triangles>\n      </mesh>")


def _custom_gcode_per_layer_xml(swaps, plates: int = 1) -> str:
    """The filament swap for each plate of the project: the slicer keeps these per plate, so a plate not listed gets none."""
    layers = ""
    for top_z_mm, colour_hex in swaps:
        z_str = f"{float(top_z_mm):.4f}".rstrip("0")
        if z_str.endswith("."):
            z_str += "0"
        layers += f'    <layer top_z="{z_str}" type="0" extruder="2" color="{colour_hex}" extra="" gcode="color_change"/>\n'
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<custom_gcodes_per_layer>\n"
        + "".join(
            "  <plate>\n"
            f'    <plate_info id="{n}"/>\n'
            f'{layers}'
            '    <mode value="SingleExtruder"/>\n'
            "  </plate>\n"
            for n in range(1, plates + 1)
        ) +
        "</custom_gcodes_per_layer>\n"
    )


def write_3mf(item: dict, colours: dict, colour_change: bool, path: str) -> None:
    """One nameplate as a core-spec 3MF with an object for each colour.

    With colour_change it also carries Orca-family Metadata/custom_gcode_per_layer.xml, so the swap comes
    before the first layer above the plate."""
    plate_col, text_col, behind_col = colours["plate"], colours["text"], colours["outline"]
    plate_mm = item["plate_mm"]
    plate_verts, plate_tris = item["bodies"]["plate"]
    text_verts, text_tris = item["bodies"]["text"]
    behind = item["bodies"].get("outline")

    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        "  <resources>\n"
        '    <basematerials id="1">\n'
        f'      <base name="Plate" displaycolor="{plate_col}FF" />\n'
        f'      <base name="Text" displaycolor="{text_col}FF" />\n'
        + (f'      <base name="Outline" displaycolor="{behind_col}FF" />\n' if behind else "") +
        "    </basematerials>\n"
        '    <object id="2" type="model" name="Plate" pid="1" pindex="0">\n'
        + _mesh_xml(plate_verts, plate_tris)
        + "\n    </object>\n"
        '    <object id="3" type="model" name="Text" pid="1" pindex="1">\n'
        + _mesh_xml(text_verts, text_tris)
        + "\n    </object>\n"
        + ('    <object id="4" type="model" name="Outline" pid="1" pindex="2">\n' + _mesh_xml(*behind)
           + "\n    </object>\n" if behind else "") +
        "  </resources>\n"
        "  <build>\n"
        '    <item objectid="2" />\n'
        '    <item objectid="3" />\n'
        + ('    <item objectid="4" />\n' if behind else "") +
        "  </build>\n"
        "</model>\n"
    )

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _RELS_XML)
        zf.writestr("3D/3dmodel.model", model_xml)
        if colour_change:
            # Strictly above the built plate (below any real layer height) so Orca matches the first text layer, not the plate's top layer.
            swaps = [(plate_mm + 0.01, behind_col), (item["outline_top_mm"] + 0.01, text_col)] if behind \
                else [(plate_mm + 0.01, text_col)]
            zf.writestr("Metadata/custom_gcode_per_layer.xml", _custom_gcode_per_layer_xml(swaps))


# ---------------------------------------------------------------- The printer's bed

def nozzle_mm_from_spec(value):
    """Read spec['nozzle_mm'] when given, else None so callers can use a printer profile."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        val = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return max(_MIN_NOZZLE_MM, min(val, _MAX_NOZZLE_MM))


def parse_printable_area(cfg) -> tuple[float, float, float, float] | None:
    """Return (bed_w, bed_d, min_x, min_y) from an Orca/Prusa profile dict, or None if absent."""
    if not isinstance(cfg, dict):
        return None
    raw = cfg.get("printable_area") or cfg.get("bed_shape")
    if isinstance(raw, str):
        pts = [p.strip() for p in raw.split(",") if p.strip()]
    elif isinstance(raw, list):
        pts = [str(p).strip() for p in raw if str(p).strip()]
    else:
        return None
    xs, ys = [], []
    for pt in pts:
        if "x" not in pt and "X" not in pt:
            continue
        sep = "x" if "x" in pt else "X"
        parts = pt.split(sep, 1)
        try:
            x = float(parts[0].strip())
            y = float(parts[1].strip())
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            xs.append(x)
            ys.append(y)
    if len(xs) < 2:
        return None
    w = max(xs) - min(xs)
    d = max(ys) - min(ys)
    if w <= 1.0 or d <= 1.0:
        return None
    return round(w, 4), round(d, 4), round(min(xs), 4), round(min(ys), 4)


def resolve_printer_bed(printer_id=None) -> tuple[dict | None, str | None]:
    """Resolve printer bed dimensions from the printer profiles the converter knows."""
    import convert_printers
    import convert_read

    targets, all_by_id = convert_printers.discover_targets()
    req = str(printer_id or "").strip()
    if req:
        selected = all_by_id.get(req)
        if selected is None:
            req_low = req.lower()
            for t in list(targets) + list(all_by_id.values()):
                if str(t.get("id") or "").lower() == req_low or str(t.get("printer") or "").lower() == req_low:
                    selected = t
                    break
        if selected is None:
            return None, f"Unknown printer '{req}'."
    else:
        selected = next((t for t in targets if t.get("default")), targets[0])

    parsed = parse_printable_area(selected.get("base_config"))
    if parsed is not None:
        bed_w, bed_d, bx0, by0 = parsed
        bed_known = True
    else:
        bed_w, bed_d = FALLBACK_BED_MM
        bx0, by0 = 0.0, 0.0
        bed_known = False

    nozzle_mm = nozzle_mm_from_spec(selected.get("nozzle")) or nozzle_mm_from_spec(
        convert_read.parse_nozzle(selected.get("base_config") or {}, selected.get("printer"))
    )

    return {
        "id": selected["id"],
        "printer": selected["printer"],
        "bed_mm": [bed_w, bed_d],
        "bed_origin": [bx0, by0],
        "bed_known": bed_known,
        "nozzle_mm": nozzle_mm,
        "base_config": selected.get("base_config"),
    }, None


# ---------------------------------------------------------------- Nesting & multi-plate 3MF

def _maxrects_pack_plate(
    remaining: list[dict],
    pad_w: float,
    pad_h: float,
    gap_mm: float,
    heuristic: str,
) -> tuple[list[tuple[dict, float, float, float, float, bool]], list[dict]]:
    """Pack as many items as possible from `remaining` onto one padded plate [0, pad_w] x [0, pad_h].

    Returns (placements, unplaced) where each placement is (item, bx, by, w_placed, h_placed, rotated)
    in usable-bed-local coordinates (origin at x_min, y_min).
    """
    eps = 1e-6
    free = [(0.0, 0.0, pad_w, pad_h)]
    placements = []
    unplaced = []

    for it in remaining:
        rw = it["w"] + gap_mm
        rh = it["h"] + gap_mm
        best = None
        for fx, fy, fw, fh in free:
            cands = ((rw, rh, False), (rh, rw, True)) if abs(rw - rh) > eps else ((rw, rh, False),)
            for pw, ph, rot in cands:
                if pw <= fw + eps and ph <= fh + eps:
                    rem_s = min(fw - pw, fh - ph)
                    rem_l = max(fw - pw, fh - ph)
                    rot_pen = 1 if rot else 0
                    if heuristic == "bssf":
                        score = (rem_s, rem_l, fy, fx, rot_pen)
                    elif heuristic == "blsf":
                        score = (rem_l, rem_s, fy, fx, rot_pen)
                    else:  # "baf"
                        score = (fw * fh - pw * ph, rem_s, fy, fx, rot_pen)
                    if best is None or score < best[0]:
                        best = (score, fx, fy, pw, ph, rot)
        if best is None:
            unplaced.append(it)
            continue

        _, bx, by, pw, ph, rot = best
        new_free = []
        bx2, by2 = bx + pw, by + ph
        for fx, fy, fw, fh in free:
            fx2, fy2 = fx + fw, fy + fh
            if bx >= fx2 - eps or bx2 <= fx + eps or by >= fy2 - eps or by2 <= fy + eps:
                new_free.append((fx, fy, fw, fh))
                continue
            if bx > fx + eps:
                new_free.append((fx, fy, bx - fx, fh))
            if bx2 < fx2 - eps:
                new_free.append((bx2, fy, fx2 - bx2, fh))
            if by > fy + eps:
                new_free.append((fx, fy, fw, by - fy))
            if by2 < fy2 - eps:
                new_free.append((fx, by2, fw, fy2 - by2))

        # Prune free rectangles contained inside another free rectangle
        pruned = []
        n = len(new_free)
        for i in range(n):
            ax, ay, aw, ah = new_free[i]
            ax2, ay2 = ax + aw, ay + ah
            contained = False
            for j in range(n):
                if i == j:
                    continue
                cx, cy, cw, ch = new_free[j]
                cx2, cy2 = cx + cw, cy + ch
                if ax >= cx - eps and ay >= cy - eps and ax2 <= cx2 + eps and ay2 <= cy2 + eps:
                    if i > j or not (cx >= ax - eps and cy >= ay - eps and cx2 <= ax2 + eps and cy2 <= ay2 + eps):
                        contained = True
                        break
            if not contained:
                pruned.append(new_free[i])
        free = pruned
        placements.append((it, bx, by, pw - gap_mm, ph - gap_mm, rot))

    return placements, unplaced


def _pinwheel_pack_plate(
    remaining: list[dict],
    pad_w: float,
    pad_h: float,
    gap_mm: float,
) -> tuple[list[tuple[dict, float, float, float, float, bool]], list[dict]]:
    """Four-quadrant pinwheel packing for long narrow plates that exceed half the bed width/depth."""
    if not remaining:
        return [], []
    eps = 1e-6
    l_max = max(max(it["w"], it["h"]) + gap_mm for it in remaining)
    if l_max <= min(pad_w, pad_h) * 0.5 + eps or l_max >= min(pad_w, pad_h) - eps:
        return [], list(remaining)

    # Disjoint corner strips: cap_x <= min(pad_w - l_max, pad_w/2), cap_y <= min(pad_h - l_max, pad_h/2)
    cap_x = min(pad_w - l_max, pad_w * 0.5)
    cap_y = min(pad_h - l_max, pad_h * 0.5)
    if cap_x <= eps or cap_y <= eps:
        return [], list(remaining)

    placements = []
    unplaced = []
    y0, x1, y2, x3 = 0.0, pad_w, pad_h, 0.0
    for it in remaining:
        rw = it["w"] + gap_mm
        rh = it["h"] + gap_mm
        if rw >= rh:
            hw, hh, hrot = rw, rh, False
        else:
            hw, hh, hrot = rh, rw, True
        vw, vh, vrot = hh, hw, not hrot

        if hw <= l_max + eps and y0 + hh <= cap_y + eps:
            placements.append((it, 0.0, y0, hw - gap_mm, hh - gap_mm, hrot))
            y0 += hh
        elif vh <= l_max + eps and x1 - vw >= pad_w - cap_x - eps:
            x1 -= vw
            placements.append((it, x1, 0.0, vw - gap_mm, vh - gap_mm, vrot))
        elif hw <= l_max + eps and y2 - hh >= pad_h - cap_y - eps:
            y2 -= hh
            placements.append((it, pad_w - hw, y2, hw - gap_mm, hh - gap_mm, hrot))
        elif vh <= l_max + eps and x3 + vw <= cap_x + eps:
            placements.append((it, x3, pad_h - vh, vw - gap_mm, vh - gap_mm, vrot))
            x3 += vw
        else:
            unplaced.append(it)
    return placements, unplaced


def _plate_pack_key(placements: list[tuple[dict, float, float, float, float, bool]]) -> tuple:
    """Rank candidate packings for one plate (higher is better): more items, more area, fewer rotations, tighter span."""
    if not placements:
        return (0, 0.0, 0, 0.0)
    area = sum(it["w"] * it["h"] for it, *_ in placements)
    rot_count = sum(1 for *_, rot in placements if rot)
    max_x = max(bx + pw for _, bx, _, pw, _, _ in placements)
    max_y = max(by + ph for _, _, by, _, ph, _ in placements)
    return (len(placements), round(area, 2), -rot_count, -round(max_x * max_y, 2))


def _nest_items(
    items: list[dict],
    bed_mm: tuple[float, float],
    bed_origin: tuple[float, float] = (0.0, 0.0),
    gap_mm: float = _BATCH_GAP_MM,
    edge_margin_mm: float = _BATCH_EDGE_MARGIN_MM,
) -> tuple[list[list[tuple[dict, float, float, bool]]] | None, str | None]:
    """2D-pack items (with 90-degree rotation when it fits more) onto as few plates as needed.

    Returns (plates, error) where each plate is a list of (item, center_x, center_y, rotated)
    in plate-local coordinates inside [bed_x0 + edge_margin, bed_x0 + bed_w - edge_margin] x
    [bed_y0 + edge_margin, bed_y0 + bed_d - edge_margin].
    """
    bed_w, bed_d = float(bed_mm[0]), float(bed_mm[1])
    bx0, by0 = float(bed_origin[0]), float(bed_origin[1])
    x_min = bx0 + edge_margin_mm
    x_max = bx0 + bed_w - edge_margin_mm
    y_min = by0 + edge_margin_mm
    y_max = by0 + bed_d - edge_margin_mm
    usable_w = x_max - x_min
    usable_d = y_max - y_min
    if usable_w <= 0.0 or usable_d <= 0.0:
        return None, f"Printer bed ({bed_w:g} × {bed_d:g} mm) is too small for nesting."

    for it in items:
        w, h = it["w"], it["h"]
        fits_normal = w <= usable_w + 1e-6 and h <= usable_d + 1e-6
        fits_rot = h <= usable_w + 1e-6 and w <= usable_d + 1e-6
        if not (fits_normal or fits_rot):
            return None, (
                f"Nameplate '{it['label']}' ({w:.1f} × {h:.1f} mm) "
                f"is larger than the usable printer bed ({usable_w:.1f} × {usable_d:.1f} mm)."
            )

    pad_w = usable_w + gap_mm
    pad_h = usable_d + gap_mm
    remaining = sorted(items, key=lambda it: (-max(it["w"], it["h"]), -min(it["w"], it["h"]), it["index"]))
    plates = []

    while remaining:
        best_pl = None
        best_rem = None
        best_key = None
        for heuristic in ("bssf", "blsf", "baf"):
            pl, rem = _maxrects_pack_plate(remaining, pad_w, pad_h, gap_mm, heuristic)
            key = _plate_pack_key(pl)
            if best_key is None or key > best_key:
                best_pl, best_rem, best_key = pl, rem, key

        pw_pl, pw_rem = _pinwheel_pack_plate(remaining, pad_w, pad_h, gap_mm)
        if pw_pl:
            pw_key = _plate_pack_key(pw_pl)
            if pw_key > best_key:
                best_pl, best_rem, best_key = pw_pl, pw_rem, pw_key

        if not best_pl:
            it = remaining[0]
            return None, (
                f"Nameplate '{it['label']}' ({it['w']:.1f} × {it['h']:.1f} mm) "
                f"could not be placed on the printer bed ({usable_w:.1f} × {usable_d:.1f} mm)."
            )

        plates.append([
            (it, round(x_min + bx + pw * 0.5, 4), round(y_min + by + ph * 0.5, 4), rot)
            for it, bx, by, pw, ph, rot in best_pl
        ])
        remaining = best_rem

    return plates, None


def _plate_origin(plate_index: int, plate_count: int, bed_w: float, bed_d: float) -> tuple[float, float]:
    """Orca / Bambu Studio world origin for 0-based plate `plate_index` (PartPlateList::compute_origin).

    Plates sit on a grid with `cols = ceil(sqrt(plate_count))` and a 1/5 bed gap
    (`LOGICAL_PART_PLATE_GAP = 1/5`): origin_x = col * bed_w * 1.2, origin_y = -row * bed_d * 1.2.
    """
    cols = max(1, math.ceil(math.sqrt(max(1, plate_count))))
    row = plate_index // cols
    col = plate_index % cols
    return col * bed_w * 1.2, -row * bed_d * 1.2


def write_batch_3mf(items: list, bed: dict, colours: dict, colour_change: bool, path: str) -> dict:
    """Lay finished nameplates out on as many plates of the printer as they need: one Orca-family multi-plate 3MF."""
    bed_mm, bed_origin = bed["bed_mm"], bed["bed_origin"]
    plate_col, text_col = colours["plate"], colours["text"]
    behind_col = colours["outline"] if any(it["bodies"].get("outline") for it in items) else ""
    warnings = [] if bed["bed_known"] else [
        f"No printer bed size found in profiles; using {bed_mm[0]:g} × {bed_mm[1]:g} mm."]
    built_plate_mm = max(it["plate_mm"] for it in items)
    outline_top = max(it["outline_top_mm"] for it in items)
    built_items, name_counts = [], {}
    for idx, it in enumerate(items):
        label = it["name"] or f"Nameplate {idx + 1}"
        cnt = name_counts[label] = name_counts.get(label, 0) + 1
        pv = it["bodies"]["plate"][0]
        built_items.append({
            "index": idx,
            "label": label,
            "obj_name": label if cnt == 1 else f"{label} ({cnt})",
            "w": float(np.ptp(pv[:, 0])),
            "h": float(np.ptp(pv[:, 1])),
            "plate_body": it["bodies"]["plate"],
            "text_body": it["bodies"]["text"],
            "outline_body": it["bodies"].get("outline"),
        })

    plates, nest_err = _nest_items(
        built_items,
        (bed_mm[0], bed_mm[1]),
        (bed_origin[0], bed_origin[1]),
        gap_mm=_BATCH_GAP_MM,
        edge_margin_mm=_BATCH_EDGE_MARGIN_MM,
    )
    if nest_err is not None:
        raise ValueError(nest_err)

    # Assemble 3D/3dmodel.model and Metadata/model_settings.config
    objects = []         # (first line, corners, triangles), or the finished lines of an assembly
    build_items = []
    ms_objects = []
    ms_plates = []

    bx0, by0 = float(bed_origin[0]), float(bed_origin[1])
    bw, bd = float(bed_mm[0]), float(bed_mm[1])
    plate_count = len(plates)

    next_id = 2
    identify_id = 1
    for p_zero, placements in enumerate(plates):
        p_idx = p_zero + 1
        origin_x, origin_y = _plate_origin(p_zero, plate_count, bw, bd)
        plate_instances = []
        for it, cx, cy, rotated in placements:
            plate_part_id = next_id
            text_part_id = next_id + 1
            asm_id = next_id + 2
            behind = it["outline_body"]
            behind_id = next_id + 3
            next_id += 4 if behind else 3

            wx = cx + origin_x
            wy = cy + origin_y

            pv, pt = it["plate_body"]
            tv, tt = it["text_body"]
            esc_name = _xml_escape(it["obj_name"], {'"': "&quot;", "'": "&apos;"})

            objects.append((f'    <object id="{plate_part_id}" type="model" name="Plate" pid="1" pindex="0">\n', pv, pt))
            objects.append((f'    <object id="{text_part_id}" type="model" name="Text" pid="1" pindex="1">\n', tv, tt))
            if behind:
                objects.append((f'    <object id="{behind_id}" type="model" name="Outline" pid="1" pindex="2">\n', *behind))
            objects.append(
                f'    <object id="{asm_id}" type="model" name="{esc_name}">\n'
                "      <components>\n"
                f'        <component objectid="{plate_part_id}" />\n'
                f'        <component objectid="{text_part_id}" />\n'
                + (f'        <component objectid="{behind_id}" />\n' if behind else "") +
                "      </components>\n"
                "    </object>\n"
            )
            tf = (
                f"0 1 0 -1 0 0 0 0 1 {wx:.4f} {wy:.4f} 0"
                if rotated
                else f"1 0 0 0 1 0 0 0 1 {wx:.4f} {wy:.4f} 0"
            )
            build_items.append(
                f'    <item objectid="{asm_id}" transform="{tf}" />'
            )
            ms_objects.append(
                f'  <object id="{asm_id}">\n'
                f'    <metadata key="name" value="{esc_name}"/>\n'
                '    <metadata key="extruder" value="1"/>\n'
                f'    <part id="{plate_part_id}" subtype="normal_part">\n'
                '      <metadata key="name" value="Plate"/>\n'
                '      <metadata key="extruder" value="1"/>\n'
                '    </part>\n'
                f'    <part id="{text_part_id}" subtype="normal_part">\n'
                '      <metadata key="name" value="Text"/>\n'
                '      <metadata key="extruder" value="2"/>\n'
                '    </part>\n'
                + (f'    <part id="{behind_id}" subtype="normal_part">\n'
                   '      <metadata key="name" value="Outline"/>\n'
                   '      <metadata key="extruder" value="3"/>\n'
                   '    </part>\n' if behind else "") +
                '  </object>'
            )
            plate_instances.append(
                '    <model_instance>\n'
                f'      <metadata key="object_id" value="{asm_id}"/>\n'
                '      <metadata key="instance_id" value="0"/>\n'
                f'      <metadata key="identify_id" value="{identify_id}"/>\n'
                '    </model_instance>'
            )
            identify_id += 1

        ms_plates.append(
            '  <plate>\n'
            f'    <metadata key="plater_id" value="{p_idx}"/>\n'
            f'    <metadata key="plater_name" value="Plate {p_idx}"/>\n'
            + "\n".join(plate_instances)
            + '\n  </plate>'
        )

    model_head = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        "  <resources>\n"
        '    <basematerials id="1">\n'
        f'      <base name="Plate" displaycolor="{plate_col}FF" />\n'
        f'      <base name="Text" displaycolor="{text_col}FF" />\n'
        + (f'      <base name="Outline" displaycolor="{behind_col}FF" />\n' if behind_col else "") +
        "    </basematerials>\n"
    )
    model_tail = (
        "  </resources>\n"
        "  <build>\n"
        + "\n".join(build_items)
        + "\n  </build>\n"
        "</model>\n"
    )

    model_settings_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<config>\n"
        + "\n".join(ms_objects)
        + "\n"
        + "\n".join(ms_plates)
        + "\n</config>\n"
    )

    filaments = [plate_col, text_col] + ([behind_col] if behind_col else [])
    project_cfg = {
        "from": "project",
        "filament_colour": filaments,
        "filament_multi_colors": filaments,
        "filament_type": ["PLA"] * len(filaments),
        "printable_area": [
            f"{bx0:g}x{by0:g}",
            f"{bx0 + bw:g}x{by0:g}",
            f"{bx0 + bw:g}x{by0 + bd:g}",
            f"{bx0:g}x{by0 + bd:g}",
        ],
    }
    if bed["printer"]:
        project_cfg["printer_model"] = bed["printer"]
        project_cfg["printer_settings_id"] = bed["printer"]

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _RELS_XML)
        with zf.open("3D/3dmodel.model", "w") as f:      # part by part: 200 names as one text took over a gigabyte
            f.write(model_head.encode())
            for part in objects:
                f.write((part if isinstance(part, str) else f"{part[0]}{_mesh_xml(*part[1:])}\n    </object>\n").encode())
            f.write(model_tail.encode())
        zf.writestr("Metadata/model_settings.config", model_settings_xml)
        zf.writestr("Metadata/project_settings.config", json.dumps(project_cfg, indent=2))
        if colour_change:
            # The same height on every plate, above the thickest nameplate built.
            zf.writestr("Metadata/custom_gcode_per_layer.xml",
                        _custom_gcode_per_layer_xml(
                            [(built_plate_mm + 0.01, behind_col), (outline_top + 0.01, text_col)] if behind_col
                            else [(built_plate_mm + 0.01, text_col)], plate_count))

    return {"plates": len(plates), "count": len(built_items), "warnings": warnings}
