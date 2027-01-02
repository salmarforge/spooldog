"""The server's half of the nameplate form. The page builds the tag itself (static/js/tag/); here are the
answers it asks for, and what is done with the finished bodies: check them, keep them as a draft, and save.

The parts: plateicons (built-in icons), platesvg (SVG logos), plateqr (codes), platefonts with platettf and platecff
(letters), plategeom (outlines) and platelayout (the 3MF, and many tags on plates). None of them imports in a circle.
"""
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import zipfile

import numpy as np

import plateicons
from names import clip_name
from platelayout import (
    DEFAULT_NOZZLE_MM, FALLBACK_BED_MM, nozzle_mm_from_spec, parse_printable_area, resolve_printer_bed, write_3mf,
    write_batch_3mf,
)
from plateqr import QR_TEXT_ERROR, qr_encode, qr_text_from_spec
from platesvg import svg_groups

_DEFAULT_COLOURS = {"plate": "#2B2B2E", "text": "#F0F0EA"}
_HEX_COLOUR = re.compile(r"^#?[0-9A-Fa-f]{6}$")
_DRAFT_KEY_RE = re.compile(r"^[0-9a-f]{16,32}$")
_SAFE_NAME_RE = re.compile(r'[\x00-\x1f:*?"<>|\ud800-\udfff]')
_NOT_IN_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")   # one of these and no slicer opens the file
_MAX_DRAFTS = 20
_MAX_BATCH_NAMES = 200
_MAX_CORNERS = 200_000        # of one body; a long name in a busy font has some thousands
_MAX_HEADER = 1_000_000
MAX_BODIES = 64_000_000       # bytes one batch may send
_MAX_REACH_MM = 1000.0
_DRAFT_LOCK = threading.Lock()
_DRAFT_GONE = "This nameplate is no longer on the server. Go back to the form and make it again."


def _normalize_colour(value, fallback: str) -> str:
    if isinstance(value, str) and _HEX_COLOUR.match(value.strip()):
        s = value.strip().lstrip("#").upper()
        return "#" + s
    return fallback


# ---------------------------------------------------------------- What the form asks for

def api_printers() -> tuple[int, dict]:
    """Handle GET /api/nameplate/printers."""
    import convert_printers
    import convert_read

    targets, _ = convert_printers.discover_targets()
    out = []
    for t in targets:
        parsed = parse_printable_area(t.get("base_config"))
        if parsed is not None:
            bed_mm = [parsed[0], parsed[1]]
            bed_known = True
        else:
            bed_mm = [float(FALLBACK_BED_MM[0]), float(FALLBACK_BED_MM[1])]
            bed_known = False
        out.append({
            "id": t["id"],
            "printer": t["printer"],
            "bed_mm": bed_mm,
            "bed_known": bed_known,
            "nozzle_mm": nozzle_mm_from_spec(t.get("nozzle")) or nozzle_mm_from_spec(
                convert_read.parse_nozzle(t.get("base_config") or {}, t.get("printer"))
            ) or DEFAULT_NOZZLE_MM,
            "default": bool(t.get("default")),
        })
    return 200, {"printers": out}


def api_nameplate_icons() -> tuple[int, dict]:
    """Handle GET /api/nameplate/icons (built-in icon choices for the picker)."""
    out = []
    for name in ("waves", "paw", "bone", "fish", "cat", "dog", "heart", "star", "crown", "bow", "moon", "lightning",
                 "home", "smile", "trophy", "wrench", "gear"):
        groups = plateicons.groups(name) if name in plateicons.SHAPES else plateicons.ICONS.get(name)
        if not groups:
            continue
        out.append({
            "name": name,
            "label": plateicons.ICON_LABELS.get(name, name.title()),
            "svg": plateicons.icon_preview_svg(groups),
            "groups": _flat_groups(groups),
        })
    return 200, {"icons": out}


def _flat_groups(groups):
    """Outlines the way the page's builder takes them: {outer: [x, y, ...], holes: [[x, y, ...]]}."""
    return [{"outer": [round(v, 4) for p in outer for v in p],
             "holes": [[round(v, 4) for p in h for v in p] for h in holes]} for outer, holes in groups]


def api_icon(body: dict) -> tuple[int, dict]:
    """POST /api/nameplate/icon: the outlines of an SVG logo, for the page to build with."""
    try:
        return 200, {"groups": _flat_groups(svg_groups(body.get("svg")))}
    except ValueError as exc:
        return 400, {"error": str(exc)}


def api_qr(text: str) -> tuple[int, dict]:
    """GET /api/nameplate/qr: the squares of a code, 1 for dark."""
    clean, error = qr_text_from_spec(text)
    if error or clean is None:
        return 400, {"error": error or QR_TEXT_ERROR}
    try:
        grid, _version = qr_encode(clean)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    return 200, {"grid": [[int(v) for v in row] for row in grid]}


