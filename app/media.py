"""Thumbnails, 3D mesh quantization/caching, USDZ/GLB AR scene builds, and throttled cache pruning."""
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import traceback

import numpy as np
from PIL import Image, ImageChops

import gcode
import membudget
import meshio
import ownthumb
import scanner
import settings
import sources
from config import (
    AR_FACES, AR_KEY_RE, AR_SCENE_FACES, CACHE, GCODE_EXT, HERE, HEX_RE, IMAGE_EXT,
    CAD_EXT, CAD_REFUSED, MAX_FACES, MESH_CACHE_MB, MESH_MEM_MB, MESH_VERSION, MODEL_EXT, AppError, ModelTooBig, NotFound,
    ValidationError, arscene, ext_of, log, release_memory,
)
from library import gcode_head_tail, get_index, list_dir, path_exists, read_bytes, resolve, version_of

heavy = threading.BoundedSemaphore(2)       # thumbnail jobs at once (memory)
heavy_view = threading.BoundedSemaphore(2)  # viewer jobs: never blocked by thumbnails
ar_sem = threading.BoundedSemaphore(1)      # one AR build at a time

_prune_lock = threading.Lock()
_last_prune = 0.0
_PRUNE_INTERVAL_S = 60.0

AR_JOBS = {}  # key -> {"state": "building"|"ready"|"error", "t0", "t1", "error"}
ar_lock = threading.Lock()

MB = 1024 * 1024
CHILD_FROM = 64 * MB        # a preview whose read may hold more than this runs in a helper process (meshjob.py)
MAX_DRAWN_BYTES = 600_000   # the picture a browser sends of a CAD file
MAX_DRAWN_EDGE = 1024
CHILD_TIMEOUT_S = 900
CHILD_LOG_MB = 300
REFUSED_MSG = "This model is too big to preview here."


# ------------------------------------------------------------------ Previews in a helper process
_refused_lock = threading.Lock()
_refused = None     # key -> {"path", "mb", "why", "t"}: models turned away, so they are not tried again


def _refused_file():
    return os.path.join(CACHE, "refused.json")


def _refused_key(rel):
    return hashlib.sha1(f"{rel}|{version_of(rel)}|{MESH_MEM_MB}".encode()).hexdigest()


def _refused_map():
    global _refused
    if _refused is None:
        try:
            with open(_refused_file(), encoding="utf-8") as f:
                _refused = json.load(f)
            if not isinstance(_refused, dict):
                _refused = {}
        except (OSError, ValueError):
            _refused = {}
    return _refused


def is_refused(rel):
    """True when this version of the file was too big to preview under the current limit."""
    with _refused_lock:
        if not _refused_map():
            return False
    try:
        key = _refused_key(rel)
    except Exception:
        return False
    with _refused_lock:
        return key in _refused_map()


def _refuse(rel, why, remember=True):
    try:
        mb = membudget.file_size(rel) / MB
    except Exception:
        mb = 0
    log(f"preview refused: {rel} ({mb:.0f} MB): {why}")
    if remember:
        try:
            key = _refused_key(rel)
            with _refused_lock:
                m = _refused_map()
                m[key] = {"path": rel, "mb": round(mb, 1), "why": why[:200], "t": int(time.time())}
                tmp = f"{_refused_file()}.{os.getpid()}.{threading.get_ident()}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(m, f)
                os.replace(tmp, _refused_file())
        except Exception as e:
            log("could not remember the refused model:", repr(e)[:120])
    raise ModelTooBig(REFUSED_MSG)


def _needs_child(*rels):
    """A read of these files may hold more than CHILD_FROM: preview them in a helper process."""
    try:
        return sum(membudget.guess_peak(r) for r in rels) > CHILD_FROM
    except AppError:
        raise
    except Exception:
        return False


