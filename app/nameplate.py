"""The server's half of the nameplate form. The page builds the tag itself (static/js/tag/); here are the letters,
icons and QR codes it builds from, and what is done with the finished bodies: check them, write the 3MF, lay many
out on the printer's plates, and save.

Pure Python + numpy only. Ships an OFL bold sans TrueType font in app/fonts/.
"""
import errno
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import struct
import threading
from xml.etree import ElementTree as _ET
from xml.sax.saxutils import escape as _xml_escape
import zipfile

import numpy as np

import plateicons

from names import clip_name

DEFAULT_FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "AtkinsonHyperlegible-Bold.ttf")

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
_BATCH_GAP_MM = 3.0
_BATCH_EDGE_MARGIN_MM = 5.0
_FALLBACK_BED_MM = (220.0, 220.0)
_DEFAULT_NOZZLE_MM = 0.4
_MIN_NOZZLE_MM = 0.1
_MAX_NOZZLE_MM = 2.0
_DRAFT_LOCK = threading.Lock()
_DRAFT_GONE = "This nameplate is no longer on the server. Go back to the form and make it again."
_QR_MAX_CHARS = 100
_QR_TEXT_ERROR = "QR text must be a link or a short note of at most 100 characters."
_QR_TOO_LONG_ERROR = "That QR text is too long for the back of a nameplate."
_ICON_FLAT_TOL = 0.004
_ICON_LABELS = {
    "waves": "NFC waves",
    "star": "Star",
    "heart": "Heart",
    "paw": "Paw print",
    "wrench": "Wrench",
    "gear": "Gear",
    "home": "House",
    "smile": "Smiley",
    "trophy": "Trophy",
}
_MAX_SVG_CHARS = 60_000
_MAX_SVG_CONTOURS = 80
_MAX_SVG_POINTS = 3000
_MAX_SVG_RAW_POINTS = 50_000     # of all curves as they are drawn, before they are tidied
_MAX_SVG_REACH = 1e9
_SVG_TOO_MANY_ERROR = "This SVG has too many shapes to build. Save it as a simpler logo and try again."
_SVG_INVALID_ERROR = "This SVG is not valid, so it cannot be read."
_SVG_SHAPE_ERROR = (
    "This SVG has no closed shapes to build. A logo needs filled paths, rectangles, circles, "
    "ellipses or polygons."
)
_SVG_UNSUPPORTED_ERROR = (
    "This SVG uses shapes we cannot build. Keep it to filled paths, rectangles, circles and polygons."
)


# ---------------------------------------------------------------- TrueType glyf reader

# Limits on what a font file may make the reader do; no real font comes near them.
_MAX_CMAP_CODES = 0x10000
_MAX_KERN_PAIRS = 200_000
_MAX_GLYPH_POINTS = 20_000

class _TTFont:
    """Minimal TrueType (glyf/loca/cmap-4/hmtx/kern) outline reader."""

    def __init__(self, path: str):
        with open(path, "rb") as f:
            data = f.read()
        self._data = data
        if len(data) < 12:
            raise ValueError("font file too small")
        sfnt, num_tables = struct.unpack(">IH", data[:6])
        if sfnt not in (0x00010000, 0x74727565, 0x4F54544F):  # 1.0, 'true' or 'OTTO'
            raise ValueError("not a TrueType glyf font")
        tables = {}
        for i in range(num_tables):
            off = 12 + i * 16
            tag, _chk, toff, tlen = struct.unpack(">4sIII", data[off:off + 16])
            tables[tag.decode("latin1")] = (toff, tlen)
        cff = sfnt == 0x4F54544F and hasattr(self, "_load_outlines")
        for req in ("head", "hhea", "hmtx", "maxp", "cmap", *(("CFF ",) if cff else ("loca", "glyf"))):
            if req not in tables:
                raise ValueError(f"font missing required table {req}")
        self._tables = tables

        # head
        hoff, _ = tables["head"]
        self.units_per_em = struct.unpack(">H", data[hoff + 18:hoff + 20])[0]
        self._loca_fmt = struct.unpack(">h", data[hoff + 50:hoff + 52])[0]

        # maxp
        moff, _ = tables["maxp"]
        self.num_glyphs = struct.unpack(">H", data[moff + 4:moff + 6])[0]

        # hhea
        hhoff, _ = tables["hhea"]
        self.ascender, self.descender, self.line_gap = struct.unpack(">hhh", data[hhoff + 4:hhoff + 10])
        num_hmetrics = struct.unpack(">H", data[hhoff + 34:hhoff + 36])[0]

        # OS/2 (cap height)
        self.cap_height = 0
        if "OS/2" in tables:
            ooff, olen = tables["OS/2"]
            ver = struct.unpack(">H", data[ooff:ooff + 2])[0]
            if ver >= 2 and olen >= 90:
                self.cap_height = struct.unpack(">h", data[ooff + 88:ooff + 90])[0]
        if self.cap_height <= 0:
            self.cap_height = int(round(self.units_per_em * 0.7))

        # hmtx
        hm_off, _ = tables["hmtx"]
        self._adv = [0] * self.num_glyphs
        self._lsb = [0] * self.num_glyphs
        last_adv = 0
        for g in range(min(num_hmetrics, self.num_glyphs)):
            adv, lsb = struct.unpack(">Hh", data[hm_off + g * 4:hm_off + g * 4 + 4])
            self._adv[g] = adv
            self._lsb[g] = lsb
            last_adv = adv
        extra_off = hm_off + num_hmetrics * 4
        for g in range(num_hmetrics, self.num_glyphs):
            self._adv[g] = last_adv
            self._lsb[g] = struct.unpack(">h", data[extra_off + (g - num_hmetrics) * 2:
                                                    extra_off + (g - num_hmetrics) * 2 + 2])[0]

        self._cmap = self._parse_cmap4()
        self._kern = self._parse_kern()
        self._raw_cache = {}
        if cff:
            self._load_outlines()
            return

        # loca
        loff, _ = tables["loca"]
        if self._loca_fmt == 0:
            raw = struct.unpack(f">{self.num_glyphs + 1}H", data[loff:loff + (self.num_glyphs + 1) * 2])
            self._loca = [x * 2 for x in raw]
        else:
            self._loca = list(struct.unpack(f">{self.num_glyphs + 1}I", data[loff:loff + (self.num_glyphs + 1) * 4]))

        self._glyf_off = tables["glyf"][0]

    def _parse_cmap4(self):
        data = self._data
        coff, _ = self._tables["cmap"]
        nsub = struct.unpack(">H", data[coff + 2:coff + 4])[0]
        chosen = None
        for i in range(nsub):
            pid, eid, sub = struct.unpack(">HHI", data[coff + 4 + i * 8:coff + 12 + i * 8])
            fmt = struct.unpack(">H", data[coff + sub:coff + sub + 2])[0]
            if fmt != 4:
                continue
            if (pid == 3 and eid == 1) or (pid == 0 and eid in (3, 4)):
                chosen = coff + sub
                if pid == 3:
                    break
            elif chosen is None:
                chosen = coff + sub
        if chosen is None:
            raise ValueError("font has no cmap format 4 subtable")

        seg_count = struct.unpack(">H", data[chosen + 6:chosen + 8])[0] // 2
        p = chosen + 14
        end_codes = struct.unpack(f">{seg_count}H", data[p:p + 2 * seg_count])
        p += 2 * seg_count + 2  # reservedPad
        start_codes = struct.unpack(f">{seg_count}H", data[p:p + 2 * seg_count])
        p += 2 * seg_count
        id_deltas = struct.unpack(f">{seg_count}h", data[p:p + 2 * seg_count])
        p += 2 * seg_count
        range_off_base = p
        id_ranges = struct.unpack(f">{seg_count}H", data[p:p + 2 * seg_count])

        cmap = {}
        covered = 0
        for i in range(seg_count):
            sc, ec = start_codes[i], end_codes[i]
            if sc == 0xFFFF and ec == 0xFFFF:
                break
            covered += max(0, ec - sc + 1)
            if covered > _MAX_CMAP_CODES:
                raise ValueError("the font's letter map is too large")
            delta = id_deltas[i]
            roff = id_ranges[i]
            if roff == 0:
                for cp in range(sc, ec + 1):
                    gid = (cp + delta) & 0xFFFF
                    if gid:
                        cmap[cp] = gid
            else:
                for cp in range(sc, ec + 1):
                    addr = range_off_base + 2 * i + roff + 2 * (cp - sc)
                    g = struct.unpack(">H", data[addr:addr + 2])[0]
                    if g:
                        gid = (g + delta) & 0xFFFF
                        if gid:
                            cmap[cp] = gid
        return cmap

    def _parse_kern(self):
        kern = {}
        if "kern" not in self._tables:
            return kern
        data = self._data
        koff, klen = self._tables["kern"]
        if klen < 4:
            return kern
        ver, ntables = struct.unpack(">HH", data[koff:koff + 4])
        if ver != 0:
            return kern
        p = koff + 4
        read = 0
        for _ in range(ntables):
            if p + 6 > koff + klen:
                break
            _sver, slen, cov = struct.unpack(">HHH", data[p:p + 6])
            if slen < 14 or read >= _MAX_KERN_PAIRS:
                break
            fmt = cov >> 8
            horiz = cov & 1
            if fmt == 0 and horiz and p + 14 <= koff + klen:
                npairs = struct.unpack(">H", data[p + 6:p + 8])[0]
                q = p + 14
                npairs = min(npairs, _MAX_KERN_PAIRS - read)
                read += npairs
                for _ in range(npairs):
                    if q + 6 > koff + klen:
                        break
                    left, right, val = struct.unpack(">HHh", data[q:q + 6])
                    kern[(left, right)] = val
                    q += 6
            p += slen
        return kern

    def glyph_id(self, ch: str) -> int:
        return self._cmap.get(ord(ch), 0)

    def advance(self, gid: int) -> int:
        return self._adv[gid] if 0 <= gid < self.num_glyphs else 0

    def kerning(self, left_gid: int, right_gid: int) -> int:
        return self._kern.get((left_gid, right_gid), 0)

    def _read_glyph_raw(self, gid: int, depth: int = 0):
        """Return list of contours, each a list of (x, y, on_curve) in font units."""
        if gid in self._raw_cache:
            return self._raw_cache[gid]
        if depth > 8 or gid < 0 or gid >= self.num_glyphs:
            return []
        o0, o1 = self._loca[gid], self._loca[gid + 1]
        if o0 == o1:
            return []
        data = self._data
        p = self._glyf_off + o0
        n_contours = struct.unpack(">h", data[p:p + 2])[0]
        p += 10  # skip n_contours + xMin, yMin, xMax, yMax

        if n_contours >= 0:
            if n_contours == 0:
                return []
            end_pts = struct.unpack(f">{n_contours}H", data[p:p + 2 * n_contours])
            p += 2 * n_contours
            n_pts = end_pts[-1] + 1
            if n_pts > _MAX_GLYPH_POINTS:
                raise ValueError("a letter in this font has too many points")
            instr_len = struct.unpack(">H", data[p:p + 2])[0]
            p += 2 + instr_len

            flags = []
            while len(flags) < n_pts:
                fl = data[p]
                p += 1
                flags.append(fl)
                if fl & 0x08:  # repeat
                    rep = data[p]
                    p += 1
                    flags.extend([fl] * rep)

            xs = [0] * n_pts
            x = 0
            for i, fl in enumerate(flags):
                if fl & 0x02:
                    dx = data[p]
                    p += 1
                    x += dx if (fl & 0x10) else -dx
                elif not (fl & 0x10):
                    dx = struct.unpack(">h", data[p:p + 2])[0]
                    p += 2
                    x += dx
                xs[i] = x

            ys = [0] * n_pts
            y = 0
            for i, fl in enumerate(flags):
                if fl & 0x04:
                    dy = data[p]
                    p += 1
                    y += dy if (fl & 0x20) else -dy
                elif not (fl & 0x20):
                    dy = struct.unpack(">h", data[p:p + 2])[0]
                    p += 2
                    y += dy
                ys[i] = y

            contours = []
            start = 0
            for ep in end_pts:
                contours.append([(float(xs[i]), float(ys[i]), bool(flags[i] & 0x01)) for i in range(start, ep + 1)])
                start = ep + 1
            self._raw_cache[gid] = contours
            return contours

        # Composite glyph (n_contours < 0)
        contours = []
        size = 0
        while True:
            cflags, cgid = struct.unpack(">HH", data[p:p + 4])
            p += 4
            if cflags & 0x0001:  # ARG_1_AND_2_ARE_WORDS
                a1, a2 = struct.unpack(">hh" if (cflags & 0x0002) else ">HH", data[p:p + 4])
                p += 4
            else:
                a1, a2 = struct.unpack(">bb" if (cflags & 0x0002) else ">BB", data[p:p + 2])
                p += 2
            dx, dy = (float(a1), float(a2)) if (cflags & 0x0002) else (0.0, 0.0)
            m00, m01, m10, m11 = 1.0, 0.0, 0.0, 1.0
            if cflags & 0x0008:  # WE_HAVE_A_SCALE
                s = struct.unpack(">h", data[p:p + 2])[0] / 16384.0
                p += 2
                m00 = m11 = s
            elif cflags & 0x0040:  # WE_HAVE_AN_X_AND_Y_SCALE
                sx, sy = struct.unpack(">hh", data[p:p + 4])
                p += 4
                m00, m11 = sx / 16384.0, sy / 16384.0
            elif cflags & 0x0080:  # WE_HAVE_A_TWO_BY_TWO
                a, b, c, d = struct.unpack(">hhhh", data[p:p + 8])
                p += 8
                m00, m01, m10, m11 = a / 16384.0, b / 16384.0, c / 16384.0, d / 16384.0

            sub_contours = self._read_glyph_raw(cgid, depth + 1)
            size += sum(len(sc) + 1 for sc in sub_contours)
            if size > _MAX_GLYPH_POINTS:
                raise ValueError("a letter in this font has too many points")
            det = m00 * m11 - m01 * m10
            for sc in sub_contours:
                transformed = [(m00 * x + m10 * y + dx, m01 * x + m11 * y + dy, on) for (x, y, on) in sc]
                if det < 0:
                    transformed.reverse()
                contours.append(transformed)

            if not (cflags & 0x0020):  # MORE_COMPONENTS
                break
        self._raw_cache[gid] = contours
        return contours

    def glyph_polygons(self, gid: int, scale: float, flat_tol_mm: float = 0.05):
        """Return flattened 2D contours in mm (list of list of (x, y)) for glyph gid."""
        raw = self._read_glyph_raw(gid)
        if not raw:
            return []
        tol_fu = max(flat_tol_mm / max(scale, 1e-9), 0.1)
        out = []
        for contour in raw:
            pts = _flatten_tt_contour(contour, tol_fu)
            if len(pts) >= 3:
                scaled = [(x * scale, y * scale) for (x, y) in pts]
                cleaned = _clean_polygon(scaled)
                if len(cleaned) >= 3 and abs(_signed_area(cleaned)) > 1e-6:
                    out.append(cleaned)
        return out