# ---------------------------------------------------------------- Drafts & library save

def draft_dir() -> str:
    import config
    return os.path.join(config.DATA, "nameplates")


def draft_path(key: str) -> str:
    """Return the on-disk path of a nameplate draft 3MF for `key` (raises NotFound if key is invalid)."""
    import config
    k = str(key or "").strip()
    if not _DRAFT_KEY_RE.match(k):
        raise config.NotFound(_DRAFT_GONE)
    return os.path.join(draft_dir(), f"{k}.3mf")


def _draft_meta_path(key: str) -> str:
    return draft_path(key)[:-4] + ".json"


def _prune_drafts(draft_dir: str, keep: int = _MAX_DRAFTS) -> None:
    try:
        entries = os.listdir(draft_dir)
    except OSError:
        return
    drafts = []
    for name in entries:
        if not name.endswith(".3mf") or name.startswith("."):
            continue
        p = os.path.join(draft_dir, name)
        try:
            st = os.stat(p)
        except OSError:
            continue
        drafts.append((st.st_mtime, name[:-4], p))
    drafts.sort(key=lambda item: item[0], reverse=True)
    kept_keys = {k for _, k, _ in drafts[:keep]}
    for _, k, p in drafts[keep:]:
        for target in (p, os.path.join(draft_dir, f"{k}.json")):
            try:
                os.remove(target)
            except OSError:
                pass
    # Clean any orphaned sidecar files
    for name in entries:
        if name.endswith(".json") and not name.startswith(".") and name[:-5] not in kept_keys:
            try:
                os.remove(os.path.join(draft_dir, name))
            except OSError:
                pass


def _clean_filename(raw: str, fallback: str = "Nameplate") -> str:
    name = re.sub(r"[\\/]+", "-", str(raw or "")).strip(" -")        # "A/B" is a name, not a folder
    name = clip_name(_SAFE_NAME_RE.sub("", name), 150).lstrip(".").strip()
    if name.lower().endswith(".3mf"):
        name = name[:-4].strip()
    if not name:
        name = fallback
    return name + ".3mf"


