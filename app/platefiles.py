"""Other files for a nameplate draft: one STL, separate parts that press together, OpenSCAD."""
import io
import json
import re
import zipfile

import numpy as np

import nameplate as npl
import plateback
import plateletters

DEFAULT_TOL_MM = 0.15
_MAX_TOL_MM = 0.5
_ONE_PLATE = "This file is made for one nameplate at a time. Turn off Many names."


def stl(tris) -> bytes:
    tris = np.asarray(tris, dtype=np.float32).reshape(-1, 3, 3)
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    normals /= np.where(length > 0, length, 1.0)
    data = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    data["n"], data["v"] = normals, tris
    return b"nameplate".ljust(80, b" ") + np.uint32(len(tris)).tobytes() + data.tobytes()


def swaps_in(path: str) -> list:
    """The heights at which the saved file asks for a filament change."""
    with zipfile.ZipFile(path) as zf:
        try:
            xml = zf.read("Metadata/custom_gcode_per_layer.xml").decode("utf-8")
        except KeyError:
            return []
    return sorted({round(float(z) - 0.01, 2) for z in re.findall(r'top_z="([0-9.]+)"', xml)})


def _flat_plate(spec: dict, plate_mm: float) -> dict:
    """The plate face up with square edges and plate_mm thick, keeping its outlines."""
    res = npl._build_plate(dict(spec, plate_mm=plate_mm, face_down=False, edge="square"))
    if not res.get("ok"):
        raise ValueError(res.get("error") or "Could not build nameplate.")
    return res


def _around(outer, holes, cut):
    """The plate outline with the letter groups `cut` taken out of it."""
    return npl._classify_contours_by_depth([outer] + holes + plateletters._contours(cut))


def parts(spec: dict, tol: float) -> bytes:
    """A ZIP of a plate with a recess and loose letters that press into it."""
    plate_mm, text_mm = float(spec.get("plate_mm") or 2.0), float(spec.get("text_mm") or 1.0)
    depth = min(1.0, plate_mm - 1.0)
    if depth < 0.4:
        raise ValueError("The plate is too thin for a recess. Make it at least 1.4 mm.")
    if spec.get("border"):
        raise ValueError("Press-in parts come without a raised border. Turn the border off.")
    res = _flat_plate(spec, plate_mm - depth)
    outer, holes, letters = res["layout"]
    pocket = plateletters.merge(plateletters._contours(letters), tol) if tol else letters
    low = float(res["plate_mm"])
    plate = npl._join_meshes(res["bodies"]["plate"],
                             npl._extrude_groups(_around(outer, holes, pocket), low, low + depth))
    loose = npl._extrude_groups(letters, 0.0, depth + text_mm)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, (verts, tris) in (("plate.stl", plate), ("letters.stl", loose)):
            zf.writestr(name, stl(np.asarray(verts)[np.asarray(tris)]))
        zf.writestr("README.txt", (
            "Print plate.stl in one colour and letters.stl in another, both as they lie.\n"
            f"Press the letters into the recess. It is {depth:g} mm deep and {tol:g} mm wider than each letter.\n"
            "If they are too tight, download again with a larger tolerance.\n"))
    return out.getvalue()


def _points(contour):
    return "[" + ",".join(f"[{x:.3f},{y:.3f}]" for x, y in contour) + "]"


def _shape(outer, holes=()):
    loops = [outer, *holes]
    start, paths = 0, []
    for loop in loops:
        paths.append(list(range(start, start + len(loop))))
        start += len(loop)
    points = _points([p for loop in loops for p in loop])
    return f"polygon(points={points}, paths={json.dumps(paths, separators=(',', ':'))});"


def _module(name, groups):
    return f"module {name}() {{\n" + "".join(f"  {_shape(o, h)}\n" for o, h in groups) + "}\n"