def _flatten_quad(p0, p1, p2, tol, out, depth=0):
    """Recursively flatten quadratic Bezier (p0, p1, p2) into `out` (excluding p0, including p2)."""
    # Midpoint deviation from chord p0-p2 is 0.25 * |p0 - 2*p1 + p2|
    dx = p0[0] - 2.0 * p1[0] + p2[0]
    dy = p0[1] - 2.0 * p1[1] + p2[1]
    if depth >= 10 or (dx * dx + dy * dy) <= (4.0 * tol) ** 2:
        out.append(p2)
        return
    m01 = ((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5)
    m12 = ((p1[0] + p2[0]) * 0.5, (p1[1] + p2[1]) * 0.5)
    mid = ((m01[0] + m12[0]) * 0.5, (m01[1] + m12[1]) * 0.5)
    _flatten_quad(p0, m01, mid, tol, out, depth + 1)
    _flatten_quad(mid, m12, p2, tol, out, depth + 1)


def _flatten_tt_contour(contour, tol):
    """Expand TrueType on/off-curve contour into flattened 2D points."""
    n = len(contour)
    if n < 2:
        return []
    # Find first on-curve point; if none, start at midpoint of last and first
    first_on = next((i for i, p in enumerate(contour) if p[2]), None)
    if first_on is None:
        start = ((contour[-1][0] + contour[0][0]) * 0.5, (contour[-1][1] + contour[0][1]) * 0.5)
        seq = list(contour)
    else:
        start = (contour[first_on][0], contour[first_on][1])
        seq = contour[first_on + 1:] + contour[:first_on]

    out = [start]
    cur = start
    i = 0
    m = len(seq)
    while i < m:
        x, y, on = seq[i]
        if on:
            pt = (x, y)
            out.append(pt)
            cur = pt
            i += 1
        else:
            ctrl = (x, y)
            if i + 1 < m:
                nx, ny, non = seq[i + 1]
                if non:
                    end = (nx, ny)
                    i += 2
                else:
                    end = ((x + nx) * 0.5, (y + ny) * 0.5)
                    i += 1
            else:
                end = start
                i += 1
            _flatten_quad(cur, ctrl, end, tol, out)
            cur = end
    # Close back to start if last point isn't start
    if len(out) > 1 and (out[-1][0] - out[0][0]) ** 2 + (out[-1][1] - out[0][1]) ** 2 < 1e-12:
        out.pop()
    return out


# ---------------------------------------------------------------- 2D polygon geometry & triangulation

def _signed_area(pts) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    a = 0.0
    x0, y0 = pts[-1]
    for x1, y1 in pts:
        a += x0 * y1 - x1 * y0
        x0, y0 = x1, y1
    return 0.5 * a


def _clean_polygon(pts, eps: float = 1e-5):
    """Remove duplicate consecutive vertices and collinear vertices."""
    if not pts:
        return []
    # Deduplicate consecutive points
    dedup = [pts[0]]
    eps2 = eps * eps
    for p in pts[1:]:
        dx, dy = p[0] - dedup[-1][0], p[1] - dedup[-1][1]
        if dx * dx + dy * dy > eps2:
            dedup.append(p)
    while len(dedup) > 1:
        dx, dy = dedup[-1][0] - dedup[0][0], dedup[-1][1] - dedup[0][1]
        if dx * dx + dy * dy <= eps2:
            dedup.pop()
        else:
            break
    if len(dedup) < 3:
        return dedup

    # Remove strictly collinear vertices (iterative pass)
    changed = True
    cur = dedup
    while changed and len(cur) >= 3:
        changed = False
        nxt = []
        n = len(cur)
        for i in range(n):
            a = cur[(i - 1) % n]
            b = cur[i]
            c = cur[(i + 1) % n]
            abx, aby = b[0] - a[0], b[1] - a[1]
            bcx, bcy = c[0] - b[0], c[1] - b[1]
            cross = abx * bcy - aby * bcx
            dot = abx * bcx + aby * bcy
            # Drop collinear point if it lies on segment a-c (dot >= 0) or is a zero-width spike
            l2 = (abx * abx + aby * aby) * (bcx * bcx + bcy * bcy)
            if l2 == 0.0 or (cross * cross <= 1e-14 * l2 and dot >= 0.0):
                changed = True
            else:
                nxt.append(b)
        cur = nxt
    return cur


def _point_in_polygon(px: float, py: float, poly) -> bool:
    """Ray-casting point-in-polygon test."""
    inside = False
    x1, y1 = poly[-1]
    for x2, y2 in poly:
        if (y1 > py) != (y2 > py):
            x_int = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_int:
                inside = not inside
        x1, y1 = x2, y2
    return inside


def _classify_contours(contours):
    """Group TrueType contours into [(outer_ccw, [hole_cw, ...]), ...].

    Outer vs. hole is decided from the font's contour winding (in TrueType glyf,
    outers wind CW / negative signed area and holes wind CCW / positive signed
    area) rather than nesting depth alone, so overlapping outers (e.g. the ring
    of Å overlapping the top of A) remain separate outer islands instead of
    being misclassified as holes. Each hole is attached to the smallest outer
    that contains it.
    """
    n = len(contours)
    if n == 0:
        return []
    signed_areas = [_signed_area(c) for c in contours]
    areas = [abs(a) for a in signed_areas]

    # Largest contour is always an outer; use its winding sign (CW in TrueType).
    largest_idx = max(range(n), key=lambda i: areas[i])
    outer_is_cw = signed_areas[largest_idx] < 0

    outer_indices = [i for i in range(n) if (signed_areas[i] < 0) == outer_is_cw]
    hole_indices = [i for i in range(n) if (signed_areas[i] < 0) != outer_is_cw]

    groups = {}
    for i in outer_indices:
        c = list(contours[i])
        if signed_areas[i] < 0:
            c.reverse()
        groups[i] = (c, [])

    for i in hole_indices:
        hole = contours[i]
        best_parent = -1
        best_area = float("inf")
        for j in outer_indices:
            if areas[j] <= areas[i]:
                continue
            # Check first vertex; fall back to any vertex in case first lies on an edge
            if _point_in_polygon(hole[0][0], hole[0][1], contours[j]) or any(
                _point_in_polygon(px, py, contours[j]) for px, py in hole[1:]
            ):
                if areas[j] < best_area:
                    best_area = areas[j]
                    best_parent = j
        if best_parent in groups:
            c = list(hole)
            if signed_areas[i] > 0:
                c.reverse()
            groups[best_parent][1].append(c)

    return list(groups.values())


def _cross2(ax, ay, bx, by, cx, cy) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segments_intersect_proper(ax, ay, bx, by, cx, cy, dx, dy) -> bool:
    """True if open segments AB and CD intersect (or touch strictly inside)."""
    c1 = _cross2(ax, ay, bx, by, cx, cy)
    c2 = _cross2(ax, ay, bx, by, dx, dy)
    c3 = _cross2(cx, cy, dx, dy, ax, ay)
    c4 = _cross2(cx, cy, dx, dy, bx, by)
    if (c1 > 1e-12 and c2 < -1e-12) or (c1 < -1e-12 and c2 > 1e-12):
        if (c3 > 1e-12 and c4 < -1e-12) or (c3 < -1e-12 and c4 > 1e-12):
            return True
    return False


# ---------------------------------------------------------------- Outlines

def _rounded_rect_contour(w: float, h: float, corner_r: float, flat_tol: float = 0.05):
    """CCW contour of a rounded rectangle centered at (0, 0) with width w, height h."""
    hw, hh = w * 0.5, h * 0.5
    r = max(0.0, min(corner_r, hw - 0.01, hh - 0.01))
    if r <= 0.01:
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    # Segments per 90-degree corner for chord error <= flat_tol
    cos_arg = max(-1.0, min(1.0, 1.0 - flat_tol / r))
    dtheta = 2.0 * math.acos(cos_arg) if cos_arg < 1.0 else (math.pi * 0.5)
    n_seg = max(4, min(64, int(math.ceil((math.pi * 0.5) / max(dtheta, 1e-4)))))

    corners = [
        (hw - r, -hh + r, -math.pi * 0.5, 0.0),          # bottom-right
        (hw - r, hh - r, 0.0, math.pi * 0.5),             # top-right
        (-hw + r, hh - r, math.pi * 0.5, math.pi),        # top-left
        (-hw + r, -hh + r, math.pi, math.pi * 1.5),       # bottom-left
    ]
    pts = []
    for cx, cy, a0, a1 in corners:
        for k in range(n_seg + 1):
            ang = a0 + (a1 - a0) * (k / n_seg)
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return _clean_polygon(pts)


def _oval_contour(w: float, h: float, flat_tol: float = 0.05):
    """CCW contour of an ellipse centered at (0, 0) with width w, height h."""
    a, b = w * 0.5, h * 0.5
    r_max = max(a, b, 0.1)
    cos_arg = max(-1.0, min(1.0, 1.0 - min(0.5, flat_tol / r_max)))
    dtheta = 2.0 * math.acos(cos_arg) if cos_arg < 1.0 else 0.1
    n_seg = max(48, min(256, int(math.ceil((2.0 * math.pi) / max(dtheta, 1e-4)))))
    # Ensure divisible by 4 so exact extremes (+/-a, 0) and (0, +/-b) are vertices!
    n_seg = ((n_seg + 3) // 4) * 4
    pts = []
    for k in range(n_seg):
        ang = 2.0 * math.pi * k / n_seg
        pts.append((a * math.cos(ang), b * math.sin(ang)))
    return pts


def _circle_hole_contour(cx: float, cy: float, r: float, flat_tol: float = 0.05):
    """CW contour of a circular hole centered at (cx, cy) with radius r."""
    cos_arg = max(-1.0, min(1.0, 1.0 - min(0.5, flat_tol / max(r, 0.1))))
    dtheta = 2.0 * math.acos(cos_arg) if cos_arg < 1.0 else 0.2
    n_seg = max(24, min(128, int(math.ceil((2.0 * math.pi) / max(dtheta, 1e-4)))))
    pts = []
    for k in range(n_seg):
        ang = -2.0 * math.pi * k / n_seg  # negative angle -> CW
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


# ---------------------------------------------------------------- Crossings


def _contour_is_simple(contour) -> bool:
    n = len(contour)
    for i in range(n):
        ax, ay = contour[i]
        bx, by = contour[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            cx, cy = contour[j]
            dx, dy = contour[(j + 1) % n]
            if _segments_intersect_proper(ax, ay, bx, by, cx, cy, dx, dy):
                return False
    return True


def _contours_cross(a, b) -> bool:
    x0, x1 = min(x for x, _ in b), max(x for x, _ in b)
    y0, y1 = min(y for _, y in b), max(y for _, y in b)
    for i in range(len(a)):
        ax, ay = a[i]
        bx, by = a[(i + 1) % len(a)]
        if (ax < x0 and bx < x0) or (ax > x1 and bx > x1) or (ay < y0 and by < y0) or (ay > y1 and by > y1):
            continue        # nowhere near the other shape
        for j in range(len(b)):
            cx, cy = b[j]
            dx, dy = b[(j + 1) % len(b)]
            if _segments_intersect_proper(ax, ay, bx, by, cx, cy, dx, dy):
                return True
    return False


# ---------------------------------------------------------------- Icons & SVG logos


def _orient_group(outer, holes):
    """One solid as (outer_ccw, [hole_cw, ...]), whatever winding the input used."""
    o = _clean_polygon(list(outer))
    if _signed_area(o) < 0.0:
        o.reverse()
    out_holes = []
    for h in holes:
        c = _clean_polygon(list(h))
        if _signed_area(c) > 0.0:
            c.reverse()
        out_holes.append(c)
    return (o, out_holes)


def _shift_contour(contour, dx: float, dy: float):
    return [(x + dx, y + dy) for (x, y) in contour]


def _fit_groups_unit(groups):
    """Centred at the origin, with the longer side of the whole icon measuring 1.0."""
    contours = [c for outer, holes in groups for c in [outer] + list(holes)]
    xs = [x for c in contours for (x, _y) in c]
    ys = [y for c in contours for (_x, y) in c]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    span = max(xmax - xmin, ymax - ymin)
    if span <= 0.0:
        return groups
    scale = 1.0 / span
    cx = 0.5 * (xmin + xmax)
    cy = 0.5 * (ymin + ymax)
    return [
        _orient_group(
            [((x - cx) * scale, (y - cy) * scale) for (x, y) in outer],
            [[((x - cx) * scale, (y - cy) * scale) for (x, y) in h] for h in holes],
        )
        for outer, holes in groups
    ]


def _icon_star():
    pts = []
    for k in range(5):
        a_out = math.pi / 2.0 + k * (2.0 * math.pi / 5.0)
        a_in = a_out + math.pi / 5.0
        pts.append((0.5 * math.cos(a_out), 0.5 * math.sin(a_out)))
        pts.append((0.21 * math.cos(a_in), 0.21 * math.sin(a_in)))
    return [_orient_group(pts, [])]


def _icon_heart():
    pts = []
    steps = 96
    for i in range(steps):
        t = 2.0 * math.pi * i / steps
        pts.append((
            16.0 * math.sin(t) ** 3,
            13.0 * math.cos(t) - 5.0 * math.cos(2.0 * t) - 2.0 * math.cos(3.0 * t) - math.cos(4.0 * t),
        ))
    return [_orient_group(pts, [])]


def _icon_paw():
    pad = _shift_contour(_oval_contour(0.64, 0.50, _ICON_FLAT_TOL), 0.0, -0.22)
    toes = [
        _shift_contour(_circle_hole_contour(0.0, 0.0, 0.130, _ICON_FLAT_TOL), -0.38, 0.19),
        _shift_contour(_circle_hole_contour(0.0, 0.0, 0.135, _ICON_FLAT_TOL), -0.16, 0.37),
        _shift_contour(_circle_hole_contour(0.0, 0.0, 0.135, _ICON_FLAT_TOL), 0.16, 0.37),
        _shift_contour(_circle_hole_contour(0.0, 0.0, 0.130, _ICON_FLAT_TOL), 0.38, 0.19),
    ]
    return [_orient_group(c, []) for c in [pad] + toes]


def _icon_wrench():
    outer = [
        (-0.09, -0.50), (0.09, -0.50), (0.09, 0.052), (0.12, 0.052), (0.24, 0.26),
        (0.12, 0.468), (-0.12, 0.468), (-0.24, 0.26), (-0.12, 0.052), (-0.09, 0.052),
    ]
    hole = _circle_hole_contour(0.0, 0.26, 0.115, _ICON_FLAT_TOL)
    return [_orient_group(outer, [hole])]


def _icon_gear():
    pts = []
    for k in range(8):
        base = k * (math.pi / 4.0)
        for r, a in ((0.36, base - 0.24), (0.50, base - 0.145), (0.50, base + 0.145), (0.36, base + 0.24)):
            pts.append((r * math.cos(a), r * math.sin(a)))
    hole = _circle_hole_contour(0.0, 0.0, 0.17, _ICON_FLAT_TOL)
    return [_orient_group(pts, [hole])]


def _icon_home():
    outer = [
        (-0.34, -0.50), (-0.34, 0.02), (-0.50, 0.02), (0.0, 0.50),
        (0.50, 0.02), (0.34, 0.02), (0.34, -0.50),
    ]
    return [_orient_group(outer, [])]


def _icon_smile():
    mouth = []
    for i in range(13):
        a = math.pi + (math.pi * i / 12.0)
        mouth.append((0.36 * math.cos(a), 0.10 + 0.36 * math.sin(a)))
    for i in range(13):
        a = 2.0 * math.pi - (math.pi * i / 12.0)
        mouth.append((0.24 * math.cos(a), 0.10 + 0.24 * math.sin(a)))
    eyes = [
        _circle_hole_contour(-0.19, 0.16, 0.085, _ICON_FLAT_TOL),
        _circle_hole_contour(0.19, 0.16, 0.085, _ICON_FLAT_TOL),
    ]
    return [_orient_group(_circle_hole_contour(0.0, 0.0, 0.50, _ICON_FLAT_TOL), [mouth] + eyes)]


def _icon_trophy():
    outer = [
        (-0.40, 0.50), (0.40, 0.50), (0.30, 0.05), (0.10, -0.10), (0.05, -0.13), (0.07, -0.32),
        (0.30, -0.35), (0.30, -0.50), (-0.30, -0.50), (-0.30, -0.35), (-0.07, -0.32),
        (-0.05, -0.13), (-0.10, -0.10), (-0.30, 0.05),
    ]
    return [_orient_group(outer, [])]


_SVG_TOKEN_RE = re.compile(r"([A-Za-z])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
_SVG_FUNC_RE = re.compile(r"\b([A-Za-z]+)\s*\(([^()]*)\)")
_SVG_UNSUPPORTED_TRANSFORM = "This SVG uses a transform we cannot apply."


def _svg_numbers(text: str):
    return [float(m[1]) for m in _SVG_TOKEN_RE.findall(text) if m[1]]


def _svg_attr(elem, *names):
    for name in names:
        value = elem.get(name)
        if value is None:
            continue
        if value.strip() == "":
            continue
        return value
    return None


def _svg_style(elem, name):
    """A drawing property, from style="..." (as Inkscape writes it) or from an attribute of its own."""
    found = None
    for rule in (elem.get("style") or "").split(";"):
        key, _, value = rule.partition(":")
        if key.strip().lower() == name:
            found = value.split("!")[0]
    return (found or _svg_attr(elem, name) or "").strip().lower()


def _svg_apply_classes(root):
    """What a <style> sheet says about fill and display, written onto the shapes it names (.a, path, path.a, #id).
    What a shape's own style says still wins."""
    rules = {}
    order = 0
    for sheet in root.iter():
        if _svg_local_name(sheet.tag) != "style":
            continue
        css = re.sub(r"/\*.*?(\*/|$)", " ", "".join(sheet.itertext()), flags=re.S)
        for block in css.split("}"):
            selectors, _, body = block.partition("{")
            said = {}
            for part in body.split(";"):
                key, _, value = part.partition(":")
                if key.strip().lower() in ("fill", "fill-rule", "display") and value.strip():
                    said[key.strip().lower()] = value.strip()
            if not said:
                continue
            for selector in selectors.split(","):
                order += 1
                rank = 2 if "#" in selector else 1 if "." in selector else 0
                have = rules.setdefault(selector.strip(), {})
                for name, value in said.items():
                    have[name] = ((rank, order), value)
    if not rules:
        return
    for elem in root.iter():
        tag = str(elem.tag).rsplit("}", 1)[-1]
        names = [tag, "#" + (elem.get("id") or "")]
        for cls in (elem.get("class") or "").split():
            names += ["." + cls, f"{tag}.{cls}"]
        said = {}
        for selector in names:
            for name, ranked in rules.get(selector, {}).items():
                said[name] = max(said.get(name, ranked), ranked)
        if said:
            css = "".join(f"{name}:{value};" for name, (_, value) in said.items())
            elem.set("style", css + (elem.get("style") or ""))


def _svg_len(value, default: float = 0.0) -> float:
    """A user-unit length, with the few units SVG lets a logo author write."""
    s = str(value).strip().lower()
    if s.endswith("px") or s.endswith("pt"):
        s = s[:-2]
    elif s.endswith("em"):
        return 16.0 * _svg_len(s[:-2], default)
    try:
        return float(s)
    except ValueError:
        return default


def _mat_apply(m, x: float, y: float):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _mat_mul(m1, m2):
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1,
    )


def _parse_svg_transform(value: str):
    """The whole transform list as one matrix, or None if it uses something we do not apply."""
    mat = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for name, arg_text in _SVG_FUNC_RE.findall(value):
        args = _svg_numbers(arg_text)
        kind = name.lower()
        if kind == "translate":
            tx = args[0] if args else 0.0
            ty = args[1] if len(args) > 1 else 0.0
            part = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif kind == "scale":
            sx = args[0] if args else 1.0
            sy = args[1] if len(args) > 1 else sx
            part = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif kind == "rotate":
            angle = math.radians(args[0]) if args else 0.0
            if not math.isfinite(angle):
                raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
            cx = args[1] if len(args) > 2 else 0.0
            cy = args[2] if len(args) > 2 else 0.0
            ca, sa = math.cos(angle), math.sin(angle)
            part = (ca, sa, -sa, ca, cx - ca * cx + sa * cy, cy - sa * cx - ca * cy)
        elif kind in ("skewx", "skewy") and not (args and math.isfinite(args[0])):
            raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
        elif kind == "skewx":
            part = (1.0, 0.0, math.tan(math.radians(args[0])), 1.0, 0.0, 0.0)
        elif kind == "skewy":
            part = (1.0, math.tan(math.radians(args[0])), 0.0, 1.0, 0.0, 0.0)
        elif kind == "matrix" and len(args) == 6:
            part = tuple(args)
        else:
            raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
        if not all(math.isfinite(v) for v in part):
            raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
        mat = _mat_mul(mat, part)   # SVG lists apply right to left, so each part goes on the right
    return mat


def _cubic_is_flat(p0, p1, p2, p3, tol) -> bool:
    """True when both control points sit on the chord p0-p3 within tol."""
    dx, dy = p3[0] - p0[0], p3[1] - p0[1]
    span = dx * dx + dy * dy
    if span <= 1e-12:
        return max(
            math.hypot(p1[0] - p0[0], p1[1] - p0[1]),
            math.hypot(p2[0] - p0[0], p2[1] - p0[1]),
        ) <= tol
    for p in (p1, p2):
        t = ((p[0] - p0[0]) * dx + (p[1] - p0[1]) * dy) / span
        if t < -0.05 or t > 1.05:
            return False
        if math.hypot(p[0] - (p0[0] + t * dx), p[1] - (p0[1] + t * dy)) > tol:
            return False
    return True


def _flatten_cubic(p0, p1, p2, p3, tol, out, depth: int = 0):
    """Flatten a cubic Bezier into `out` (excluding p0, including p3)."""
    if depth >= 12 or _cubic_is_flat(p0, p1, p2, p3, tol):
        out.append(p3)
        return
    m01 = tuple(0.5 * (a + b) for a, b in zip(p0, p1))
    m12 = tuple(0.5 * (a + b) for a, b in zip(p1, p2))
    m23 = tuple(0.5 * (a + b) for a, b in zip(p2, p3))
    m012 = tuple(0.5 * (a + b) for a, b in zip(m01, m12))
    m123 = tuple(0.5 * (a + b) for a, b in zip(m12, m23))
    mid = tuple(0.5 * (a + b) for a, b in zip(m012, m123))
    _flatten_cubic(p0, m01, m012, mid, tol, out, depth + 1)
    _flatten_cubic(mid, m123, m23, p3, tol, out, depth + 1)


def _flatten_arc(p0, rx, ry, turn, large, sweep, p1, tol, out):
    """An SVG arc as cubics of a quarter turn at most, into `out` (excluding p0, including p1)."""
    rx, ry = abs(rx), abs(ry)
    if not all(math.isfinite(v) for v in (*p0, *p1, rx, ry, turn)):
        raise ValueError(_SVG_UNSUPPORTED_ERROR)
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    hx, hy = 0.5 * (p0[0] - p1[0]), 0.5 * (p0[1] - p1[1])
    x, y = cos * hx + sin * hy, cos * hy - sin * hx
    reach = math.hypot(x / rx, y / ry) if rx and ry else 0.0
    if not 0.0 < reach < _MAX_SVG_REACH:      # no radius or nowhere to go: a straight line
        out.append(p1)
        return
    if reach > 1.0:                            # radii too small to get there are grown until they do
        rx, ry = rx * reach, ry * reach
    ux, uy = x / rx, y / ry
    off = math.sqrt(max(0.0, 1.0 / (ux * ux + uy * uy) - 1.0)) * (-1.0 if large == sweep else 1.0)
    cu, cv = off * uy, -off * ux               # the centre, on the circle the ellipse is stretched from
    a0 = math.atan2(uy - cv, ux - cu)
    delta = math.atan2(-uy - cv, -ux - cu) - a0
    if sweep and delta < 0.0:
        delta += 2.0 * math.pi
    elif not sweep and delta > 0.0:
        delta -= 2.0 * math.pi
    mx, my = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])

    def place(u, v):
        return (mx + cos * rx * (u + cu) - sin * ry * (v + cv), my + sin * rx * (u + cu) + cos * ry * (v + cv))

    steps = max(1, math.ceil(abs(delta) / (0.5 * math.pi) - 1e-9))
    step = delta / steps
    k = 4.0 / 3.0 * math.tan(step / 4.0)
    start = p0
    for n in range(steps):
        a, b = a0 + n * step, a0 + (n + 1) * step
        end = p1 if n == steps - 1 else place(math.cos(b), math.sin(b))
        _flatten_cubic(start, place(math.cos(a) - k * math.sin(a), math.sin(a) + k * math.cos(a)),
                       place(math.cos(b) + k * math.sin(b), math.sin(b) - k * math.cos(b)), end, tol, out)
        start = end


def _svg_path_contours(d: str, tol: float):
    """Closed contours from an SVG path."""
    tokens = _SVG_TOKEN_RE.findall(d)
    contours = []
    poly = []
    cur = [0.0, 0.0]
    start = [0.0, 0.0]
    ctrl = None
    drawn = ""          # the command before this one: S and T mirror its control point
    cmd = None
    i = 0

    def take() -> float:
        nonlocal i
        if i >= len(tokens) or tokens[i][1] == "":
            raise ValueError(_SVG_SHAPE_ERROR)
        value = float(tokens[i][1])
        i += 1
        return value

    def flag() -> bool:
        """An arc's 0 or 1, which may be written against what follows: "011 5" is 0, 1, 1, 5."""
        nonlocal i
        number = tokens[i][1] if i < len(tokens) else ""
        if number[:1] not in ("0", "1"):
            raise ValueError(_SVG_INVALID_ERROR)
        if len(number) > 1:
            tokens[i] = ("", number[1:])
        else:
            i += 1
        return number[0] == "1"

    def move_to(x: float, y: float):
        cur[0], cur[1] = x, y

    while i < len(tokens):
        if len(poly) > _MAX_SVG_RAW_POINTS:
            raise ValueError(_SVG_TOO_MANY_ERROR)
        letter, number = tokens[i]
        if number != "":
            if cmd in ("Z", "z"):       # nothing to read it as, and it would be looked at for ever
                raise ValueError(_SVG_INVALID_ERROR)
            if cmd is None:
                raise ValueError(_SVG_SHAPE_ERROR)
            if cmd in "Mm":
                cmd = "l" if cmd == "m" else "L"
        else:
            cmd = letter
            i += 1
        upper = cmd.upper()
        rel = cmd.islower()
        if upper == "Z":
            if len(poly) >= 3:
                poly.append((start[0], start[1]))
                contours.append(poly)
            poly = [(start[0], start[1])]       # a line right after this starts here
            move_to(start[0], start[1])
            drawn = upper
            continue
        if upper not in "MLHVQCSTA":
            raise ValueError(_SVG_UNSUPPORTED_ERROR)
        if upper == "M":
            if len(poly) >= 3:
                contours.append(poly)
            x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            move_to(x, y)
            start = [cur[0], cur[1]]
            poly = [(cur[0], cur[1])]
        elif upper in "LVH":
            if upper == "H":
                x, y = take(), cur[1]
            elif upper == "V":
                x, y = cur[0], take()
            else:
                x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            move_to(x, y)
            poly.append((x, y))
        elif upper == "A":
            rx, ry, turn = take(), take(), take()
            large, sweep = flag(), flag()
            x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            _flatten_arc((cur[0], cur[1]), rx, ry, turn, large, sweep, (x, y), tol, poly)
            move_to(x, y)
        elif upper in "QT":
            if upper == "Q":
                x1, y1 = take(), take()
                if rel:
                    x1 += cur[0]
                    y1 += cur[1]
            elif drawn in ("Q", "T"):
                x1, y1 = 2.0 * cur[0] - ctrl[0], 2.0 * cur[1] - ctrl[1]
            else:
                x1, y1 = cur[0], cur[1]
            x, y = take(), take()
            if rel:
                x += cur[0]
                y += cur[1]
            _flatten_quad((cur[0], cur[1]), (x1, y1), (x, y), tol, poly)
            move_to(x, y)
            ctrl = (x1, y1)
        else:
            if upper == "C":
                x1, y1 = take(), take()
                if rel:
                    x1 += cur[0]
                    y1 += cur[1]
            elif drawn in ("C", "S"):
                x1, y1 = 2.0 * cur[0] - ctrl[0], 2.0 * cur[1] - ctrl[1]
            else:
                x1, y1 = cur[0], cur[1]
            x2, y2, x, y = take(), take(), take(), take()
            if rel:
                x2 += cur[0]
                y2 += cur[1]
                x += cur[0]
                y += cur[1]
            _flatten_cubic((cur[0], cur[1]), (x1, y1), (x2, y2), (x, y), tol, poly)
            move_to(x, y)
            ctrl = (x2, y2)
        drawn = upper

    if len(poly) >= 3:
        contours.append(poly)
    return contours


# Not drawn, nor is anything inside them: the clip of a Figma logo is a square as big as the logo.
_SVG_SKIP_TAGS = {"title", "desc", "metadata", "defs", "style", "clippath", "mask", "pattern", "text", "tspan", "image",
                  "symbol", "marker"}
_SVG_REJECT_TAGS = {"use", "line", "polyline", "textpath", "filter", "foreignobject"}


def _svg_shape_contours(elem, tol: float):
    """Raw (unflipped, user-unit) contours of one shape element; empty for anything not solid."""
    tag = _svg_local_name(elem.tag)
    if tag in _SVG_REJECT_TAGS:
        raise ValueError(_SVG_UNSUPPORTED_ERROR)
    if tag not in ("path", "rect", "circle", "ellipse", "polygon"):
        return []
    if tag == "path":
        d = _svg_attr(elem, "d")
        if not d:
            return []
        return _svg_path_contours(d, tol)
    if tag == "rect":
        x = _svg_len(_svg_attr(elem, "x") or "0")
        y = _svg_len(_svg_attr(elem, "y") or "0")
        w = _svg_len(_svg_attr(elem, "width") or "0")
        h = _svg_len(_svg_attr(elem, "height") or "0")
        if w <= 0.0 or h <= 0.0:
            return []
        rx = _svg_len(_svg_attr(elem, "rx") or "0")
        if rx <= 0.0:
            ry = _svg_len(_svg_attr(elem, "ry") or "0")
            rx = ry
        rx = min(rx, w * 0.5, h * 0.5)
        contour = _rounded_rect_contour(w, h, rx, tol)   # centred; plain corners when rx is 0
        return [_shift_contour(contour, x + 0.5 * w, y + 0.5 * h)]
    if tag == "circle":
        cx = _svg_len(_svg_attr(elem, "cx") or "0")
        cy = _svg_len(_svg_attr(elem, "cy") or "0")
        r = _svg_len(_svg_attr(elem, "r") or "0")
        if r <= 0.0:
            return []
        return [_circle_hole_contour(cx, cy, r, tol)]
    if tag == "ellipse":
        cx = _svg_len(_svg_attr(elem, "cx") or "0")
        cy = _svg_len(_svg_attr(elem, "cy") or "0")
        rx = _svg_len(_svg_attr(elem, "rx") or "0")
        ry = _svg_len(_svg_attr(elem, "ry") or "0")
        if rx <= 0.0 or ry <= 0.0:
            return []
        return [_shift_contour(_oval_contour(2.0 * rx, 2.0 * ry, tol), cx, cy)]
    points = _svg_numbers(_svg_attr(elem, "points") or "")
    if len(points) < 6:
        return []
    return [[(points[k], points[k + 1]) for k in range(0, len(points) - 1, 2)]]


def _svg_local_name(tag) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


def _svg_walk(elem, mat, tol, even_odd, out, fill_none: bool = False):
    """Collect every solid shape in the tree, applying each element's transform."""
    if _svg_local_name(elem.tag) in _SVG_SKIP_TAGS or _svg_style(elem, "display") == "none":
        return even_odd
    local_mat = mat
    transform = _svg_attr(elem, "transform")
    if transform:
        local_mat = _mat_mul(mat, _parse_svg_transform(transform))
    fill = _svg_style(elem, "fill")
    if fill and fill != "inherit":
        fill_none = fill in ("none", "transparent")
    if _svg_style(elem, "fill-rule") == "evenodd":
        even_odd = True
    if not fill_none:
        a, b, c, d, _e, _f = local_mat
        drawn_at = math.sqrt(abs(a * d - b * c)) or 1.0      # a shape drawn small and scaled up needs finer curves
        for contour in _svg_shape_contours(elem, tol / drawn_at):
            out.append([_mat_apply(local_mat, x, y) for (x, y) in contour])
        if sum(map(len, out)) > _MAX_SVG_RAW_POINTS:
            raise ValueError(_SVG_TOO_MANY_ERROR)
    for child in elem:
        even_odd = _svg_walk(child, local_mat, tol, even_odd, out, fill_none)
    return even_odd


def _svg_contours(text: str):
    """Closed contours of every solid shape in an SVG string, in user units, plus its fill rule."""
    head = text.upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in head:
        raise ValueError("This SVG uses features we cannot read. Save it as a plain SVG and try again.")
    try:
        root = _ET.fromstring(text)
    except (_ET.ParseError, UnicodeEncodeError):
        raise ValueError(_SVG_INVALID_ERROR) from None
    if _svg_local_name(root.tag) != "svg":
        raise ValueError("This does not look like an SVG logo.")
    _svg_apply_classes(root)
    view = _svg_attr(root, "viewBox")
    numbers = _svg_numbers(view) if view else []
    vb_w = abs(numbers[2]) if len(numbers) == 4 else _svg_len(_svg_attr(root, "width") or "0")
    vb_h = abs(numbers[3]) if len(numbers) == 4 else _svg_len(_svg_attr(root, "height") or "0")
    size = max(vb_w, vb_h)
    if not 0.0 < size < _MAX_SVG_REACH:      # no size written: go by what is drawn, roughly
        rough = []
        try:
            _svg_walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), math.inf, False, rough)
        except RecursionError:
            pass                              # drawing it says so
        xs, ys = [x for c in rough for x, _ in c], [y for c in rough for _, y in c]
        size = max(max(xs) - min(xs), max(ys) - min(ys)) if xs else 0.0
    tol = 0.5 * _ICON_FLAT_TOL * (size if 0.0 < size < _MAX_SVG_REACH else 100.0)
    try:
        return _svg_drawn(root, tol)
    except ValueError as exc:
        if str(exc) != _SVG_TOO_MANY_ERROR:
            raise
        return _svg_drawn(root, 4.0 * tol)      # a busy logo may still fit with its curves a little coarser


