"""Put the true picture into a sliced G-code's thumbnail blocks.

A slicer run from the command line leaves the G-code's header pictures to whoever sliced it, and a picture drawn
for one filament shows a multicolour print in one tint on the printer's screen. This step swaps each
`; thumbnail begin WxH LEN` ... `; thumbnail end` block in the header for the same size cut from a better picture
(the project's own plate picture, else our multicolour render of the model). Every other byte of the file stays as
it was; the file is streamed, never read whole, and replaced in one rename.

    python3 -m app.gcode_thumbs FILE.gcode --from PROJECT.3mf [--plate N] [--out OUT.gcode]

prints {"changed", "sizes", "skipped", "source"} as JSON: exit 0 (also when there was nothing to replace), exit 1
when the picture or the G-code could not be used (the G-code is then left as it was).
"""
import base64
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:                    # also run as `python3 -m app.gcode_thumbs` from the repo (for meshio)
    sys.path.insert(0, HERE)

# The same header limit and block patterns as gcode.py (a test keeps them equal). Not imported from there: gcode
# loads the site's config, which makes its cache folders, and this step also runs on its own beside the slicer.
HEAD_MAX = 4 * 1024 * 1024
_THUMB_RE = re.compile(r"^;\s*thumbnail(?:_(PNG|JPG|QOI))?\s+begin\s+(\d+)x(\d+)", re.I)
_THUMB_END_RE = re.compile(r"^;\s*thumbnail(?:_(?:PNG|JPG|QOI))?\s+end", re.I)
ROW = 78                                    # base64 characters per line, as Orca writes them
RENDER_SIZE = 300
_BEGIN_RAW = re.compile(rb"^(\s*;\s*thumbnail(?:_[A-Za-z]+)?\s+begin\s+)(\d+)x(\d+)(?:(\s+)\d+)?(.*?)(\r?\n)?$",
                        re.I | re.S)


class ThumbError(Exception):
    pass


# ---------------------------------------------------------------- pictures
def _open_picture(png_bytes):
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(png_bytes))
        im.load()
        im = im.convert("RGBA")
    except Exception as e:
        raise ThumbError(f"the picture could not be read ({e.__class__.__name__})")
    if not im.width or not im.height:
        raise ThumbError("the picture is empty")
    # trim the empty border so a small size shows the model, not the plate around it
    box = im.getchannel("A").getbbox()
    if box and box != (0, 0, im.width, im.height):
        pad = round(max(box[2] - box[0], box[3] - box[1]) * 0.04)
        im = im.crop((max(0, box[0] - pad), max(0, box[1] - pad),
                      min(im.width, box[2] + pad), min(im.height, box[3] + pad)))
    return im


