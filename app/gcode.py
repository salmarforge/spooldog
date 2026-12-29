"""Facts and pictures from sliced G-code (OrcaSlicer, its Snapmaker build, Bambu Studio, PrusaSlicer-style comments).

Only the comment header (up to the first real command) and the last TAIL bytes are read, never the whole file
into memory. Facts are cached per path and version (mtime and size), in memory and as small JSON files in the
cache folder, so a folder of G-code lists fast after its first look.
"""
import base64
import binascii
import hashlib
import json
import os
import re
import threading

from config import CACHE

HEAD_MAX = 4 * 1024 * 1024      # thumbnails plus a Bambu-style config block at the top fit well inside this
TAIL = 256 * 1024               # Orca's footer: "filament used" lines and its config block
CHUNK = 64 * 1024
FACTS_VERSION = 2

_THUMB_RE = re.compile(r"^;\s*thumbnail(?:_(PNG|JPG|QOI))?\s+begin\s+(\d+)x(\d+)", re.I)
_THUMB_END_RE = re.compile(r"^;\s*thumbnail(?:_(?:PNG|JPG|QOI))?\s+end", re.I)
_KV_RE = re.compile(r"^;\s*([A-Za-z][^=:]*?)\s*(?:=|:)\s*(.*)$")
_TIME_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([dhms])", re.I)
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _seconds(s):
    """'1d 2h 14m 3s' (or a plain number of seconds) to seconds; None if it is neither."""
    s = (s or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return int(float(s))
    parts = _TIME_RE.findall(s)
    if not parts:
        return None
    mult = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return int(sum(float(n) * mult[u.lower()] for n, u in parts))


def _nums(s):
    return [float(x) for x in _NUM_RE.findall(s or "")]


def _list(s):
    """One entry per slot: an empty one stays, so the later ones keep their place."""
    return [x.strip().strip('"') for x in re.split(r"[;,]", s or "")]


# ------------------------------------------------------------------ reading
def _head_lines(chunks):
    """Comment lines from the start until the first command (or HEAD_MAX), as text; also returns whether it ended."""
    buf = bytearray()
    for chunk in chunks:
        start = len(buf)
        buf += chunk
        # The first line that is neither blank nor a comment ends the header
        i = buf.rfind(b"\n", 0, start) + 1 if start else 0
        while True:
            j = buf.find(b"\n", i)
            if j < 0:
                break
            line = buf[i:j].strip()
            if line and not line.startswith(b";"):
                return bytes(buf[:i])
            i = j + 1
        if len(buf) >= HEAD_MAX:
            return bytes(buf[:HEAD_MAX])
    return bytes(buf)


def read_file(path):
    """(head, tail) bytes of a G-code file on disk."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        def chunks():
            while True:
                c = f.read(CHUNK)
                if not c:
                    return
                yield c
        head = _head_lines(chunks())
        f.seek(max(0, size - TAIL))
        tail = f.read(TAIL)
    if size <= len(head) + TAIL:
        tail = tail[max(0, len(head) - max(0, size - TAIL)):]       # don't read the header's lines twice
    return head, tail


def read_stream(chunks):
    """(head, tail) from a stream of chunks (a file inside a pack): the head, then only the last TAIL bytes kept."""
    it = iter(chunks)
    pending = []

    def first():
        for c in it:
            pending.append(c)
            yield c
    head = _head_lines(first())
    rest = b"".join(pending)[len(head):]
    tail = bytearray(rest[-TAIL:])
    for c in it:
        tail += c
        if len(tail) > 2 * TAIL:
            del tail[:-TAIL]
    return head, bytes(tail[-TAIL:])


# ------------------------------------------------------------------ parsing
def thumbnails(head):
    """[(kind, w, h, bytes)] of the pictures embedded in the header, as written (base64 decoded)."""
    out = []
    cur = None
    for raw in head.split(b"\n"):
        line = raw.decode("latin-1").strip()
        if cur is None:
            m = _THUMB_RE.match(line)
            if m:
                cur = [(m.group(1) or "PNG").upper(), int(m.group(2)), int(m.group(3)), []]
            continue
        if _THUMB_END_RE.match(line):
            try:
                out.append((cur[0], cur[1], cur[2], base64.b64decode("".join(cur[3]))))
            except (binascii.Error, ValueError):
                pass
            cur = None
            continue
        cur[3].append(line.lstrip(";").strip())
    return out


def best_picture(head):
    """The largest PNG in the header, else the largest JPG, else the largest QOI: (kind, w, h, bytes) or None."""
    pics = thumbnails(head)
    for kind in ("PNG", "JPG", "QOI"):
        same = [p for p in pics if p[0] == kind and p[3]]
        if same:
            return max(same, key=lambda p: p[1] * p[2])
    return None


def parse(head, tail):
    """The facts a card and the details sheet show; missing ones are left out."""
    kv = {}
    slicer = None
    # Of the tail only the comment block after the last command counts (the body has per-layer comments
    # such as "; LAYER_HEIGHT: 0.08" that are not the print's settings)
    lines = tail.split(b"\n")
    for i in range(len(lines) - 1, -1, -1):
        s = lines[i].strip()
        if s and not s.startswith(b";"):
            tail = b"\n".join(lines[i + 1:])
            break
    for blob in (head, tail):
        in_thumb = False
        for raw in blob.split(b"\n"):
            if not raw.startswith(b";"):
                continue
            line = raw.decode("utf-8", "replace").strip()
            if _THUMB_RE.match(line):
                in_thumb = True
                continue
            if in_thumb:
                in_thumb = not _THUMB_END_RE.match(line)
                continue
            if slicer is None:
                m = re.match(r"^;\s*generated by\s+(.+?)(?:\s+on\s+\d{4}-.*)?$", line, re.I)
                if m:
                    slicer = m.group(1).strip()
                    continue
            # "; model printing time: 2h 10m; total estimated time: 2h 14m" (Orca and Bambu header)
            if "total estimated time" in line:
                m = re.search(r"total estimated time\s*[:=]\s*([^;]+)", line)
                if m:
                    kv.setdefault("total estimated time", m.group(1).strip())
                continue
            m = _KV_RE.match(line)
            if m:
                kv.setdefault(m.group(1).strip().lower(), m.group(2).strip())

    out = {"v": FACTS_VERSION}
    if slicer:
        out["slicer"] = slicer[:60]
    for k in ("total estimated time", "estimated printing time (normal mode)", "estimated printing time", "time"):
        t = _seconds(kv.get(k))
        if t:
            out["time"] = t
            break

    grams = _nums(kv.get("filament used [g]"))
    mm = _nums(kv.get("filament used [mm]"))
    if not grams:
        grams = _nums(kv.get("total filament weight [g]"))
    if not mm:
        mm = _nums(kv.get("total filament length [mm]"))
    colours = _list(kv.get("filament_colour") or kv.get("extruder_colour"))
    types = _list(kv.get("filament_type"))
    n = max(len(grams), len(mm))
    fil = []
    for i in range(n):
        g = grams[i] if i < len(grams) else None
        l_mm = mm[i] if i < len(mm) else None
        if not (g or l_mm):
            continue            # a slot this print does not use
        f = {"slot": i + 1}
        if g is not None:
            f["g"] = round(g, 2)
        if l_mm is not None:
            f["mm"] = round(l_mm, 1)
        if i < len(colours) and re.fullmatch(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", colours[i]):
            f["colour"] = colours[i][:7].upper()
        if i < len(types) and types[i]:
            f["type"] = types[i][:20]
        fil.append(f)
    if fil:
        out["filaments"] = fil
    total = _nums(kv.get("total filament used [g]")) or _nums(kv.get("total filament weight [g]"))
    if total and (len(total) == 1 or not grams):
        out["grams"] = round(sum(total), 2)
    elif grams:
        out["grams"] = round(sum(grams), 2)

    lh = _nums(kv.get("layer_height") or kv.get("layer height"))
    if lh and 0 < lh[0] < 5:
        out["layer"] = lh[0]
    nz = _nums(kv.get("nozzle_diameter"))
    if nz and 0 < nz[0] < 5:
        out["nozzle"] = nz[0]
    for k in ("printer_model", "printer_settings_id", "printer_name"):
        p = (kv.get(k) or "").strip().strip('"')
        if p:
            out["printer"] = p[:60]
            break
    pic = best_picture(head)
    if pic:
        out["picture"] = f"{pic[1]}x{pic[2]}"
    return out


# ------------------------------------------------------------------ cache
_mem = {}
_lock = threading.Lock()


def _cache_file(rel, version):
    k = hashlib.sha1(f"{rel}|{version}|{FACTS_VERSION}".encode()).hexdigest()
    return os.path.join(CACHE, "gcode", k[:2], k + ".json")


def facts(rel, version, reader):
    """Facts for a library path at a version; reader() gives (head, tail) when they are not cached yet."""
    key = (rel, version)
    with _lock:
        hit = _mem.get(key)
    if hit is not None:
        return hit
    path = _cache_file(rel, version)
    try:
        with open(path, encoding="utf-8") as f:
            out = json.load(f)
    except (OSError, ValueError):
        out = None
    if out is None:
        try:
            out = parse(*reader())
        except Exception:
            return None         # unreadable now: try again next time
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(out, f)
            os.replace(tmp, path)
        except OSError:
            pass
    with _lock:
        if len(_mem) > 5000:
            _mem.clear()
        _mem[key] = out
    return out