def _svg_drawn(root, tol):
    contours = []
    try:
        even_odd = _svg_walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), tol, False, contours)
    except RecursionError:
        raise ValueError("This SVG has too many groups inside each other. Ungroup the logo and try again.") from None
    kept = []
    total_points = 0
    for contour in contours:
        if not all(abs(v) <= _MAX_SVG_REACH for p in contour for v in p):
            raise ValueError(_SVG_UNSUPPORTED_ERROR)
        contour = _clean_polygon(contour)
        if len(contour) < 3 or abs(_signed_area(contour)) < 1e-9:
            continue
        total_points += len(contour)
        kept.append(contour)
    if len(kept) > _MAX_SVG_CONTOURS or total_points > _MAX_SVG_POINTS:
        raise ValueError(_SVG_TOO_MANY_ERROR)
    return kept, even_odd


def _classify_contours_by_depth(contours):
    """Outer/hole by nesting depth, which is how an even-odd filled SVG counts its shapes."""
    areas = [abs(_signed_area(c)) for c in contours]
    order = sorted(range(len(contours)), key=lambda i: areas[i], reverse=True)
    parent = [-1] * len(contours)
    for pos, i in enumerate(order):
        px, py = contours[i][0]
        best, best_area = -1, float("inf")
        for j in order[:pos]:
            if areas[j] <= areas[i] or areas[j] >= best_area:
                continue
            if _point_in_polygon(px, py, contours[j]):
                best, best_area = j, areas[j]
        parent[i] = best
    groups = []
    outer_slot = {}
    for i in range(len(contours)):
        depth = 0
        p = parent[i]
        while p != -1:
            depth += 1
            p = parent[p]
        contour = list(contours[i])
        if depth % 2 == 0:
            outer_slot[i] = len(groups)
            groups.append([contour, []])
        else:
            p = parent[i]
            while p != -1 and p not in outer_slot:
                p = parent[p]
            if p in outer_slot:
                groups[outer_slot[p]][1].append(contour)
    return [_orient_group(outer, holes) for outer, holes in groups]