def _read_draft_meta(key: str) -> dict:
    try:
        with open(_draft_meta_path(key), "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_bodies(data: bytes):
    """What the page built (js/tag/files.js, pack): (header, items with their bodies as numpy arrays).

    Raises ValueError unless every body is a sound solid of a size that can be a nameplate."""
    if len(data) < 8:
        raise ValueError("The nameplate did not arrive whole. Try again.")
    head = int.from_bytes(data[:4], "little")
    if head > _MAX_HEADER or 4 + head > len(data):
        raise ValueError("The nameplate did not arrive whole. Try again.")
    unread = "The nameplate could not be read. Reload the page and try again."
    try:
        header = json.loads(data[4:4 + head])
    except (ValueError, RecursionError):
        raise ValueError(unread) from None
    try:
        listed = header["items"]
        if not isinstance(listed, list) or not 1 <= len(listed) <= _MAX_BATCH_NAMES:
            raise ValueError(f"One batch takes at most {_MAX_BATCH_NAMES} names.")
        at, items = 4 + head, []
        for entry in listed:
            bodies = {}
            for body in entry["bodies"]:
                part, nv, nt = body["part"], body["corners"], body["triangles"]
                if part not in ("plate", "text", "outline") or part in bodies:
                    raise KeyError(part)
                if not (4 <= nv <= _MAX_CORNERS and 4 <= nt <= 2 * _MAX_CORNERS) or at + 12 * (nv + nt) > len(data):
                    raise KeyError("size")
                verts = np.frombuffer(data, "<f4", 3 * nv, at).reshape(-1, 3)
                tris = np.frombuffer(data, "<u4", 3 * nt, at + 12 * nv).reshape(-1, 3)
                at += 12 * (nv + nt)
                _check_solid(verts, tris)
                bodies[part] = (verts, tris.astype(np.int64))
            if "plate" not in bodies or "text" not in bodies:
                raise KeyError("bodies")
            plate_mm, outline_top = entry["plate_mm"] + 0.0, (entry.get("outline_top_mm") or 0.0) + 0.0
            top = max(float(v[:, 2].max()) for v, _ in bodies.values())
            if not 0.0 < plate_mm <= top + 1e-3 \
                    or not 0.0 <= outline_top <= top + 1e-3:
                raise KeyError("heights")
            items.append({"name": _NOT_IN_XML.sub("", str(entry.get("name") or "")).strip()[:120], "bodies": bodies,
                          "plate_mm": plate_mm, "outline_top_mm": outline_top})
    except (KeyError, TypeError, AttributeError, OverflowError):
        raise ValueError(unread) from None
    return header, items


def _check_solid(verts, tris):
    """ValueError unless the body is closed, the right way out and of a sensible size."""
    broken = "The nameplate has a gap in it and was not saved. Change the text or the size a little."
    if not np.isfinite(verts).all() or np.abs(verts).max() > _MAX_REACH_MM or verts[:, 2].min() < -1e-3:
        raise ValueError("The nameplate is too big. Use smaller letters or a smaller size.")
    if tris.max() >= len(verts):
        raise ValueError(broken)
    a = tris.astype(np.int64)
    if ((a[:, 0] == a[:, 1]) | (a[:, 1] == a[:, 2]) | (a[:, 2] == a[:, 0])).any():
        raise ValueError(broken)
    b = np.roll(a, -1, axis=1)
    there, back = np.sort((a * len(verts) + b).ravel()), np.sort((b * len(verts) + a).ravel())
    # every edge is walked once each way: closed, and with all faces turned the same way
    if (there != back).any() or (there[1:] == there[:-1]).any():
        raise ValueError(broken)
    v = verts.astype(np.float64)[a]
    if np.einsum("ij,ij->", v[:, 0], np.cross(v[:, 1], v[:, 2])) <= 0.0:
        raise ValueError(broken)


def api_draft(data: bytes) -> tuple[int, dict]:
    """POST /api/nameplate/draft: check what the page built, write the 3MF and keep it for Save and Download."""
    try:
        header, items = _read_bodies(data)
        raw = header.get("colours") if isinstance(header.get("colours"), dict) else {}
        colours = {k: _normalize_colour(raw.get(k), _DEFAULT_COLOURS.get(k, "#E0A030")) for k in ("plate", "text", "outline")}
        swap = header.get("colour_change") is not False
        many = bool(header.get("many"))
        if not many and len(items) != 1:
            raise ValueError("The nameplate could not be read. Reload the page and try again.")
        bed = None
        if many:
            bed, err = resolve_printer_bed(header.get("printer"))
            if err:
                raise ValueError(err)
        key = hashlib.sha256(data).hexdigest()[:20]
        ddir = draft_dir()
        os.makedirs(ddir, exist_ok=True)
        tmp3mf = os.path.join(ddir, f".{key}.{secrets.token_hex(4)}.3mf.tmp")
        tmpmeta = tmp3mf[:-8] + ".json.tmp"
        try:
            if many:
                out = write_batch_3mf(items, bed, colours, swap, tmp3mf)
            else:
                write_3mf(items[0], colours, swap, tmp3mf)
                out = {"warnings": []}
            with open(tmpmeta, "w", encoding="utf-8") as f:
                json.dump({"first_line": f"Batch of {len(items)}" if many else items[0]["name"] or "Nameplate"}, f, ensure_ascii=False)
            with _DRAFT_LOCK:
                os.replace(tmp3mf, os.path.join(ddir, f"{key}.3mf"))
                os.replace(tmpmeta, os.path.join(ddir, f"{key}.json"))
                _prune_drafts(ddir, _MAX_DRAFTS)
        finally:
            for tmp in (tmp3mf, tmpmeta):
                if os.path.exists(tmp):
                    os.remove(tmp)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    return 200, {"key": key, **out}


def draft_mesh(key: str, max_faces=None) -> bytes:
    """Encode a draft 3MF into the viewer's binary mesh format."""
    import config
    import meshio

    p = draft_path(key)
    if not os.path.isfile(p):
        raise config.NotFound(_DRAFT_GONE)
    try:
        mf = int(max_faces) if max_faces is not None else config.MAX_FACES
    except (TypeError, ValueError):
        mf = config.MAX_FACES
    mf = max(20_000, min(mf, config.MAX_FACES))
    with open(p, "rb") as f:
        data = f.read()
    tris, slots, palette = meshio.read_mesh(data, ".3mf")
    total = len(tris)
    tris, slots = meshio.simplify(tris, slots, mf)
    return meshio.encode(tris, slots, palette, total)


def draft_stl(key: str, name: str = "") -> tuple[bytes, str]:
    """A draft as one binary STL: (bytes, download filename)."""
    import meshio

    path, fname = draft_download(key, name)
    with open(path, "rb") as f:
        tris = np.asarray(meshio.read_mesh(f.read(), ".3mf")[0], dtype=np.float32).reshape(-1, 3, 3)
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    data = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    data["n"], data["v"] = normals / np.where(length > 0, length, 1.0), tris
    return b"nameplate".ljust(80, b" ") + np.uint32(len(tris)).tobytes() + data.tobytes(), fname[:-4] + ".stl"


def _swaps_in(path: str) -> list:
    """The heights at which the saved file asks for a filament change."""
    with zipfile.ZipFile(path) as zf:
        try:
            xml = zf.read("Metadata/custom_gcode_per_layer.xml").decode("utf-8")
        except KeyError:
            return []
    return sorted({round(float(z) - 0.01, 2) for z in re.findall(r'top_z="([0-9.]+)"', xml)})


def draft_download(key: str, name: str = "") -> tuple[str, str]:
    """Return (disk_path, download_filename) for a nameplate draft."""
    import config

    p = draft_path(key)
    if not os.path.isfile(p):
        raise config.NotFound(_DRAFT_GONE)
    raw_name = str(name or "").strip()
    if not raw_name:
        raw_name = _read_draft_meta(key).get("first_line") or "Nameplate"
    return p, _clean_filename(raw_name)


def api_save(body: dict) -> tuple[int, dict]:
    """Handle POST /api/nameplate/save."""
    import config
    import convert_api
    import library
    import versions
    from config import log

    if not isinstance(body, dict):
        return 400, {"error": "Request body must be a JSON object."}

    key = str(body.get("key") or "").strip()
    if not key:
        return 400, {"error": "No draft key was given."}
    if not _DRAFT_KEY_RE.match(key):
        return 400, {"error": "Invalid draft key."}

    src = draft_path(key)
    if not os.path.isfile(src):
        return 404, {"error": _DRAFT_GONE}

    meta = _read_draft_meta(key)
    raw_name = str(body.get("name") or "").strip()
    if not raw_name:
        raw_name = str(meta.get("first_line") or "").strip() or "Nameplate"
    fname = _clean_filename(raw_name)

    raw_folder = body.get("folder")
    if raw_folder is None or not str(raw_folder).strip():
        folder_rel = "Nameplates"
    else:
        parts = []
        for part in str(raw_folder).replace("\\", "/").split("/"):
            part = part.strip()
            if not part or part == ".":
                continue
            if part == "..":
                return 400, {"error": "Invalid folder path."}
            part = clip_name(_SAFE_NAME_RE.sub("", part).lstrip("."), 150).strip()
            if not part:
                return 400, {"error": "Invalid folder path."}
            parts.append(part)
        folder_rel = "/".join(parts) or "Nameplates"
        if len(folder_rel.encode()) > 1000:     # before any part of it is made
            return 400, {"error": "That folder name is too long."}

    root_real = os.path.realpath(config.ROOT)
    target_dir = os.path.realpath(os.path.join(root_real, folder_rel))
    if target_dir != root_real and not target_dir.startswith(root_real + os.sep):
        return 400, {"error": "Invalid folder path."}

    rel_check = f"{folder_rel}/{fname}"
    check_dir = target_dir
    while not os.path.exists(check_dir) and check_dir != root_real:
        check_dir = os.path.dirname(check_dir)

    writable, ro_msg = convert_api.check_writable(rel_check, os.path.join(check_dir, fname))
    if not writable:
        msg = ro_msg.replace("a converted copy", "a nameplate")
        return 409, {"error": "read_only", "message": msg}

    tmp = None
    try:
        with library.fs_lock:
            old_umask = os.umask(0)
            try:
                os.makedirs(target_dir, mode=0o777, exist_ok=True)
            finally:
                os.umask(old_umask)

            stem = fname[:-4]
            dst = os.path.join(target_dir, fname)
            i = 2
            while os.path.exists(dst):
                dst = os.path.join(target_dir, f"{stem} ({i}).3mf")
                i += 1

            tmp = os.path.join(target_dir, f".nameplate-{secrets.token_hex(6)}.part")
            shutil.copyfile(src, tmp)
            try:
                os.chmod(tmp, 0o666)
            except OSError:
                pass
            os.rename(tmp, dst)
            tmp = None
    except PermissionError:
        return 409, {"error": "read_only", "message": "This folder is read-only, so a nameplate cannot be saved here."}
    except OSError as e:
        if e.errno in (errno.EACCES, errno.EROFS, errno.EPERM):
            return 409, {"error": "read_only", "message": "This folder is read-only, so a nameplate cannot be saved here."}
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            return 400, {"error": "The disk is full, so the nameplate was not saved."}
        if not os.path.isfile(src):     # twenty newer ones were made meanwhile
            return 404, {"error": _DRAFT_GONE}
        if e.errno in (errno.EEXIST, errno.ENOTDIR):
            return 400, {"error": f"There is a file called {folder_rel} where the folder should be. Rename that file and try again."}
        log("a nameplate could not be saved:", e.strerror)
        return 400, {"error": "The nameplate could not be saved in that folder."}
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

    library.INDEX_WAKE.set()
    rel_out = os.path.relpath(dst, root_real).replace(os.sep, "/")
    if os.path.basename(dst) != fname:     # saved again under a name that is taken: made from that one
        versions.link(rel_out, os.path.relpath(os.path.join(target_dir, fname), root_real).replace(os.sep, "/"),
                      "nameplate")
    return 200, {"path": rel_out, "swaps": _swaps_in(dst)}