def scad(spec: dict) -> bytes:
    """The nameplate as OpenSCAD: outlines as modules, thicknesses as variables."""
    plate_mm, text_mm = float(spec.get("plate_mm") or 2.0), float(spec.get("text_mm") or 1.0)
    cut_in, outline = bool(spec.get("cut_in")), spec.get("outline")
    res = _flat_plate(dict(spec, margin_mm=float(spec.get("margin_mm") or 4.0) + outline["w_mm"])
                      if outline else spec, plate_mm)
    outer, holes, letters = res["layout"]
    recesses, fill, flush = res["backside"]
    colours = spec.get("colours") or {}
    plate_col = npl._normalize_colour(colours.get("plate"), npl._DEFAULT_COLOURS["plate"])
    text_col = npl._normalize_colour(colours.get("text"), npl._DEFAULT_COLOURS["text"])
    rise = max(0.4, round(0.6 * text_mm, 2)) if outline else 0.0
    out = [f"// Nameplate. Edit the thicknesses and render.\nplate_mm = {float(res['plate_mm']):g};\n"
           f"text_mm = {text_mm:g};\n",
           _module("plate_outline", [(outer, holes)]), _module("letters", letters)]
    cuts = "".join(f"    translate([0,0,-0.01]) linear_extrude({d + 0.01:g}) {_shape(c)}\n" for c, d in recesses)
    if cut_in:
        cuts += (f"    translate([0,0,plate_mm-{plateletters.cut_depth(plate_mm, text_mm):g}]) "
                 "linear_extrude(plate_mm) letters();\n")
    out.append(f'color("{plate_col}") {{\n  difference() {{\n    linear_extrude(plate_mm) plate_outline();\n'
               f"{cuts}  }}\n")
    out += [f"  linear_extrude({plateback.DEPTH_MM if d is None else d:g}) {_shape(o, h)}\n" for (o, h), d in fill]
    out.append("}\n")
    if flush:
        out.append(f'color("{text_col}") {{\n' + "".join(
            f"  linear_extrude({plateback.DEPTH_MM:g}) {_shape(o, h)}\n" for o, h in flush) + "}\n")
    if outline:
        out.append(_module("outline", plateletters.merge(plateletters._contours(letters), outline["w_mm"])))
        out.append(f'color("{outline["colour"]}") translate([0,0,plate_mm]) linear_extrude({rise:g}) outline();\n')
    border = spec.get("border")
    if border:
        col = text_col if border["colour"] == "text" else plate_col
        out.append(f'color("{col}") translate([0,0,plate_mm]) linear_extrude({border["h_mm"]:g}) difference() {{\n'
                   f'  plate_outline();\n  offset(r=-{border["w_mm"]:g}) plate_outline();\n}}\n')
    if not cut_in:
        out.append(f'color("{text_col}") translate([0,0,plate_mm+{rise:g}]) linear_extrude(text_mm) letters();\n')
    return "".join(out).encode("utf-8")


def api_file(key: str, kind: str, tol: str = "", name: str = ""):
    """(status, error dict) or (200, (bytes, filename, content type))."""
    path, dl_name = npl.draft_download(key, name)
    stem = dl_name[:-4] if dl_name.lower().endswith(".3mf") else dl_name
    spec = npl._read_draft_meta(key).get("spec")
    try:
        if kind == "stl":
            import meshio
            with open(path, "rb") as f:
                tris = meshio.read_mesh(f.read(), ".3mf")[0]
            return 200, (stl(tris), stem + ".stl", "model/stl")
        if kind not in ("parts", "scad"):
            return 400, {"error": "Unknown file type."}
        if not spec:
            return 400, {"error": _ONE_PLATE}
        if kind == "scad":
            return 200, (scad(spec), stem + ".scad", "application/octet-stream")
        try:
            gap = float(tol) if tol else DEFAULT_TOL_MM
        except ValueError:
            gap = -1.0
        if not 0.0 <= gap <= _MAX_TOL_MM:
            return 400, {"error": f"Tolerance is 0 to {_MAX_TOL_MM:g} mm."}
        return 200, (parts(spec, gap), stem + " parts.zip", "application/zip")
    except ValueError as exc:
        return 400, {"error": str(exc)}