def _merge_icon_groups(groups):
    """Icon shapes that overlap become one solid, so the icon body cannot self-intersect."""
    merged = [[list(outer), [list(h) for h in holes]] for outer, holes in groups]
    while len(merged) > 1:
        pair = None
        for i in range(len(merged)):
            for j in range(i + 1, len(merged)):
                if _contours_cross(merged[i][0], merged[j][0]):
                    pair = (i, j)
                    break
            if pair:
                break
        if not pair:
            break
        i, j = pair
        union = _union_crossing_contours(merged[i][0], merged[j][0])
        if not union or len(union) != 1:
            break
        outer = union[0]
        holes = [
            h for h in merged[i][1] + merged[j][1]
            if _point_in_polygon(h[0][0], h[0][1], outer) and not _contours_cross(h, outer)
        ]
        merged = merged[:i] + [[outer, holes]] + merged[i + 1:j] + merged[j + 1:]
    return [(outer, holes) for outer, holes in merged if len(outer) >= 3]


ICONS = {
    name: _fit_groups_unit(_merge_icon_groups(builder()))
    for name, builder in (
        ("star", _icon_star),
        ("heart", _icon_heart),
        ("paw", _icon_paw),
        ("wrench", _icon_wrench),
        ("gear", _icon_gear),
        ("home", _icon_home),
        ("smile", _icon_smile),
        ("trophy", _icon_trophy),
    )
}