def _fit(im, w, h, kind):
    """The picture in exactly w x h: aspect kept, centred, transparent padding (white for JPEG); encoded bytes."""
    from PIL import Image
    s = min(w / im.width, h / im.height)
    sw, sh = max(1, min(w, round(im.width * s))), max(1, min(h, round(im.height * s)))
    small = im.resize((sw, sh), Image.LANCZOS)
    out = io.BytesIO()
    if kind == "JPG":
        canvas = Image.new("RGB", (w, h), (255, 255, 255))
        canvas.paste(small, ((w - sw) // 2, (h - sh) // 2), small)
        canvas.save(out, "JPEG", quality=90)
    else:
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.paste(small, ((w - sw) // 2, (h - sh) // 2))
        canvas.save(out, "PNG", optimize=True)
    return out.getvalue()


def _read(src):
    if src is None or isinstance(src, (bytes, bytearray)):
        return src
    with open(src, "rb") as f:
        return f.read()


def picture_for(project_3mf=None, model=None, plate=1):
    """(png_bytes, source) for a slice: the project's `Metadata/plate_<plate>.png` ("plate"), else our multicolour
    render of the model at 300 px ("render"; the model defaults to the project), else (None, None).
    Each argument is a path or the file's bytes (bytes of a model are read as 3MF)."""
    proj = None
    try:
        proj = _read(project_3mf)
        with zipfile.ZipFile(io.BytesIO(proj)) as z:
            png = z.read(f"Metadata/plate_{int(plate)}.png")
        _open_picture(png)
        return png, "plate"
    except Exception:
        pass
    try:
        import meshio
        if model is None:
            data, ext = proj, ".3mf"
        elif isinstance(model, (bytes, bytearray)):
            data, ext = model, ".3mf"
        else:
            data, ext = _read(model), os.path.splitext(str(model))[1].lower()
        if not data:
            return None, None
        tris, slots, palette = meshio.read_mesh(data, ext)
        del data
        tris, slots = meshio.simplify(tris, slots, 2_000_000)
        im = meshio.render(tris, meshio.slot_colors(slots, palette), RENDER_SIZE)
        out = io.BytesIO()
        im.save(out, "PNG", optimize=True)
        return out.getvalue(), "render"
    except Exception:
        return None, None


# ---------------------------------------------------------------- G-code
def _block(begin_raw, kind, w, h, im):
    """The new lines of one block (begin line and data lines), in the begin line's own prefix and line ending."""
    m = _BEGIN_RAW.match(begin_raw)
    eol = m.group(6) or b"\n"
    b64 = base64.b64encode(_fit(im, w, h, kind))
    lines = [m.group(1) + b"%dx%d" % (w, h) + (m.group(4) or b" ") + b"%d" % len(b64) + m.group(5) + eol]
    lines += [b"; " + b64[i:i + ROW] + eol for i in range(0, len(b64), ROW)]
    return b"".join(lines)


def replace_thumbnails(gcode_path, png_bytes, out_path=None, source=None):
    """Swap every PNG/JPG thumbnail block in the G-code's header for `png_bytes` cut to the block's size.
    QOI blocks are kept as they are (listed in "skipped"). Everything else is copied byte for byte. The result goes
    to `out_path` (default: the file itself) through a temp file beside it and one rename.
    Returns {"changed", "sizes", "skipped", "source"}; raises ThumbError (the file untouched) on a bad picture."""
    im = _open_picture(png_bytes)
    out_path = out_path or gcode_path
    in_place = os.path.abspath(out_path) == os.path.abspath(gcode_path)
    sizes, skipped = [], []
    fd, tmp = tempfile.mkstemp(prefix=".thumbs-", suffix=".tmp", dir=os.path.dirname(os.path.abspath(out_path)))
    try:
        with open(gcode_path, "rb") as src, os.fdopen(fd, "wb") as dst:
            pos = 0
            cur = None                      # [begin line, kind, w, h, original lines]
            while pos < HEAD_MAX:
                raw = src.readline(HEAD_MAX)
                if not raw:
                    break
                pos += len(raw)
                line = raw.decode("latin-1").strip()
                if cur is None:
                    m = _THUMB_RE.match(line)
                    if m:
                        cur = [raw, (m.group(1) or "PNG").upper(), int(m.group(2)), int(m.group(3)), [raw]]
                        continue
                    dst.write(raw)
                    if line and not line.startswith(";"):
                        break               # the first command ends the header
                    continue
                cur[4].append(raw)
                if _THUMB_END_RE.match(line):
                    begin, kind, w, h, orig = cur
                    cur = None
                    if kind == "QOI" or not (0 < w <= 4096 and 0 < h <= 4096):
                        skipped.append(f"{w}x{h} {kind}")
                        dst.write(b"".join(orig))
                        continue
                    dst.write(_block(begin, kind, w, h, im))
                    dst.write(raw)          # the end line as it was
                    sizes.append(f"{w}x{h}")
            if cur is not None:             # a block that never ends: keep it as written
                dst.write(b"".join(cur[4]))
            shutil.copyfileobj(src, dst, 1024 * 1024)
        changed = bool(sizes)
        if changed or not in_place:
            try:
                shutil.copymode(gcode_path, tmp)
            except OSError:
                pass
            os.replace(tmp, out_path)
        else:
            os.unlink(tmp)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return {"changed": changed, "sizes": sizes, "skipped": skipped, "source": source}


# ---------------------------------------------------------------- command line
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="gcode_thumbs", description="Put the true picture into a G-code's thumbnails.")
    ap.add_argument("gcode")
    ap.add_argument("--from", dest="project", required=True, help="the project 3MF the G-code was sliced from")
    ap.add_argument("--plate", type=int, default=1)
    ap.add_argument("--out", default=None, help="write here instead of replacing the G-code")
    a = ap.parse_args(argv)
    try:
        if not os.path.isfile(a.gcode):
            raise ThumbError("no such G-code file")
        png, source = picture_for(a.project, plate=a.plate)
        if png is None:
            raise ThumbError("no picture in the project and its model could not be drawn")
        res = replace_thumbnails(a.gcode, png, a.out, source)
    except (ThumbError, OSError) as e:
        print(json.dumps({"changed": False, "error": str(e)}))
        return 1
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