def run_child(job, rel, remember=True, **kw):
    """Run one preview job in meshjob.py, held to PRINTS_MESH_MEM_MB of address space. A helper that runs out of
    memory or is ended by the kernel turns the model away (413) and the site carries on."""
    req = dict(kw, job=job, rel=rel, mem_mb=MESH_MEM_MB)
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
               PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    try:
        r = subprocess.run([sys.executable, "-s", os.path.join(HERE, "meshjob.py")], input=json.dumps(req).encode(),
                           stdout=subprocess.PIPE, env=env, cwd=HERE, timeout=CHILD_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        log(f"preview helper took over {CHILD_TIMEOUT_S} s: {job} {rel}")
        raise meshio.MeshError("Building this preview took too long.")
    try:
        res = json.loads(r.stdout.decode("utf-8", "replace") or "null")
    except ValueError:
        res = None
    if not isinstance(res, dict):
        if r.returncode < 0:       # ended by a signal: the kernel, or the memory limit inside native code
            _refuse(rel, f"{job}: the helper was ended (signal {-r.returncode})", remember)
        raise RuntimeError(f"preview helper failed (exit {r.returncode})")
    if res.get("refused"):
        _refuse(rel, f"{job}: {res['refused']} (limit {MESH_MEM_MB} MB)", remember)
    if res.get("peak_mb", 0) > CHILD_LOG_MB:
        log(f"memory: {job} {rel} took {res['peak_mb']} MB in the preview helper ({res.get('faces')} faces)")
    if res.get("ok"):
        return res
    msg = res.get("error") or "Could not read this model."
    if res.get("kind") == "too_large":
        raise meshio.MeshTooLarge(msg)
    if res.get("kind") == "mesh":
        raise meshio.MeshError(msg)
    if res.get("kind") == "app":
        raise AppError(msg, status=res.get("status"), code=res.get("code"))
    raise RuntimeError(msg)


def child_job(req):
    """The helper's side of run_child: build the preview and write it to the cache."""
    job, rel = req["job"], req["rel"]
    if job == "mesh":
        tris, slots, palette, total, cut = load_simplified(rel, int(req["mf"]), req.get("items"))
        _cache_put(req["out"], meshio.encode(tris, slots, palette, total, cut))
        return {"faces": total}
    if job == "thumb":
        _render_thumb(rel, int(req["size"]), req["out"])
        return {}
    if job == "usdz":
        _cache_put(req["out"], _usdz_bytes(rel, float(req["scale"]), _usdz_colours(req["c"])))
        return {}
    if job == "ar":
        _ar_files(req["spec"], req["key"])
        return {}
    if job == "check":
        import printcheck
        return printcheck.child(req)
    if job == "plates":
        import plates
        return plates.child(req)
    if job == "timelapse":
        import timelapse
        timelapse.encode(req["frames"], req["out"])
        return {}
    raise ValueError("unknown preview job " + str(job))


# ------------------------------------------------------------------ Mesh / AR cache helpers
def _cache_put(path, body):
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    _maybe_prune_mesh_cache()


def _cache_get(path):
    try:
        os.utime(path)
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _maybe_prune_mesh_cache():
    global _last_prune
    now = time.time()
    if now - _last_prune < _PRUNE_INTERVAL_S:
        return
    if not _prune_lock.acquire(blocking=False):
        return
    try:
        if time.time() - _last_prune < _PRUNE_INTERVAL_S:
            return
        _last_prune = time.time()
        prune_mesh_cache()
    finally:
        _prune_lock.release()


def prune_mesh_cache():
    d = os.path.join(CACHE, "mesh")
    files = []
    try:
        with os.scandir(d) as it:
            for e in it:
                if e.name.endswith((".pmsh", ".usdz", ".glb", ".plates")):
                    try:
                        st = e.stat()
                    except OSError:
                        continue
                    files.append((st.st_mtime, st.st_size, e.path))
    except OSError:
        return
    total = sum(f[1] for f in files)
    limit = MESH_CACHE_MB * 1024 * 1024
    if total <= limit:
        return
    for _mt, size, p in sorted(files):
        if total <= limit:
            break
        try:
            os.remove(p)
            total -= size
        except OSError:
            pass


# ------------------------------------------------------------------ Covers & Thumbnails
def cover_for(rel, depth=0):
    """Pick things to show for a folder or pack, best first: a picture, then a model. A few, so a damaged
    file can be passed over for the next one that can be drawn."""
    try:
        lst = list_dir(rel)
    except Exception:
        return []
    pics = lst["pictures"]
    if pics:
        pref = [p for p in pics if any(k in p["name"].lower() for k in ("preview", "render", "cover", "main"))]
        return [p["path"] for p in (pref or pics)[:3]]
    models = [m for m in lst["models"] if ext_of(m["path"]) not in CAD_EXT]
    if models:
        small = sorted(models, key=lambda m: m["size"])
        mid = [m for m in small if m["size"] > 50_000] or small
        return [m["path"] for m in mid[:3]]
    if lst["gcode"]:
        return [lst["gcode"][0]["path"]]
    if depth < 3:
        for sub in (lst["folders"] + lst["archives"])[:6]:
            c = cover_for(sub["path"], depth + 1)
            if c:
                return c
    # only CAD files here: one has a picture once it has been opened
    return [m["path"] for m in lst["models"] if ext_of(m["path"]) in CAD_EXT and _has_thumb(m["path"])][:3]


def _is_container(disk, inner):
    """A folder, a pack or anything else a cover is picked out of, as opposed to one file whose own picture is shown."""
    return (
        (inner is None and os.path.isdir(disk))
        or inner == ""
        or (inner and ext_of(inner) not in MODEL_EXT | CAD_EXT | IMAGE_EXT | GCODE_EXT)
    )


def _cover_rev(rel):
    """A cover is cut around the models it shows, so a folder or pack picture drawn before that change must not be
    served from the cache: its key carries rev 4. A file's own picture keeps rev 3, so those stay drawn."""
    try:
        disk, inner = resolve(rel)
    except (AppError, OSError):
        return "3"
    return "4" if _is_container(disk, inner) else "3"


def thumb_key(rel, size):
    return hashlib.sha1(
        f"{rel}|{version_of(rel)}|{size}|{_cover_rev(rel)}{ownthumb.suffix(rel)}".encode()).hexdigest()


def make_thumb(rel, size=320):
    key = thumb_key(rel, size)
    path = os.path.join(CACHE, "thumbs", key[:2], key + ".webp")
    if os.path.exists(path):
        return path
    own = ownthumb.picture(rel)
    if own:
        with Image.open(own) as im:
            im = im.convert("RGBA")
        im.thumbnail((size, size), Image.LANCZOS)
        return _save_thumb(im, path)
    disk, inner = resolve(rel)
    target = rel
    is_container = _is_container(disk, inner)
    if is_container:
        failed = None
        for cand in cover_for(rel):
            try:
                sub = make_thumb(cand, size)
            except ModelTooBig:
                continue
            except Exception as e:
                failed = e                    # this file cannot be drawn; the next candidate may
                continue
            if not sub:
                continue
            zoomed = _zoom_to_models(sub, size) if ext_of(cand) in GCODE_EXT or ext_of(cand) == ".3mf" else None
            if zoomed is not None:
                _save_thumb(zoomed, path)
                return path
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                with open(sub, "rb") as f, open(tmp, "wb") as g:
                    g.write(f.read())
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
            return path
        if failed:
            raise failed                      # none could: a damaged pack is then listed as a scan issue
        return None

    x = ext_of(target)
    if x in CAD_EXT:           # only the browser can draw it (save_drawn_thumb)
        return None
    if x not in GCODE_EXT and is_refused(target):
        raise ModelTooBig(REFUSED_MSG)
    with heavy:
        if os.path.exists(path):
            return path
        if x not in GCODE_EXT and _needs_child(target):
            run_child("thumb", target, size=size, out=path)
            return path if os.path.exists(path) else None
        try:
            return _render_thumb(target, size, path)
        finally:
            release_memory()


def _render_thumb(target, size, path):
    """Draw one file's thumbnail into path (a picture, a G-code header picture or a rendered model)."""
    x = ext_of(target)
    im = None
    if x in GCODE_EXT:      # the largest picture the slicer put in its header; none means no thumbnail
        pic = gcode.best_picture(gcode_head_tail(target)[0])
        if pic is None:
            return None
        im = Image.open(io.BytesIO(pic[3])).convert("RGBA")
        im.thumbnail((size, size), Image.LANCZOS)
        data = b""
    else:
        data = read_bytes(target)
    if x in IMAGE_EXT:
        im = Image.open(io.BytesIO(data))
        im.draft("RGB", (size * 2, size * 2))
        im = im.convert("RGBA")
        im.thumbnail((size, size), Image.LANCZOS)
    elif x in MODEL_EXT:
        if x == ".3mf":
            png = meshio.thumbnail_from_3mf(data)
            if png:
                im = Image.open(io.BytesIO(png)).convert("RGBA")
                im.thumbnail((size, size), Image.LANCZOS)
        if im is None:
            tris, slots, palette = meshio.read_mesh(data, x)
            del data
            tris, slots = meshio.simplify(tris, slots, 2_000_000)
            im = meshio.render(tris, meshio.slot_colors(slots, palette), size)
    if im is None:
        return None
    return _save_thumb(im, path)


def _biggest_drawn(mask):
    """The bounds of the biggest drawn thing in a 0/255 mask, found on a coarse grid: (left, top, right, bottom)."""
    w, h = mask.size
    cell = 8
    gw, gh = w // cell, h // cell
    if gw < 2 or gh < 2:
        return None
    a = np.asarray(mask, dtype=bool)[:gh * cell, :gw * cell].reshape(gh, cell, gw, cell).any(axis=(1, 3))
    seen = np.zeros_like(a)
    best = None
    for cy in range(gh):
        for cx in range(gw):
            if not a[cy, cx] or seen[cy, cx]:
                continue
            seen[cy, cx] = True
            stack, cells = [(cx, cy)], [(cx, cy)]
            while stack:
                x, y = stack.pop()
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < gw and 0 <= ny < gh and a[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((nx, ny))
                        cells.append((nx, ny))
            xs = [c[0] for c in cells]
            ys = [c[1] for c in cells]
            box = (min(xs) * cell, min(ys) * cell, (max(xs) + 1) * cell, (max(ys) + 1) * cell)
            if best is None or len(cells) > best[0]:
                best = (len(cells), box)
    return None if best is None else best[1]


def _drawn_mask(im):
    """What is drawn on the picture as a 0/255 mask. A picture with transparency is measured by its alpha: there the
    empty bed is see-through, and dropping the alpha would make it black, so a dark model would read as empty bed.
    An opaque picture is measured against the colour its corners share."""
    w, h = im.size
    alpha = im.getchannel("A")
    if alpha.getextrema()[0] < 255:
        return alpha.point(lambda v: 255 if v > 18 else 0)
    rgb = im.convert("RGB")
    corners = [rgb.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    bg = max(set(corners), key=corners.count)
    return ImageChops.difference(rgb, Image.new("RGB", (w, h), bg)).convert("L").point(lambda v: 255 if v > 18 else 0)


def _zoom_to_models(path, size):
    """A cover taken from a slicer's picture of its whole bed keeps small models small: the models are specks in a
    big empty frame. Cut the bed away around the biggest model and square the cut, so the cover shows the model at
    the size of the tile. A picture that already shows its model big enough is left alone."""
    try:
        with Image.open(path) as got:
            im = got.convert("RGBA")
    except Exception:
        return None
    w, h = im.size
    if w < 64 or h < 64:
        return None
    mask = _drawn_mask(im)
    drawn = _biggest_drawn(mask)
    if not drawn:
        return None
    bw, bh = drawn[2] - drawn[0], drawn[3] - drawn[1]
    side = max(bw, bh) + 8
    if bw * bh * 20 >= w * h * 7 or side * 10 >= min(w, h) * 9:
        return None
    left = min(max(0, (drawn[0] + drawn[2]) // 2 - side // 2), w - side)
    top = min(max(0, (drawn[1] + drawn[3]) // 2 - side // 2), h - side)
    return im.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)


def _save_thumb(im, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        im.save(tmp, "WEBP", quality=82, method=4)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return path


def save_drawn_thumb(rel, raw):
    """Keep the picture a browser drew of a CAD file, in the cache only: it is drawn again if the cache is emptied."""
    rel = str(rel or "").strip("/")
    if ext_of(rel) not in CAD_EXT or not path_exists(rel):
        raise NotFound("There is no CAD file at that path.")
    try:
        im = Image.open(io.BytesIO(raw), formats=["PNG", "WEBP"])
        if im.width > MAX_DRAWN_EDGE or im.height > MAX_DRAWN_EDGE:
            raise ValueError("too big")
        im = im.convert("RGBA")
    except Exception:
        raise ValidationError("That is not a small picture.")
    im.thumbnail((320, 320), Image.LANCZOS)
    key = thumb_key(rel, 320)
    if not ownthumb.picture(rel):          # a picture someone chose stays
        _save_thumb(im, os.path.join(CACHE, "thumbs", key[:2], key + ".webp"))
    return {"ok": True}


def _has_thumb(rel):
    key = thumb_key(rel, 320)
    return os.path.exists(os.path.join(CACHE, "thumbs", key[:2], key + ".webp"))


def _warm_one(rel):
    """Draw one missing thumbnail -> 1 if it was tried."""
    scanner.wait_unpaused()     # paused: no new picture starts until resumed
    try:
        if ext_of(rel) in CAD_EXT or is_refused(rel) or _has_thumb(rel):
            return 0
        make_thumb(rel)
        time.sleep(0.05)
        return 1
    except Exception as e:
        log("warm fail", rel, repr(e)[:120])
        try:
            disk, inner = resolve(rel)
            folder = inner is None and os.path.isdir(disk)
        except Exception:
            folder = True
        if not folder:
            scanner.picture_failed(rel, e)      # listed under Scan issues; a folder never is
        return 0


def _warm_covers():
    """The regular warm-up: covers of folders and packs, and the models in folders."""
    n = 0
    # the main library first, then each extra source in the order of the list, never two at once
    tops = [""] + [s["name"] for s in sources.extras()]
    stack = []
    while stack or tops:
        if not stack:
            stack.append(tops.pop(0))
        rel = stack.pop()
        try:
            lst = list_dir(rel)
        except Exception:
            continue
        for f in lst["folders"]:
            if not f.get("source"):     # an extra source is read after the main library, on its own
                stack.append(f["path"])
        for item in lst["folders"] + lst["archives"] + lst["models"]:
            n += _warm_one(item["path"])
    return n


def draw_all():
    """Setting thumbs_all: every thumbnail the index knows of and the cache lacks, one at a time."""
    missing = []
    for e in get_index().entries:
        try:
            if ext_of(e[1]) not in CAD_EXT and not is_refused(e[1]) and not _has_thumb(e[1]):
                missing.append(e[1])
        except Exception:
            continue
    n = 0
    try:
        for i, rel in enumerate(missing):
            if not settings.thumbs_all():
                break
            scanner.pictures_left(len(missing) - i)
            n += _warm_one(rel)
    finally:
        scanner.pictures_left(None)
    return n


def _rest(seconds):
    """Wait for the next regular warm-up, or for an index pass that found changes while thumbs_all is on."""
    end = time.time() + seconds
    while scanner.PICTURES_WANTED.wait(max(0, end - time.time())):
        if settings.thumbs_all():
            return
        scanner.PICTURES_WANTED.clear()


def warmer():
    """Pre-render covers and thumbnails in the background at low CPU priority."""
    time.sleep(20)
    try:
        os.nice(10)
    except OSError:
        pass
    while True:
        n = 0
        scanner.wait_unpaused()
        scanner.PICTURES_WANTED.clear()
        scanner.picture_pass(True)
        try:
            n = draw_all() if settings.thumbs_all() else _warm_covers()
        except Exception:
            traceback.print_exc()
        scanner.picture_pass(False)
        log(f"warm pass done, {n} new thumbnails")
        _rest(6 * 3600)


# ------------------------------------------------------------------ 3D Mesh & USDZ / AR
def load_simplified(rel, max_faces, items=None):
    """items: what stands on the one plate wanted (plates.py), None for the whole model."""
    data = read_bytes(rel)
    if items:
        import plates
        tris, slots, palette = plates.mesh(data, items)
    else:
        tris, slots, palette = meshio.read_mesh(data, ext_of(rel))
    cut = meshio.cut_off(data, ext_of(rel))
    del data
    total = len(tris)
    tris, slots = meshio.simplify(tris, slots, max_faces)
    return tris, slots, palette, total, cut


def make_mesh(rel, max_faces=MAX_FACES, plate=None):
    if ext_of(rel) in CAD_EXT:
        raise ValidationError(CAD_REFUSED)
    try:
        mf = int(max_faces)
    except (TypeError, ValueError):
        mf = MAX_FACES
    mf = max(20_000, min(mf, MAX_FACES))
    import plates
    one = plates.pick(rel, plate)
    items = one and one["items"]
    of = f"|plate {one['n']}|2" if one else ""
    key = hashlib.sha1(f"{rel}|{version_of(rel)}|{mf}|{MESH_VERSION}{of}".encode()).hexdigest()
    path = os.path.join(CACHE, "mesh", key + ".pmsh")
    hit = _cache_get(path)
    if hit:
        return hit
    if is_refused(rel):
        raise ModelTooBig(REFUSED_MSG)
    with heavy_view:
        hit = _cache_get(path)
        if hit:
            return hit
        if _needs_child(rel):
            run_child("mesh", rel, mf=mf, out=path, items=items)
            hit = _cache_get(path)
            if hit is None:
                raise RuntimeError("the preview helper wrote no mesh")
            return hit
        t = time.time()
        try:
            tris, slots, palette, total, cut = load_simplified(rel, mf, items)
            out = meshio.encode(tris, slots, palette, total, cut)
            del tris, slots
        finally:
            release_memory()
        took = time.time() - t
    if took > 0.8:
        _cache_put(path, out)
    return out


def _parse_cspec(cspec):
    colours = {}
    for part in (cspec or "").split(";"):
        bits = part.split(":")
        if len(bits) >= 2 and bits[0].isdigit() and (HEX_RE.match(bits[1]) or bits[1] == "rainbow"):
            colours[int(bits[0])] = (bits[1], bits[2] if len(bits) > 2 else "plain")
    return colours


def _usdz_colours(cspec):
    colours = {}
    for part in (cspec or "").split(";"):
        bits = part.split(":")
        if len(bits) >= 2 and bits[0].isdigit() and HEX_RE.match(bits[1]):
            colours[int(bits[0])] = (bits[1], bits[2] if len(bits) > 2 else "plain")
    return colours


def _usdz_bytes(rel, sc, colours):
    tris, slots, palette, _total, _cut = load_simplified(rel, AR_FACES)
    if slots is not None:
        for i, h in enumerate(palette):
            colours.setdefault(i + 1, (h, "plain"))
    return meshio.usdz(tris, slots, colours, sc)


def make_usdz(rel, scale, cspec):
    if ext_of(rel) in CAD_EXT:
        raise ValidationError(CAD_REFUSED)
    colours = _usdz_colours(cspec)
    try:
        sc = float(scale or 100)
    except (TypeError, ValueError):
        sc = 100.0
    sc = max(1.0, min(sc, 2000.0))
    key = hashlib.sha1(f"{rel}|{version_of(rel)}|{sc}|{sorted(colours.items())}|{AR_FACES}|1".encode()).hexdigest()
    path = os.path.join(CACHE, "mesh", key + ".usdz")
    hit = _cache_get(path)
    if hit:
        return hit
    if is_refused(rel):
        raise ModelTooBig(REFUSED_MSG)
    with heavy_view:
        if _needs_child(rel):
            run_child("usdz", rel, scale=sc, c=cspec or "", out=path)
            hit = _cache_get(path)
            if hit is None:
                raise RuntimeError("the preview helper wrote no AR file")
            return hit
        try:
            out = _usdz_bytes(rel, sc, colours)
        finally:
            release_memory()
    _cache_put(path, out)
    return out


def ar_path(key, ext="usdz"):
    if not isinstance(key, str) or not AR_KEY_RE.match(key):
        raise NotFound("invalid AR key")
    if ext not in ("usdz", "glb"):
        raise NotFound("invalid AR format")
    return os.path.join(CACHE, "mesh", f"{key}.{ext}")


def _ar_ready(key):
    return os.path.exists(ar_path(key, "usdz")) and (arscene is None or os.path.exists(ar_path(key, "glb")))


def _ar_spec(raw):
    spec = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(spec, dict):
        raise ValidationError("Invalid AR request.")
    items = []
    for it in (spec.get("items") or [])[:4]:
        if not isinstance(it, dict):
            continue
        path = str(it.get("path", "")).strip("/")
        resolve(path)
        import plates
        one = plates.pick(path, it.get("plate"))
        items.append({
            **({"items": one["items"]} if one else {}),
            "path": path,
            "v": version_of(path),
            "scale": max(1.0, min(float(it.get("scale") or 100), 2000.0)),
            "c": str(it.get("c") or "")[:600],
            "x": float(it.get("x") or 0),
        })
    if not items:
        raise ValidationError("Choose a model first.")
    ref = spec.get("ref") or None
    if isinstance(ref, dict) and ref.get("key") in ("mini", "quarter", "aa", "card", "can", "person"):
        ref = {"key": ref["key"], "x": float(ref.get("x") or 0)}
    else:
        ref = None
    clean = {"items": items, "ref": ref}
    key = hashlib.sha1((json.dumps(clean, sort_keys=True) + f"|{AR_FACES}|{MESH_VERSION}|ar4").encode()).hexdigest()[:20]
    return clean, key


def _ar_build(spec, key):
    try:
        with ar_sem:
            paths = [it["path"] for it in spec["items"]]
            if _needs_child(*paths):
                run_child("ar", " + ".join(paths), remember=False, spec=spec, key=key)
            else:
                try:
                    _ar_files(spec, key)
                finally:
                    release_memory()
        with ar_lock:
            if key in AR_JOBS:
                AR_JOBS[key].update(state="ready", t1=time.time())
    except Exception as e:
        if not isinstance(e, AppError):
            traceback.print_exc()
        with ar_lock:
            if key in AR_JOBS:
                AR_JOBS[key].update(state="error", error=str(e)[:200])


def _ar_files(spec, key):
    """Build the AR scene of spec and write its usdz (and glb) to the cache."""
    parts = []
    for it in spec["items"]:
        data = read_bytes(it["path"])
        if it.get("items"):
            import plates
            tris, slots, palette = plates.mesh(data, it["items"])
        else:
            tris, slots, palette = meshio.read_mesh(data, ext_of(it["path"]))
        del data
        colours = _parse_cspec(it["c"])
        default = colours.pop(0, None) or ("#B0B6BE", "plain")
        if slots is not None:
            for i, h in enumerate(palette):
                colours.setdefault(i + 1, (h, "plain"))
        parts.append({
            "tris": tris, "slots": slots, "colours": colours,
            "default": default, "scale": it["scale"], "x": it["x"],
        })
    glb_out = None
    if arscene is not None:
        out, glb_out = arscene.build_both(parts, ref=spec["ref"], max_faces=AR_SCENE_FACES)
    else:
        p = parts[0]
        tris, slots = meshio.simplify(p["tris"], p["slots"], AR_FACES)
        cols = dict(p["colours"]) if slots is not None else {0: p["default"]}
        out = meshio.usdz(
            tris, slots,
            {k: (("#B04FC8" if h == "rainbow" else h), f) for k, (h, f) in cols.items()},
            p["scale"],
        )
    if glb_out is not None:
        _cache_put(ar_path(key, "glb"), glb_out)
    _cache_put(ar_path(key, "usdz"), out)


def ar_prepare(raw):
    spec, key = _ar_spec(raw)
    with ar_lock:
        now = time.time()
        for k in [k for k, j in AR_JOBS.items() if j["state"] != "building" and now - j["t0"] > 3600]:
            del AR_JOBS[k]
        if _ar_ready(key):
            return {"key": key, "state": "ready"}
        job = AR_JOBS.get(key)
        if job and job["state"] == "building":
            return ar_status(key)
        AR_JOBS[key] = {"state": "building", "t0": now}
    threading.Thread(target=_ar_build, args=(spec, key), daemon=True).start()
    return {"key": key, "state": "building", "elapsed": 0}


def ar_status(key):
    ar_path(key, "usdz")  # enforces strict 20-hex key validation
    if _ar_ready(key):
        return {"key": key, "state": "ready"}
    with ar_lock:
        job = AR_JOBS.get(key)
        if not job:
            raise NotFound(key)
        return {
            "key": key,
            "state": job["state"],
            "error": job.get("error"),
            "elapsed": round(time.time() - job["t0"], 1),
        }