def _icon_groups_from_spec(icon):
    """Icon solids in unit space (outer CCW, holes CW), ready to scale into place. Raises ValueError."""
    if icon.get("kind") == "builtin":
        name = str(icon.get("name") or "").strip().lower()
        built_in = plateicons.groups(name) if name in plateicons.SHAPES else ICONS.get(name)
        if not built_in:
            raise ValueError("Pick one of the built-in icons, or upload an SVG logo.")
        return [(list(outer), [list(h) for h in holes]) for outer, holes in built_in]

    raw = icon.get("svg")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("The SVG logo is empty. Upload an SVG file with filled shapes.")
    if len(raw) > _MAX_SVG_CHARS:
        raise ValueError("This SVG logo is too large. Save it as a simpler SVG and try again.")

    contours, even_odd = _svg_contours(raw)
    if not contours:
        raise ValueError(_SVG_SHAPE_ERROR)
    # An SVG draws with y pointing down, so a screen-clockwise outline has to be flipped to stand upright.
    largest = max(contours, key=lambda c: abs(_signed_area(c)))
    if _signed_area(largest) > 0.0:
        contours = [[(x, -y) for (x, y) in c] for c in contours]
    groups = _classify_contours_by_depth(contours) if even_odd else _classify_contours(contours)
    groups = [g for g in groups if len(g[0]) >= 3]
    if not groups:
        raise ValueError(_SVG_SHAPE_ERROR)
    return _fit_groups_unit(_merge_icon_groups(groups))


def _icon_preview_svg(groups) -> str:
    """Small 24×24 SVG preview for an icon group list (holes stay holes under even-odd fill)."""
    contours = [c for outer, holes in groups for c in [outer] + list(holes)]
    pts = [(x, y) for c in contours for (x, y) in c]
    if not pts:
        return ""
    xs = [x for x, _ in pts]
    ys = [y for _, y in pts]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    w = max_x - min_x
    h = max_y - min_y
    if w <= 0.0 or h <= 0.0:
        return ""
    scale = 20.0 / max(w, h)
    cx = 12.0 - 0.5 * (min_x + max_x) * scale
    cy = 12.0 + 0.5 * (min_y + max_y) * scale
    parts = []
    for c in contours:
        points = [f"{x * scale + cx:.2f},{-y * scale + cy:.2f}" for (x, y) in c]
        parts.append("M" + "L".join(points) + "Z")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" aria-hidden="true">'
        f'<path fill-rule="evenodd" d="{"".join(parts)}" /></svg>'
    )


# ---------------------------------------------------------------- QR code (byte mode, error correction M, versions 1-6)

_QR_BLOCKS_M = {1: (1, 16, 10), 2: (1, 28, 16), 3: (1, 44, 26), 4: (2, 32, 18), 5: (2, 43, 24), 6: (4, 27, 16)}
_QR_ALIGNMENT_M = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34)}
_QR_REMAINDER_BITS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7}
_QR_GF_EXP = [0] * 512
_QR_GF_LOG = [0] * 256


def _qr_init_gf() -> None:
    x = 1
    for i in range(255):
        _QR_GF_EXP[i] = x
        _QR_GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _QR_GF_EXP[i] = _QR_GF_EXP[i - 255]


_qr_init_gf()


def _qr_poly_mul(a, b):
    out = [0] * (len(a) + len(b) - 1)
    for i, av in enumerate(a):
        for j, bv in enumerate(b):
            out[i + j] ^= _QR_GF_EXP[_QR_GF_LOG[av] + _QR_GF_LOG[bv]] if av and bv else 0
    return out


def _qr_rs_generator(degree: int):
    poly = [1]
    for i in range(degree):
        poly = _qr_poly_mul(poly, [1, _QR_GF_EXP[i]])
    return poly


def _qr_rs_encode(data, ec_len: int):
    gen = _qr_rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef == 0:
            continue
        lead = _QR_GF_LOG[coef]
        for j in range(1, len(gen)):
            if gen[j]:
                rem[i + j] ^= _QR_GF_EXP[lead + _QR_GF_LOG[gen[j]]]
    return rem[len(data):]


def _qr_matrix_size(version: int) -> int:
    return 4 * version + 17


def _qr_pick_version(byte_len: int) -> int:
    """Smallest version 1..6 that fits a byte-mode segment of byte_len bytes at error correction level M."""
    for version in range(1, 7):
        blocks, data_per, _ec_per = _QR_BLOCKS_M[version]
        if 4 + 8 + 8 * byte_len <= blocks * data_per * 8:
            return version
    raise ValueError(_QR_TOO_LONG_ERROR)


def _qr_codewords(data_bytes, version: int):
    """Data codewords padded to the block capacity, error correction codewords, interleaved."""
    blocks, data_per, ec_per = _QR_BLOCKS_M[version]
    capacity = blocks * data_per * 8
    bits = []

    def emit(value: int, count: int) -> None:
        for k in range(count - 1, -1, -1):
            bits.append((value >> k) & 1)

    emit(0b0100, 4)            # byte mode
    emit(len(data_bytes), 8)   # versions 1..6 use an 8-bit byte-mode length
    for byte in data_bytes:
        emit(byte, 8)
    emit(0, min(4, capacity - len(bits)))          # terminator
    if len(bits) % 8:
        emit(0, 8 - (len(bits) % 8))
    pad = 0xEC
    while len(bits) < capacity:
        emit(pad, 8)
        pad = 0xEC if pad == 0x11 else 0x11

    codewords = [sum(bit << (7 - k) for k, bit in enumerate(bits[i:i + 8])) for i in range(0, capacity, 8)]
    data_blocks = [codewords[i * data_per:(i + 1) * data_per] for i in range(blocks)]
    ec_blocks = [_qr_rs_encode(block, ec_per) for block in data_blocks]
    out = [block[i] for i in range(data_per) for block in data_blocks]
    out += [block[i] for i in range(ec_per) for block in ec_blocks]
    return out


def _qr_reserved_cells(version: int):
    """Cells the data and mask cannot use: finder patterns, separators, timing, alignment, format areas."""
    size = _qr_matrix_size(version)
    reserved = [[False] * size for _ in range(size)]

    def block(r0: int, c0: int, height: int, width: int) -> None:
        for r in range(r0, r0 + height):
            for c in range(c0, c0 + width):
                if 0 <= r < size and 0 <= c < size:
                    reserved[r][c] = True

    block(0, 0, 9, 9)
    block(0, size - 8, 9, 8)
    block(size - 8, 0, 8, 9)
    for i in range(size):
        reserved[6][i] = True
        reserved[i][6] = True
    centres = _QR_ALIGNMENT_M[version]
    for r in centres:
        for c in centres:
            if (r <= 8 and c <= 8) or (r <= 8 and c >= size - 8) or (r >= size - 8 and c <= 8):
                continue
            block(r - 2, c - 2, 5, 5)
    return reserved


def _qr_place_codewords(matrix, reserved, version: int, data_bytes) -> None:
    """Write the codeword bits up and down the two-column zigzag, skipping the reserved cells."""
    size = len(matrix)
    bits = []
    for cw in _qr_codewords(data_bytes, version):
        for k in range(7, -1, -1):
            bits.append((cw >> k) & 1)
    bits.extend([0] * _QR_REMAINDER_BITS[version])

    index = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(0, size)
        for r in rows:
            for c in (col, col - 1):
                if reserved[r][c]:
                    continue
                matrix[r][c] = bits[index] if index < len(bits) else 0
                index += 1
        upward = not upward
        col -= 2


def _qr_function_modules(version: int):
    """Finder patterns, separators, timing patterns, alignment patterns and the dark module."""
    size = _qr_matrix_size(version)
    modules = [[0] * size for _ in range(size)]

    def finder(r0: int, c0: int) -> None:
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if not (0 <= rr < size and 0 <= cc < size):
                    continue
                if r in (-1, 7) or c in (-1, 7):
                    modules[rr][cc] = 0
                elif r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4):
                    modules[rr][cc] = 1
                else:
                    modules[rr][cc] = 0

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)
    for i in range(8, size - 8):
        modules[i][6] = 1 if i % 2 == 0 else 0
        modules[6][i] = 1 if i % 2 == 0 else 0
    centres = _QR_ALIGNMENT_M[version]
    for r in centres:
        for c in centres:
            if (r <= 8 and c <= 8) or (r <= 8 and c >= size - 8) or (r >= size - 8 and c <= 8):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    modules[r + dr][c + dc] = 1 if max(abs(dr), abs(dc)) != 1 else 0
    modules[size - 8][8] = 1   # the dark module
    return modules


def _qr_format_bits(mask: int):
    """The 15 format bits (error correction level M plus the mask) with their BCH error correction."""
    data = (0b00 << 3) | mask
    rem = data
    for _ in range(10):
        rem = ((rem << 1) ^ ((rem >> 9) * 0x537)) & 0x7FF
    value = ((data << 10) | rem) ^ 0x5412
    return [(value >> k) & 1 for k in range(15)]


def _qr_format_positions(size: int):
    """(row, column, bit) for every format bit in both copies, bit 0 being the least significant."""
    positions = []
    for bit in range(6):
        positions.append((bit, 8, bit))
    for bit in (6, 7):
        positions.append((bit + 1, 8, bit))
    for bit in range(8, 15):
        positions.append((size - 15 + bit, 8, bit))
    for bit in range(8):
        positions.append((8, size - bit - 1, bit))
    positions.append((8, 7, 8))
    for bit in range(9, 15):
        positions.append((8, 14 - bit, bit))
    return positions


_QR_MASK_FN = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
    lambda r, c: (r * c % 2) + (r * c % 3) == 0,
    lambda r, c: ((r * c % 2) + (r * c % 3)) % 2 == 0,
    lambda r, c: ((r * c % 3) + ((r + c) % 2)) % 2 == 0,
]


def _qr_mask_penalty(grid) -> int:
    """Penalty score of a finished grid: long runs, 2x2 blocks, finder-like patterns, dark-module balance."""
    size = len(grid)
    score = 0

    for line in (grid, [[grid[r][c] for r in range(size)] for c in range(size)]):
        for row in line:
            run = 1
            for k in range(1, size):
                if row[k] == row[k - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run = 1
            if run >= 5:
                score += 3 + (run - 5)

    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if grid[r][c + 1] == v and grid[r + 1][c] == v and grid[r + 1][c + 1] == v:
                score += 3

    head = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    tail = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(size):
        for c in range(size - 10):
            window = [grid[r][c + k] for k in range(11)]
            if window == head or window == tail:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            window = [grid[r + k][c] for k in range(11)]
            if window == head or window == tail:
                score += 40

    dark = sum(sum(row) for row in grid)
    total = size * size
    score += abs(100 * dark - 50 * total) // (5 * total) * 10
    return score


def _qr_encode(text: str):
    """Encode text as a QR matrix: (rows of 0/1, version). Byte mode only, error correction level M.

    Versions 1..6 only, which is every code that can still be read off the back of a nameplate.
    """
    data = text.encode("utf-8")
    version = _qr_pick_version(len(data))
    size = _qr_matrix_size(version)
    reserved = _qr_reserved_cells(version)

    data_grid = [[0] * size for _ in range(size)]
    _qr_place_codewords(data_grid, reserved, version, data)
    function_modules = _qr_function_modules(version)

    def masked(mask: int):
        grid = [row[:] for row in data_grid]
        for r in range(size):
            for c in range(size):
                if reserved[r][c]:
                    grid[r][c] = function_modules[r][c]
                elif _QR_MASK_FN[mask](r, c):
                    grid[r][c] ^= 1
        bits = _qr_format_bits(mask)
        for r, c, bit in _qr_format_positions(size):
            grid[r][c] = bits[bit]
        return grid

    best_grid, best_score = None, None
    for mask in range(8):
        grid = masked(mask)
        score = _qr_mask_penalty(grid)
        if best_score is None or score < best_score:
            best_grid, best_score = grid, score
    return best_grid, version


def _qr_text_from_spec(value):
    """QR text from spec["qr"] as (text, error): None when absent or blank, plain error when unusable."""
    if value is None or value == "":
        return None, None
    if isinstance(value, bool) or not isinstance(value, str):
        return None, _QR_TEXT_ERROR
    text = value.strip()
    if not text:
        return None, None
    if len(text) > _QR_MAX_CHARS:
        return None, _QR_TEXT_ERROR
    return text, None


# ---------------------------------------------------------------- Shared by the parts below

def _normalize_colour(value, fallback: str) -> str:
    if isinstance(value, str) and _HEX_COLOUR.match(value.strip()):
        s = value.strip().lstrip("#").upper()
        return "#" + s
    return fallback


def _edge_hit(ax, ay, bx, by, cx, cy, dx, dy):
    """Where segments AB and CD cross, as (x, y, t_on_AB, t_on_CD), or None if they do not."""
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    den = rx * sy - ry * sx
    if abs(den) <= 1e-15:
        return None
    t = ((cx - ax) * sy - (cy - ay) * sx) / den
    u = ((cx - ax) * ry - (cy - ay) * rx) / den
    if not (1e-9 < t < 1.0 - 1e-9 and 1e-9 < u < 1.0 - 1e-9):
        return None
    return (ax + t * rx, ay + t * ry, t, u)


def _side_probe(poly, edge, t, inside: bool):
    """Point just past parameter t on a polygon edge, nudged a hair to one side of it."""
    n = len(poly)
    ax, ay = poly[edge]
    bx, by = poly[(edge + 1) % n]
    rx, ry = bx - ax, by - ay
    span = math.hypot(rx, ry) or 1.0
    dt = min(1e-3, 0.25 * (1.0 - t))
    nx, ny = -ry / span, rx / span
    if not inside:
        nx, ny = -nx, -ny
    return (ax + (t + dt) * rx + 1e-3 * nx, ay + (t + dt) * ry + 1e-3 * ny)


def _arc_between(poly, edge_from, edge_to):
    """Vertices of poly strictly between a point on edge_from and a point on edge_to, walking forward."""
    n = len(poly)
    out = []
    k = (edge_from + 1) % n
    for _ in range(n):
        if k == (edge_to + 1) % n:
            break
        out.append(poly[k])
        k = (k + 1) % n
    return out


def _union_crossing_contours(a, b):
    """Outline of the union of two crossing CCW simple polygons, as CCW contours, or None.

    Letters such as Å and Ç draw their accents as separate contours that overlap the base glyph,
    so the plate has to be cut along the outline of the combined shape rather than along each
    contour on its own.
    """
    a = list(reversed(a)) if _signed_area(a) < 0.0 else list(a)
    b = list(reversed(b)) if _signed_area(b) < 0.0 else list(b)
    records = []
    na, nb = len(a), len(b)
    for i in range(na):
        ax, ay = a[i]
        bx, by = a[(i + 1) % na]
        for j in range(nb):
            cx, cy = b[j]
            dx, dy = b[(j + 1) % nb]
            hit = _edge_hit(ax, ay, bx, by, cx, cy, dx, dy)
            if hit is not None:
                records.append({"pt": hit[:2], "ae": i, "at": hit[2], "be": j, "bt": hit[3]})
    if not records:
        return None

    a_order = sorted(range(len(records)), key=lambda r: (records[r]["ae"], records[r]["at"]))
    b_order = sorted(range(len(records)), key=lambda r: (records[r]["be"], records[r]["bt"]))
    a_pos = {rec: k for k, rec in enumerate(a_order)}
    b_pos = {rec: k for k, rec in enumerate(b_order)}

    def keeps(poly, other, edge, t) -> bool:
        """True if the polygon edge just past (edge, t) lies outside the other polygon."""
        px, py = _side_probe(poly, edge, t, True)
        return not _point_in_polygon(px, py, other)

    def a_keeps(rec) -> bool:
        return keeps(a, b, records[rec]["ae"], records[rec]["at"])

    def b_keeps(rec) -> bool:
        return keeps(b, a, records[rec]["be"], records[rec]["bt"])

    used = set()
    contours = []
    for start in range(len(records)):
        if start in used:
            continue
        on_a = a_keeps(start)
        if not on_a and not b_keeps(start):
            continue
        loop = [records[start]["pt"]]
        rec = start
        steps = 0
        while True:
            steps += 1
            if steps > 2 * len(records) + 4:
                return None
            if on_a:
                nxt = a_order[(a_pos[rec] + 1) % len(records)]
                loop.extend(_arc_between(a, records[rec]["ae"], records[nxt]["ae"]))
                used.add(rec)
            else:
                nxt = b_order[(b_pos[rec] + 1) % len(records)]
                loop.extend(_arc_between(b, records[rec]["be"], records[nxt]["be"]))
                used.add(rec)
            if nxt == start:
                break
            rec = nxt
            crossing = records[rec]["pt"]
            if on_a:
                if a_keeps(rec):
                    continue
                on_a = False
            else:
                if b_keeps(rec):
                    continue
                on_a = True
            loop.append(crossing)
        contours.append(loop)

    total = 0.0
    for loop in contours:
        if len(loop) < 3 or not _contour_is_simple(loop):
            return None
        if _signed_area(loop) < 0.0:
            loop.reverse()
        total += _signed_area(loop)
    if total < max(abs(_signed_area(a)), abs(_signed_area(b))) - 1e-9:
        return None
    for poly in (a, b):
        n = len(poly)
        for i in range(n):
            px, py = _side_probe(poly, i, 0.5, True)
            if not any(_point_in_polygon(px, py, loop) for loop in contours):
                return None
            px, py = _side_probe(poly, i, 0.5, False)
            if _point_in_polygon(px, py, a) or _point_in_polygon(px, py, b):
                continue
            if any(_point_in_polygon(px, py, loop) for loop in contours):
                return None
    return contours


def _nozzle_mm_from_spec(value):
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


# ---------------------------------------------------------------- Batch parsing, nesting & multi-plate 3MF

def _parse_printable_area(cfg) -> tuple[float, float, float, float] | None:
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


def _resolve_printer_bed(printer_id=None) -> tuple[dict | None, str | None]:
    """Resolve printer bed dimensions from convert3mf's discovered printer profiles."""
    import convert3mf

    targets, all_by_id = convert3mf._discover_targets()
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

    parsed = _parse_printable_area(selected.get("base_config"))
    if parsed is not None:
        bed_w, bed_d, bx0, by0 = parsed
        bed_known = True
    else:
        bed_w, bed_d = _FALLBACK_BED_MM
        bx0, by0 = 0.0, 0.0
        bed_known = False

    nozzle_mm = _nozzle_mm_from_spec(selected.get("nozzle")) or _nozzle_mm_from_spec(
        convert3mf._parse_nozzle(selected.get("base_config") or {}, selected.get("printer"))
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


def api_printers() -> tuple[int, dict]:
    """Handle GET /api/nameplate/printers."""
    import convert3mf

    targets, _ = convert3mf._discover_targets()
    out = []
    for t in targets:
        parsed = _parse_printable_area(t.get("base_config"))
        if parsed is not None:
            bed_mm = [parsed[0], parsed[1]]
            bed_known = True
        else:
            bed_mm = [float(_FALLBACK_BED_MM[0]), float(_FALLBACK_BED_MM[1])]
            bed_known = False
        out.append({
            "id": t["id"],
            "printer": t["printer"],
            "bed_mm": bed_mm,
            "bed_known": bed_known,
            "nozzle_mm": _nozzle_mm_from_spec(t.get("nozzle")) or _nozzle_mm_from_spec(
                convert3mf._parse_nozzle(t.get("base_config") or {}, t.get("printer"))
            ) or _DEFAULT_NOZZLE_MM,
            "default": bool(t.get("default")),
        })
    return 200, {"printers": out}


def api_nameplate_icons() -> tuple[int, dict]:
    """Handle GET /api/nameplate/icons (built-in icon choices for the picker)."""
    out = []
    for name in ("waves", "paw", "bone", "fish", "cat", "dog", "heart", "star", "crown", "bow", "moon", "lightning",
                 "home", "smile", "trophy", "wrench", "gear"):
        groups = plateicons.groups(name) if name in plateicons.SHAPES else ICONS.get(name)
        if not groups:
            continue
        out.append({
            "name": name,
            "label": _ICON_LABELS.get(name, name.title()),
            "svg": _icon_preview_svg(groups),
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
        return 200, {"groups": _flat_groups(_icon_groups_from_spec({"kind": "svg", "svg": body.get("svg")}))}
    except ValueError as exc:
        return 400, {"error": str(exc)}


def api_qr(text: str) -> tuple[int, dict]:
    """GET /api/nameplate/qr: the squares of a code, 1 for dark."""
    clean, error = _qr_text_from_spec(text)
    if error or clean is None:
        return 400, {"error": error or _QR_TEXT_ERROR}
    try:
        grid, _version = _qr_encode(clean)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    return 200, {"grid": [[int(v) for v in row] for row in grid]}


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


# ---------------------------------------------------------------- Drafts & library save

def _draft_dir() -> str:
    import config
    return os.path.join(config.DATA, "nameplates")


def draft_path(key: str) -> str:
    """Return the on-disk path of a nameplate draft 3MF for `key` (raises NotFound if key is invalid)."""
    import config
    k = str(key or "").strip()
    if not _DRAFT_KEY_RE.match(k):
        raise config.NotFound(_DRAFT_GONE)
    return os.path.join(_draft_dir(), f"{k}.3mf")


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
            bed, err = _resolve_printer_bed(header.get("printer"))
            if err:
                raise ValueError(err)
        key = hashlib.sha256(data).hexdigest()[:20]
        ddir = _draft_dir()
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
    import convert3mf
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

    writable, ro_msg = convert3mf._check_writable(rel_check, os.path.join(check_dir, fname))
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
