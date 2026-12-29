"""Parametric two-colour nameplate builder (TrueType glyf -> 2D polygons -> watertight 3D 3MF).

Pure Python + numpy only. Ships an OFL bold sans TrueType font in app/fonts/.
"""
from functools import lru_cache
import csv
import errno
import hashlib
import io
import itertools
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

import plateback
import plateclip
import plateicons
import platefonts
import plateletters
import plateshape

from names import clip_name

DEFAULT_FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "AtkinsonHyperlegible-Bold.ttf")

_DEFAULT_COLOURS = {"plate": "#2B2B2E", "text": "#F0F0EA"}
_HEX_COLOUR = re.compile(r"^#?[0-9A-Fa-f]{6}$")
_DRAFT_KEY_RE = re.compile(r"^[0-9a-f]{16,32}$")
_SAFE_NAME_RE = re.compile(r'[\x00-\x1f:*?"<>|]')
_MAX_DRAFTS = 20
_MAX_BATCH_NAMES = 200
_BATCH_GAP_MM = 3.0
_BATCH_EDGE_MARGIN_MM = 5.0
_FALLBACK_BED_MM = (220.0, 220.0)
_DEFAULT_BATCH_LINE_SIZES = (12.0, 9.0, 7.0)
_DEFAULT_NOZZLE_MM = 0.4
_MIN_NOZZLE_MM = 0.1
_MAX_NOZZLE_MM = 2.0
_MAX_BOLDEN_MM = 0.5
_THIN_STROKE_FACTOR = 1.1
_THIN_STROKE_PREFIX = "Thin letters:"
_STROKE_OPPOSITE_DOT = -0.1
_STROKE_MIDPOINT_DEPTH = 0.45
_MAX_MITER_RATIO = 2.0
_DRAFT_LOCK = threading.Lock()
_FIXINGS = ("none", "keyring", "screws", "slot")
_KEYRING_HOLE_D_MM = 4.0
_KEYRING_HOLE_WALL_MM = 3.0
_SCREW_HOLE_D_MM = 4.0
_SCREW_WALL_MM = 3.0
_SLOT_W_MM = 14.0
_SLOT_H_MM = 4.0
_SLOT_WALL_MM = 3.0
_QR_MAX_CHARS = 100
_QR_DEPTH_MM = 0.6
_QR_MIN_MODULE_MM = 1.2
_QR_QUIET_MODULES = 2
_QR_EDGE_CLEAR_MM = 1.5
_QR_HOLE_CLEAR_MM = 1.0
_QR_GROW_LIMIT_MM = 30.0
_QR_TEXT_ERROR = "QR text must be a link or a short note of at most 100 characters."
_QR_TOO_LONG_ERROR = "That QR text is too long for the back of a nameplate."
_QR_ROOM_MAX = 2.5            # how much more than the code itself a plate may keep free for it
_QR_ROOM_ERROR = "There is no room for a QR code on the back of this plate."
_QR_THIN_ERROR = "The plate is too thin for a QR code on the back."
_POCKET_PRESETS = {
    "magnet_6x2": {"label": "6 × 2 mm magnet", "shape": "round", "item_mm": [6.0, 6.0, 2.0], "count": 2},
    "magnet_8x2": {"label": "8 × 2 mm magnet", "shape": "round", "item_mm": [8.0, 8.0, 2.0], "count": 2},
    "magnet_10x3": {"label": "10 × 3 mm magnet", "shape": "round", "item_mm": [10.0, 10.0, 3.0], "count": 2},
    "block_20x10": {"label": "20 × 10 mm block magnet", "shape": "rect", "item_mm": [20.0, 10.0, 3.0], "count": 2},
    "nfc_25": {"label": "25 mm NFC tag", "shape": "round", "item_mm": [25.0, 25.0, 1.0], "count": 1},
}
_POCKET_PRESET_ORDER = ("magnet_6x2", "magnet_8x2", "magnet_10x3", "block_20x10", "nfc_25")
_POCKET_FIT_MM = 0.4
_POCKET_CORNER_MM = 1.5
_POCKET_MIN_FLOOR_MM = 1.2
_POCKET_FLOOR_LAYERS = 3.0
_POCKET_EDGE_CLEAR_MM = 1.5
_POCKET_HOLE_CLEAR_MM = 1.5
_POCKET_TEXT_CLEAR_MM = 1.5
_POCKET_QR_CLEAR_MM = 1.5
_POCKET_GAP_MM = 2.0
_POCKET_GROW_LIMIT_MM = 60.0
_POCKET_MAX_PRESETS = 2
_POCKET_ROOM_ERROR = (
    "There is no room for these pockets on the back of this plate. "
    "Pick a smaller pocket or only one size."
)
_POCKET_UNKNOWN_ERROR = "Unknown pocket size; pick one of the magnet or NFC sizes."
_POCKET_TOO_MANY_ERROR = "At most two pocket sizes on one nameplate."
_ICON_SIDES = ("none", "left", "right", "above", "below")
_ICON_SCALE_MIN = 0.2
_ICON_SCALE_MAX = 1.0
_ICON_GAP_FACTOR = 0.5
_ICON_FLAT_TOL = 0.004
_ICON_LABELS = {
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
_SVG_SHAPE_ERROR = (
    "This SVG has no closed shapes to build. A logo needs filled paths, rectangles, circles, "
    "ellipses or polygons."
)
_SVG_UNSUPPORTED_ERROR = (
    "This SVG uses shapes we cannot build. Keep it to paths made of straight lines and simple curves, "
    "rectangles, circles and polygons."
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


@lru_cache(maxsize=4)
def _load_font(path: str = DEFAULT_FONT) -> _TTFont:
    return _TTFont(path)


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


def _point_in_tri(px, py, ax, ay, bx, by, cx, cy, eps=1e-11) -> bool:
    """True if (px, py) is inside or on boundary of CCW triangle (a, b, c)."""
    c1 = _cross2(ax, ay, bx, by, px, py)
    c2 = _cross2(bx, by, cx, cy, px, py)
    c3 = _cross2(cx, cy, ax, ay, px, py)
    return c1 >= -eps and c2 >= -eps and c3 >= -eps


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


def _bridge_hole(outer, hole):
    """Bridge one CW hole into a CCW outer polygon (lists of (orig_idx, x, y))."""
    # 1. Rightmost vertex M of hole
    m_idx = max(range(len(hole)), key=lambda i: (hole[i][1], hole[i][2]))
    _, mx, my = hole[m_idx]

    # 2. Cast ray +x from M to find closest intersection I on outer
    n = len(outer)
    best_x = float("inf")
    best_edge = -1
    hit_vertex = -1

    for i in range(n):
        _, x1, y1 = outer[i]
        _, x2, y2 = outer[(i + 1) % n]
        # Only consider edges that cross or touch y == my on the right of mx
        # For a CCW outer, an edge crossing upward (y1 <= my < y2) has interior on the left
        if abs(y1 - my) <= 1e-12 and x1 >= mx - 1e-12:
            if x1 < best_x - 1e-12:
                best_x = x1
                best_edge = i
                hit_vertex = i
        if (y1 <= my < y2) or (y2 <= my < y1):
            if abs(y2 - y1) > 1e-15:
                t = (my - y1) / (y2 - y1)
                ix = x1 + t * (x2 - x1)
                if ix >= mx - 1e-12 and ix < best_x - 1e-12:
                    best_x = ix
                    best_edge = i
                    hit_vertex = -1

    if best_edge < 0:
        # Fallback: pick closest visible vertex of outer
        p_idx = min(range(n), key=lambda i: (outer[i][1] - mx) ** 2 + (outer[i][2] - my) ** 2)
    elif hit_vertex >= 0:
        p_idx = hit_vertex
    else:
        a_idx = best_edge
        b_idx = (best_edge + 1) % n
        p_idx = a_idx if outer[a_idx][1] >= outer[b_idx][1] else b_idx
        px, py = outer[p_idx][1], outer[p_idx][2]
        ix, iy = best_x, my

        # Triangle (M, I, P) orientation for containment test
        area2 = _cross2(mx, my, ix, iy, px, py)
        if abs(area2) > 1e-12:
            if area2 > 0:
                t_a, t_b, t_c = (mx, my), (ix, iy), (px, py)
            else:
                t_a, t_b, t_c = (mx, my), (px, py), (ix, iy)
            # Check reflex vertices of outer inside triangle (M, I, P)
            best_r = -1
            best_angle = float("inf")
            best_dist2 = float("inf")
            p_orig = outer[p_idx][0]
            for i in range(n):
                oid, rx, ry = outer[i]
                if oid == p_orig:
                    continue
                # Reflex test on CCW polygon: cross(prev, curr, next) <= 0
                prev_pt = outer[(i - 1) % n]
                next_pt = outer[(i + 1) % n]
                if _cross2(prev_pt[1], prev_pt[2], rx, ry, next_pt[1], next_pt[2]) > 1e-12:
                    continue
                if _point_in_tri(rx, ry, t_a[0], t_a[1], t_b[0], t_b[1], t_c[0], t_c[1]):
                    dx, dy = rx - mx, ry - my
                    dist2 = dx * dx + dy * dy
                    if dist2 < 1e-14:
                        continue
                    ang = abs(math.atan2(dy, dx))
                    if ang < best_angle - 1e-12 or (abs(ang - best_angle) <= 1e-12 and dist2 < best_dist2):
                        best_angle = ang
                        best_dist2 = dist2
                        best_r = i
            if best_r >= 0:
                p_idx = best_r

    # If multiple copies of the same vertex exist in outer (from earlier bridges), pick the one
    # whose local angular sector contains the segment P -> M.
    p_orig = outer[p_idx][0]
    copies = [i for i, v in enumerate(outer) if v[0] == p_orig]
    if len(copies) > 1:
        for ci in copies:
            vp = outer[(ci - 1) % n]
            vc = outer[ci]
            vn = outer[(ci + 1) % n]
            if _in_cone(vp[1], vp[2], vc[1], vc[2], vn[1], vn[2], mx, my):
                p_idx = ci
                break

    # Splice hole into outer: outer[0..p_idx] + hole[m_idx..] + hole[..m_idx] + outer[p_idx..]
    return outer[:p_idx + 1] + hole[m_idx:] + hole[:m_idx + 1] + outer[p_idx:]


def _in_cone(px, py, cx, cy, nx, ny, tx, ty) -> bool:
    """True if ray C->T lies inside the interior cone of CCW corner (prev=P, curr=C, next=N)."""
    if _cross2(px, py, cx, cy, nx, ny) >= 0:
        # Convex vertex: T must be strictly left of P->C and C->N
        return _cross2(px, py, cx, cy, tx, ty) > 0 and _cross2(cx, cy, nx, ny, tx, ty) > 0
    # Reflex vertex: T is in cone iff NOT (right of P->C and right of C->N)
    return not (_cross2(px, py, cx, cy, tx, ty) <= 0 and _cross2(cx, cy, nx, ny, tx, ty) <= 0)


def _triangulate_poly_with_holes(outer_ccw, holes_cw):
    """Triangulate a 2D polygon with holes.
    Returns (verts_2d, tris_idx, contours_idx) where:
      - verts_2d: list of (x, y)
      - tris_idx: list of (i0, i1, i2) CCW triangles referencing verts_2d
      - contours_idx: list of vertex index lists (outer CCW, holes CW) for side-wall extrusion
    """
    verts_2d = []
    contours_idx = []

    outer_v = []
    for x, y in outer_ccw:
        idx = len(verts_2d)
        verts_2d.append((x, y))
        outer_v.append((idx, x, y))
    contours_idx.append([v[0] for v in outer_v])

    holes_v = []
    for h in holes_cw:
        hv = []
        for x, y in h:
            idx = len(verts_2d)
            verts_2d.append((x, y))
            hv.append((idx, x, y))
        contours_idx.append([v[0] for v in hv])
        holes_v.append(hv)

    # Sort holes by rightmost vertex descending so bridges don't cross unbridged holes
    holes_v.sort(key=lambda h: max(v[1] for v in h), reverse=True)

    poly = outer_v
    for hv in holes_v:
        poly = _bridge_hole(poly, hv)

    tris = _ear_clip(poly)
    return verts_2d, tris, contours_idx


def _ear_clip(poly):
    """Ear-clipping triangulation of a CCW simple polygon (possibly with bridge duplicates).
    Returns list of (i0, i1, i2) CCW triangles using original vertex indices.
    """
    if len(poly) > 300:
        return plateclip.ear_clip(poly)
    pts = list(poly)
    tris = []
    guard = len(pts) * len(pts) + 20

    while len(pts) > 3 and guard > 0:
        guard -= 1
        n = len(pts)

        # First, collapse any zero-width bridge spikes (prev.orig == next.orig)
        collapsed = False
        for i in range(n):
            ip = (i - 1) % n
            in_ = (i + 1) % n
            if pts[ip][0] == pts[in_][0]:
                # Remove i and in_ (or ip and i)
                if in_ > i:
                    pts.pop(in_)
                    pts.pop(i)
                else:
                    pts.pop(i)
                    pts.pop(in_)
                collapsed = True
                break
        if collapsed:
            continue

        # Find a valid ear (prefer strictly positive area)
        best_ear = -1
        best_score = -1.0
        for pass_idx in (0, 1):
            for i in range(n):
                a = pts[(i - 1) % n]
                b = pts[i]
                c = pts[(i + 1) % n]
                if a[0] == b[0] or b[0] == c[0] or a[0] == c[0]:
                    continue
                area2 = _cross2(a[1], a[2], b[1], b[2], c[1], c[2])
                if pass_idx == 0:
                    if area2 <= 1e-12:
                        continue
                else:
                    if area2 < -1e-10:
                        continue

                # Check no other vertex lies inside/on triangle (a, b, c)
                ax, ay, bx, by, cx, cy = a[1], a[2], b[1], b[2], c[1], c[2]
                minx = min(ax, bx, cx) - 1e-11
                maxx = max(ax, bx, cx) + 1e-11
                miny = min(ay, by, cy) - 1e-11
                maxy = max(ay, by, cy) + 1e-11
                blocked = False
                a_id, b_id, c_id = a[0], b[0], c[0]
                for j in range(n):
                    p = pts[j]
                    if p[0] == a_id or p[0] == b_id or p[0] == c_id:
                        continue
                    px, py = p[1], p[2]
                    if px < minx or px > maxx or py < miny or py > maxy:
                        continue
                    if _point_in_tri(px, py, ax, ay, bx, by, cx, cy):
                        blocked = True
                        break
                if blocked:
                    continue

                # Score by triangle quality (area / perimeter^2) to avoid slivers
                l1 = math.hypot(bx - ax, by - ay)
                l2 = math.hypot(cx - bx, cy - by)
                l3 = math.hypot(ax - cx, ay - cy)
                perim2 = (l1 + l2 + l3) ** 2 + 1e-18
                score = area2 / perim2
                if score > best_score:
                    best_score = score
                    best_ear = i
            if best_ear >= 0:
                break

        if best_ear < 0:
            # Last resort: clip vertex with smallest non-negative or least-negative cross
            best_ear = max(range(n), key=lambda i: _cross2(
                pts[(i - 1) % n][1], pts[(i - 1) % n][2],
                pts[i][1], pts[i][2],
                pts[(i + 1) % n][1], pts[(i + 1) % n][2],
            ))

        a = pts[(best_ear - 1) % n]
        b = pts[best_ear]
        c = pts[(best_ear + 1) % n]
        if a[0] != b[0] and b[0] != c[0] and a[0] != c[0]:
            tris.append((a[0], b[0], c[0]))
        pts.pop(best_ear)

    if len(pts) == 3:
        a, b, c = pts[0], pts[1], pts[2]
        if a[0] != b[0] and b[0] != c[0] and a[0] != c[0]:
            tris.append((a[0], b[0], c[0]))
    return tris


def _extrude_groups(groups, z0: float, z1: float):
    """Extrude [(outer_ccw, [hole_cw, ...]), ...] from z0 to z1 into a watertight (verts, tris)."""
    all_verts = []
    all_tris = []
    v_offset = 0

    for outer_ccw, holes_cw in groups:
        v2d, cap_tris, contours_idx = _triangulate_poly_with_holes(outer_ccw, holes_cw)
        if not cap_tris:
            continue
        nv = len(v2d)
        # Top vertices: v_offset .. v_offset + nv - 1 (at z1)
        # Bottom vertices: v_offset + nv .. v_offset + 2*nv - 1 (at z0)
        top_v = [(x, y, z1) for (x, y) in v2d]
        bot_v = [(x, y, z0) for (x, y) in v2d]
        all_verts.extend(top_v)
        all_verts.extend(bot_v)

        t_off = v_offset
        b_off = v_offset + nv

        # Top cap (CCW, normal +Z)
        for a, b, c in cap_tris:
            all_tris.append((t_off + a, t_off + b, t_off + c))
        # Bottom cap (CW, normal -Z)
        for a, b, c in cap_tris:
            all_tris.append((b_off + a, b_off + c, b_off + b))
        # Side walls along every contour (outer CCW -> outward normals; hole CW -> inward normals)
        for contour in contours_idx:
            m = len(contour)
            for i in range(m):
                u = contour[i]
                v = contour[(i + 1) % m]
                all_tris.append((t_off + u, b_off + u, b_off + v))
                all_tris.append((t_off + u, b_off + v, t_off + v))

        v_offset += 2 * nv

    if not all_verts or not all_tris:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)
    return np.array(all_verts, dtype=np.float32), np.array(all_tris, dtype=np.int32)


# ---------------------------------------------------------------- Plate shapes & hole clearance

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


def _slot_hole_contour(cx: float, cy: float, w: float, h: float, flat_tol: float = 0.05):
    """CW contour of a rounded slot (two half-caps joined by straight sides) centered at (cx, cy)."""
    r = max(0.05, min(w, h) * 0.5)
    run = max(0.0, (w - 2.0 * r) * 0.5)  # cap centers at cx +/- run
    cos_arg = max(-1.0, min(1.0, 1.0 - min(0.5, flat_tol / r)))
    dtheta = 2.0 * math.acos(cos_arg) if cos_arg < 1.0 else 0.2
    n_seg = max(8, min(64, int(math.ceil(math.pi / max(dtheta, 1e-4)))))
    pts = []
    for k in range(n_seg + 1):  # right cap, top -> right -> bottom
        ang = math.pi * 0.5 - math.pi * (k / n_seg)
        pts.append((cx + run + r * math.cos(ang), cy + r * math.sin(ang)))
    for k in range(1, n_seg + 1):  # left cap, bottom -> left -> top
        ang = -math.pi * 0.5 - math.pi * (k / n_seg)
        pts.append((cx - run + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def _point_to_segment_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _min_dist_to_contour(px: float, py: float, contour) -> float:
    best = float("inf")
    ax, ay = contour[-1]
    for bx, by in contour:
        d = _point_to_segment_dist(px, py, ax, ay, bx, by)
        if d < best:
            best = d
        ax, ay = bx, by
    return best


def _contour_bbox(contour):
    xs = [p[0] for p in contour]
    ys = [p[1] for p in contour]
    return min(xs), min(ys), max(xs), max(ys)


def _bbox_gap(a, b) -> float:
    """Gap between two bounding boxes (0.0 when they overlap)."""
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    return max(dx, dy)


def _point_segment_closest(px: float, py: float, ax: float, ay: float, bx: float, by: float):
    """Return (distance, source point, foot of perpendicular) from a point to a segment."""
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(px - ax, py - ay), (px, py), (ax, ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    fx, fy = ax + t * dx, ay + t * dy
    return math.hypot(px - fx, py - fy), (px, py), (fx, fy)


def _min_dist_to_contours_bounded(px: float, py: float, contours, bboxes, limit: float) -> float:
    """Distance from a point to the nearest contour, skipping boxes already farther than `limit`."""
    best = float("inf")
    for contour, (bx0, by0, bx1, by1) in zip(contours, bboxes):
        dx = bx0 - px if px < bx0 else (px - bx1 if px > bx1 else 0.0)
        dy = by0 - py if py < by0 else (py - by1 if py > by1 else 0.0)
        if dx * dx + dy * dy >= min(best, limit) ** 2:
            continue
        d = _min_dist_to_contour(px, py, contour)
        if d < best:
            best = d
            if best <= 0.0:
                return 0.0
    return best


def _group_edges(outer, holes):
    """Edges of one glyph group as (contour_index, local_index, contour_size, points, unit, bbox)."""
    contours = [outer] + list(holes)
    edges = []
    for ci, contour in enumerate(contours):
        n = len(contour)
        for i in range(n):
            ax, ay = contour[i]
            bx, by = contour[(i + 1) % n]
            dx, dy = bx - ax, by - ay
            ln = math.hypot(dx, dy)
            if ln < 1e-9:
                continue
            edges.append((ci, i, n, ax, ay, bx, by, dx / ln, dy / ln,
                          (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))))
    return contours, edges


def _min_stroke_mm(groups) -> float | None:
    """Estimate the thinnest printed stroke across laid-out text groups, in mm.

    Only pairs of nearly opposite edges count, and the midpoint of the shortest
    span between them must sit inside the solid (not in a counter) with room on
    both sides, which ignores notch cusps and flattening artefacts.
    """
    best = float("inf")
    for outer, holes in groups:
        contours, edges = _group_edges(outer, holes)
        if not contours or not edges:
            continue
        bboxes = [_contour_bbox(c) for c in contours]
        n_edges = len(edges)
        for ei in range(n_edges):
            ci_a, i_a, n_a, ax, ay, bx, by, uax, uay, box_a = edges[ei]
            for ej in range(ei + 1, n_edges):
                ci_b, i_b, n_b, cx, cy, dx, dy, ubx, uby, box_b = edges[ej]
                if ci_a == ci_b and (i_a - i_b) % n_a in (0, 1, n_a - 1):
                    continue
                if _bbox_gap(box_a, box_b) >= best:
                    continue
                if uax * ubx + uay * uby > _STROKE_OPPOSITE_DOT:
                    continue
                cands = (
                    _point_segment_closest(ax, ay, cx, cy, dx, dy),
                    _point_segment_closest(bx, by, cx, cy, dx, dy),
                    _point_segment_closest(cx, cy, ax, ay, bx, by),
                    _point_segment_closest(dx, dy, ax, ay, bx, by),
                )
                dist, src, foot = min(cands, key=lambda c: c[0])
                if dist >= best:
                    continue
                mx = 0.5 * (src[0] + foot[0])
                my = 0.5 * (src[1] + foot[1])
                if not _point_in_polygon(mx, my, outer):
                    continue
                if any(_point_in_polygon(mx, my, h) for h in holes):
                    continue
                depth_limit = _STROKE_MIDPOINT_DEPTH * dist
                if _min_dist_to_contours_bounded(mx, my, contours, bboxes, depth_limit) < depth_limit:
                    continue
                best = dist
                if best <= 1e-6:
                    return 0.0
    return None if math.isinf(best) else best


# ---------------------------------------------------------------- Boldening


def _offset_contour(contour, dist: float):
    """Move a closed contour `dist` outward along its own winding (negative shrinks it).

    Returns None when the result self-intersects or turns inside out.
    """
    n = len(contour)
    if n < 3:
        return None
    if dist == 0.0:
        return list(contour)
    limit = _MAX_MITER_RATIO * abs(dist)
    out = []
    for i in range(n):
        ax, ay = contour[(i - 1) % n]
        px, py = contour[i]
        bx, by = contour[(i + 1) % n]
        e1x, e1y = px - ax, py - ay
        e2x, e2y = bx - px, by - py
        l1, l2 = math.hypot(e1x, e1y), math.hypot(e2x, e2y)
        if l1 < 1e-9 or l2 < 1e-9:
            out.append((px, py))
            continue
        n1x, n1y = e1y / l1, -e1x / l1
        n2x, n2y = e2y / l2, -e2x / l2
        bis_x, bis_y = n1x + n2x, n1y + n2y
        m2 = bis_x * bis_x + bis_y * bis_y
        if m2 < 1e-12:
            out.append((px + dist * n1x, py + dist * n1y))
            continue
        m = math.sqrt(m2)
        step = 2.0 * dist / m
        if abs(step) > limit:
            step = limit if dist > 0 else -limit
        out.append((px + (bis_x / m) * step, py + (bis_y / m) * step))
    out = _clean_polygon(out)
    if len(out) < 3:
        return None
    return out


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
    for i in range(len(a)):
        ax, ay = a[i]
        bx, by = a[(i + 1) % len(a)]
        for j in range(len(b)):
            cx, cy = b[j]
            dx, dy = b[(j + 1) % len(b)]
            if _segments_intersect_proper(ax, ay, bx, by, cx, cy, dx, dy):
                return True
    return False


def _offset_group(group, dist: float):
    """Bolden one glyph group: outer contours grow, counters shrink back by the same amount."""
    outer, holes = group
    grow = dist if _signed_area(outer) > 0.0 else -dist
    new_outer = _offset_contour(outer, grow)
    if new_outer is None or abs(_signed_area(new_outer)) <= abs(_signed_area(outer)):
        return None
    if not _contour_is_simple(new_outer):
        return None
    new_holes = []
    for hole in holes:
        shrink = -dist if _signed_area(hole) > 0.0 else dist
        shrunk = _offset_contour(hole, shrink)
        if shrunk is None or abs(_signed_area(shrunk)) >= abs(_signed_area(hole)):
            return None
        if not _contour_is_simple(shrunk):
            return None
        if not all(_point_in_polygon(x, y, new_outer) for x, y in shrunk):
            return None
        if _contours_cross(new_outer, shrunk):
            return None
        new_holes.append(shrunk)
    return (new_outer, new_holes)


def _groups_collide(a, b) -> bool:
    if _bbox_gap(_contour_bbox(a[0]), _contour_bbox(b[0])) > 0.0:
        return False
    a_contours = [a[0]] + list(a[1])
    b_contours = [b[0]] + list(b[1])
    for ca in a_contours:
        for cb in b_contours:
            if _contours_cross(ca, cb):
                return True
    return False


def _bolden_groups(groups, bolden_mm: float):
    """Thicken every glyph by `bolden_mm`, backing off where that would break a glyph,
    pinch a stroke thinner than it started, or merge neighbouring glyphs.
    Returns (groups, mm actually applied)."""
    if bolden_mm <= 0.0 or not groups:
        return groups, 0.0

    def fit(group, want: float):
        base = _min_stroke_mm([group])
        for attempt in range(4):
            dist = want * (0.5 ** attempt)
            if dist <= 0.0:
                break
            cand = _offset_group(group, dist)
            if cand is None:
                continue
            if base is not None:
                after = _min_stroke_mm([cand])
                # Small slack absorbs measurement noise; a real pinch is rejected.
                if after is None or after < base * 0.97 - 0.01:
                    continue
            return cand, dist
        return group, 0.0

    built = []
    for group in groups:
        result, dist = fit(group, bolden_mm)
        built.append([group, result, dist])

    def back_off(entry):
        entry[1], entry[2] = fit(entry[0], entry[2] * 0.5)

    def drop(entry):
        entry[1], entry[2] = entry[0], 0.0

    def clash_pair():
        for i in range(len(built)):
            for j in range(i + 1, len(built)):
                if built[i][2] == 0.0 and built[j][2] == 0.0:
                    continue
                if _groups_collide(built[i][1], built[j][1]):
                    return i, j
        return None

    for _ in range(3):
        clash = clash_pair()
        if not clash:
            break
        i, j = clash
        if built[i][2] > built[j][2]:
            back_off(built[i])
        elif built[j][2] > built[i][2]:
            back_off(built[j])
        else:
            back_off(built[i])
            back_off(built[j])

    while True:
        clash = clash_pair()
        if not clash:
            break
        i, j = clash
        drop(built[i] if built[i][2] >= built[j][2] else built[j])

    applied = max((entry[2] for entry in built), default=0.0)
    return [entry[1] for entry in built], applied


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
_SVG_FUNC_RE = re.compile(r"([A-Za-z]+)\s*\(([^()]*)\)")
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
            cx = args[1] if len(args) > 2 else 0.0
            cy = args[2] if len(args) > 2 else 0.0
            ca, sa = math.cos(angle), math.sin(angle)
            part = (ca, sa, -sa, ca, cx - ca * cx + sa * cy, cy - sa * cx - ca * cy)
        elif kind in ("skewx", "skewy") and not args:
            raise ValueError(_SVG_UNSUPPORTED_TRANSFORM)
        elif kind == "skewx":
            part = (1.0, 0.0, math.tan(math.radians(args[0])), 1.0, 0.0, 0.0)
        elif kind == "skewy":
            part = (1.0, math.tan(math.radians(args[0])), 0.0, 1.0, 0.0, 0.0)
        elif kind == "matrix" and len(args) == 6:
            part = tuple(args)
        else:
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


def _svg_path_contours(d: str, tol: float):
    """Closed contours from an SVG path, straight lines and simple curves only."""
    tokens = _SVG_TOKEN_RE.findall(d)
    contours = []
    poly = []
    cur = [0.0, 0.0]
    start = [0.0, 0.0]
    ctrl = None
    cmd = None
    i = 0

    def take() -> float:
        nonlocal i
        if i >= len(tokens) or tokens[i][1] == "":
            raise ValueError(_SVG_SHAPE_ERROR)
        value = float(tokens[i][1])
        i += 1
        return value

    def move_to(x: float, y: float):
        cur[0], cur[1] = x, y

    while i < len(tokens):
        letter, number = tokens[i]
        if number != "":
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
            poly = []
            move_to(start[0], start[1])
            ctrl = None
            continue
        if upper not in "MLHVQC":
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
            ctrl = None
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
            ctrl = None
        elif upper == "Q":
            x1, y1 = take(), take()
            x, y = take(), take()
            if rel:
                x1 += cur[0]
                y1 += cur[1]
                x += cur[0]
                y += cur[1]
            _flatten_quad((cur[0], cur[1]), (x1, y1), (x, y), tol, poly)
            move_to(x, y)
            ctrl = (x1, y1)
        else:
            x1, y1, x2, y2 = take(), take(), take(), take()
            x, y = take(), take()
            if rel:
                x1 += cur[0]
                y1 += cur[1]
                x2 += cur[0]
                y2 += cur[1]
                x += cur[0]
                y += cur[1]
            _flatten_cubic((cur[0], cur[1]), (x1, y1), (x2, y2), (x, y), tol, poly)
            move_to(x, y)
            ctrl = (x2, y2)

    if len(poly) >= 3:
        contours.append(poly)
    return contours


_SVG_SKIP_TAGS = {"title", "desc", "metadata", "defs", "style", "clippath", "mask", "pattern", "text", "tspan", "image"}
_SVG_REJECT_TAGS = {"use", "line", "polyline", "textpath", "filter", "foreignobject"}


def _svg_shape_contours(elem, tol: float):
    """Raw (unflipped, user-unit) contours of one shape element; empty for anything not solid."""
    tag = _svg_local_name(elem.tag)
    if tag in _SVG_SKIP_TAGS:
        return []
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
    local_mat = mat
    transform = _svg_attr(elem, "transform")
    if transform:
        local_mat = _mat_mul(mat, _parse_svg_transform(transform))
    fill = _svg_attr(elem, "fill")
    if fill is not None:
        fill_none = fill.strip().lower() in ("none", "transparent")
    if (_svg_attr(elem, "fill-rule") or "").strip().lower() == "evenodd":
        even_odd = True
    if not fill_none:
        for contour in _svg_shape_contours(elem, tol):
            out.append([_mat_apply(local_mat, x, y) for (x, y) in contour])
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
    except _ET.ParseError:
        raise ValueError("This SVG is not valid, so it cannot be read.")
    if _svg_local_name(root.tag) != "svg":
        raise ValueError("This does not look like an SVG logo.")
    view = _svg_attr(root, "viewBox")
    numbers = _svg_numbers(view) if view else []
    vb_w = abs(numbers[2]) if len(numbers) == 4 else _svg_len(_svg_attr(root, "width") or "0")
    vb_h = abs(numbers[3]) if len(numbers) == 4 else _svg_len(_svg_attr(root, "height") or "0")
    tol = 0.5 * _ICON_FLAT_TOL * max(vb_w, vb_h, 100.0)
    contours = []
    even_odd = _svg_walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), tol, False, contours)
    kept = []
    total_points = 0
    for contour in contours:
        contour = _clean_polygon(contour)
        if len(contour) < 3 or abs(_signed_area(contour)) < 1e-9:
            continue
        total_points += len(contour)
        kept.append(contour)
    if len(kept) > _MAX_SVG_CONTOURS or total_points > _MAX_SVG_POINTS:
        raise ValueError("This SVG has too many shapes to build. Save it as a simpler logo and try again.")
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


def _place_icon(groups, text_bbox, text_h: float, side: str, scale: float, gap: float):
    """Icon solids placed beside the text, scaled to the letters, centred on the text block."""
    contours = [c for outer, holes in groups for c in [outer] + list(holes)]
    xs = [x for c in contours for (x, _y) in c]
    ys = [y for c in contours for (_x, y) in c]
    nat_w = max(xs) - min(xs)
    nat_h = max(ys) - min(ys)
    if nat_w <= 0.0 or nat_h <= 0.0:
        return [], None
    target_h = max(0.5, text_h * scale)
    size = target_h / nat_h
    if size > 1e6 or nat_w * size > 1e4:
        raise ValueError("This logo does not fit the plate at that size. Try a smaller icon scale.")
    w = nat_w * size
    txmin, txmax, tymin, tymax = text_bbox
    cx, cy = 0.5 * (txmin + txmax), 0.5 * (tymin + tymax)
    if side == "left":
        cx = txmin - gap - 0.5 * w
    elif side == "right":
        cx = txmax + gap + 0.5 * w
    elif side == "above":
        cy = tymax + gap + 0.5 * target_h
    else:
        cy = tymin - gap - 0.5 * target_h
    placed = []
    for outer, holes in groups:
        placed.append((
            [(x * size + cx, y * size + cy) for (x, y) in outer],
            [[(x * size + cx, y * size + cy) for (x, y) in h] for h in holes],
        ))
    return placed, (cx - 0.5 * w, cx + 0.5 * w, cy - 0.5 * target_h, cy + 0.5 * target_h)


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


# ---------------------------------------------------------------- QR code on the back of the plate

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


def _qr_rect_contour(x0: float, y0: float, x1: float, y1: float, cw: bool):
    contour = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return list(reversed(contour)) if cw else contour


def _qr_hole_bounds(hole):
    xs = [p[0] for p in hole]
    ys = [p[1] for p in hole]
    return min(xs), min(ys), max(xs), max(ys)


def _qr_free_rect(plate_w: float, plate_h: float, hole_bounds):
    """The room left inside the plate once the hanging holes are cut out of it: the part holding the biggest square."""
    left = -plate_w * 0.5 + _QR_EDGE_CLEAR_MM
    right = plate_w * 0.5 - _QR_EDGE_CLEAR_MM
    bottom = -plate_h * 0.5 + _QR_EDGE_CLEAR_MM
    top = plate_h * 0.5 - _QR_EDGE_CLEAR_MM

    for x0, y0, x1, y1 in hole_bounds:
        x0 -= _QR_HOLE_CLEAR_MM
        x1 += _QR_HOLE_CLEAR_MM
        y0 -= _QR_HOLE_CLEAR_MM
        y1 += _QR_HOLE_CLEAR_MM
        if x0 >= right or x1 <= left or y0 >= top or y1 <= bottom:
            continue
        around = [
            (left, bottom, x0, top),
            (x1, bottom, right, top),
            (left, bottom, right, y0),
            (left, y1, right, top),
        ]
        around = [r for r in around if r[2] > r[0] and r[3] > r[1]]
        if not around:
            return None
        left, bottom, right, top = max(
            around,
            key=lambda r: (min(r[2] - r[0], r[3] - r[1]), (r[2] - r[0]) * (r[3] - r[1])),
        )

    if right - left <= 0.0 or top - bottom <= 0.0:
        return None
    return left, bottom, right, top


def _qr_half_side_fits(cx: float, cy: float, half: float, plate_outer) -> bool:
    if half <= 0.0:
        return False
    for px, py in ((cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half)):
        if not _point_in_polygon(px, py, plate_outer):
            return False
        if _min_dist_to_contour(px, py, plate_outer) < _QR_EDGE_CLEAR_MM:
            return False
    return True


def _qr_fit(plate_w: float, plate_h: float, plate_outer, plate_holes, dim: int):
    """Biggest square that holds a QR code of dim modules: (cx, cy, half, module) or None when it cannot fit.

    plate_holes are the holes as they are built, so an oval plate or a mirrored face-down plate
    keeps its holes clear of the code.
    """
    rect = _qr_free_rect(plate_w, plate_h, [_qr_hole_bounds(h) for h in plate_holes])
    if rect is None:
        return None
    left, bottom, right, top = rect
    cx, cy = 0.5 * (left + right), 0.5 * (bottom + top)

    lo, hi = 0.0, 0.5 * min(right - left, top - bottom)
    for _ in range(48):
        mid = 0.5 * (lo + hi)
        if _qr_half_side_fits(cx, cy, mid, plate_outer):
            lo = mid
        else:
            hi = mid

    half = lo
    module = (2.0 * half) / (dim + 2 * _QR_QUIET_MODULES)
    if module < _QR_MIN_MODULE_MM:
        return None
    return cx, cy, half, module


def _qr_outer_contour(plate_w: float, plate_h: float, shape: str, corner_mm: float):
    return _rounded_rect_contour(plate_w, plate_h, corner_mm) if shape == "rounded" else _oval_contour(plate_w, plate_h)


def _qr_grown_to_fit(plate_w: float, plate_h: float, shape: str, corner_mm: float, built_holes, dim: int,
                     mode: str = "plain"):
    """Grow the plate outline until a readable code fits: (plate_w, plate_h, outer, placed, grew_mm, grew_word).

    The outline grows around the hanging holes and the laid-out text, so a nameplate with a long link gets
    bigger rather than a QR code too small to scan. Growth is capped at `_QR_GROW_LIMIT_MM` and at the
    plate's longer side, so a plate grows to carry a scannable code but never out of proportion.

    Only growth that keeps the hanging layout as designed is offered: a plate hung by a keyring hole or
    screw holes only grows taller, so its holes stay at the ends; a lanyard slot plate grows on the side
    that keeps the slot centred above the name; a plate with no hole can go either way.
    """
    limit = min(_QR_GROW_LIMIT_MM, max(plate_w, plate_h))
    if mode == "ends":
        attempts = [(True, False)]
    elif mode == "slot":
        attempts = [(True, False), (True, True), (False, True)]
    elif plate_h <= plate_w:
        attempts = [(True, False), (False, True), (True, True)]
    else:
        attempts = [(False, True), (True, False), (True, True)]

    for grow_height, grow_width in attempts:
        base_w, base_h = plate_w, plate_h
        word = "taller" if grow_height and not grow_width else "wider" if grow_width else "bigger"

        def placed_at(grew: float):
            w = base_w + (grew if grow_width else 0.0)
            h = base_h + (grew if grow_height else 0.0)
            outer = _qr_outer_contour(w, h, shape, corner_mm)
            placed = _qr_fit(w, h, outer, built_holes, dim)
            return None if placed is None else (w, h, outer, placed)

        if limit <= 0.0 or placed_at(limit) is None:
            continue
        lo, hi = 0.0, limit
        for _ in range(24):
            mid = 0.5 * (lo + hi)
            if placed_at(mid) is None:
                lo = mid
            else:
                hi = mid
        grown = placed_at(round(hi * 10.0 + 0.999) / 10.0)
        if grown is not None:
            w, h, outer, placed = grown
            return w, h, outer, placed, max(h - base_h, w - base_w), word
    return None


def _qr_light_groups(grid, cx: float, cy: float, half: float, mirror_x: bool):
    """The light modules and the quiet zone as merged boxes that fill the recess back to the plate face.

    The whole code area is cut out of the plate at the recess depth and the light modules and the
    two-module quiet zone are put back, so the dark modules are the only parts that sink and the back
    stays flat around them. mirror_x builds the code left-to-right reversed, which is how it has to be
    laid down to read correctly off the face of the plate it sits on.
    """
    dim = len(grid)
    cells = dim + 2 * _QR_QUIET_MODULES
    module = (2.0 * half) / cells

    solid = [[True] * cells for _ in range(cells)]
    for r in range(dim):
        for c in range(dim):
            if grid[r][c]:
                solid[r + _QR_QUIET_MODULES][c + _QR_QUIET_MODULES] = False

    groups = []
    taken = [[False] * cells for _ in range(cells)]
    for r in range(cells):
        for c in range(cells):
            if not solid[r][c] or taken[r][c]:
                continue
            end_c = c
            while end_c < cells and solid[r][end_c] and not taken[r][end_c]:
                end_c += 1
            end_r = r
            while end_r < cells and all(solid[end_r][k] and not taken[end_r][k] for k in range(c, end_c)):
                end_r += 1
            for rr in range(r, end_r):
                for cc in range(c, end_c):
                    taken[rr][cc] = True

            u0 = (c - cells * 0.5) * module
            u1 = (end_c - cells * 0.5) * module
            v0 = (cells * 0.5 - end_r) * module
            v1 = (cells * 0.5 - r) * module
            x0, x1 = (cx - u1, cx - u0) if mirror_x else (cx + u0, cx + u1)
            groups.append((_qr_rect_contour(x0, cy + v0, x1, cy + v1, False), []))
    return groups


def _qr_preview_rects(grid, cx: float, cy: float, half: float, mirror_x: bool, z: float, plate_colour: str):
    """Flat [x0, y0, x1, y1, z] patches that make the code readable in the 3D preview; never written to a file.

    A light plate gets its dark modules painted dark, any other plate gets the light field painted light, so
    the code is always dark on light whatever the filament.
    """
    r, g, b = (int(plate_colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (r, g, b)]
    light_plate = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2] >= 0.4
    if light_plate:
        cells = len(grid) + 2 * _QR_QUIET_MODULES
        module = 2.0 * half / cells
        boxes = []
        for row, line in enumerate(grid):
            for col, dark in enumerate(line):
                if dark:
                    u = (col + _QR_QUIET_MODULES - cells * 0.5) * module
                    v = (cells * 0.5 - row - _QR_QUIET_MODULES - 1) * module
                    x0 = cx - u - module if mirror_x else cx + u
                    boxes.append([x0, cy + v, x0 + module, cy + v + module])
    else:
        boxes = []
        for outer, _holes in _qr_light_groups(grid, cx, cy, half, mirror_x):
            xs = [p[0] for p in outer]
            ys = [p[1] for p in outer]
            boxes.append([min(xs), min(ys), max(xs), max(ys)])
    paint = "#101010" if light_plate else "#F4F4F4"
    return paint, [[round(float(v), 4) for v in box] + [round(float(z), 4)] for box in boxes]


# ---------------------------------------------------------------- Text layout & build

def _normalize_colour(value, fallback: str) -> str:
    if isinstance(value, str) and _HEX_COLOUR.match(value.strip()):
        s = value.strip().lstrip("#").upper()
        return "#" + s
    return fallback


def _layout_text(lines_spec, font: _TTFont):
    """Layout lines into a list of (outer_ccw, [hole_cw, ...]) groups + warnings + bbox.
    Returns (groups, bbox_or_None, warnings).
    """
    warnings = []
    missing_chars = []
    missing_seen = set()

    rendered_lines = []  # list of (line_groups, xmin, xmax, ymin, ymax, size_mm)
    for entry in lines_spec:
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text") or "")
        size_mm = float(entry.get("size_mm") or 12.0)
        if size_mm <= 0:
            size_mm = 12.0
        scale = size_mm / float(font.cap_height)

        pen_x = 0.0
        prev_gid = None
        line_groups = []
        lxmin = float("inf")
        lxmax = float("-inf")
        lymin = float("inf")
        lymax = float("-inf")

        for ch in text:
            if ch in ("\r", "\n"):
                continue
            if ch == " ":
                sp_gid = font.glyph_id(" ")
                adv = font.advance(sp_gid) if sp_gid else int(font.units_per_em * 0.28)
                pen_x += adv * scale
                prev_gid = sp_gid or None
                continue
            gid = font.glyph_id(ch)
            if gid == 0:
                if ch not in missing_seen:
                    missing_seen.add(ch)
                    missing_chars.append(ch)
                prev_gid = None
                continue
            if prev_gid is not None:
                pen_x += font.kerning(prev_gid, gid) * scale

            contours = font.glyph_polygons(gid, scale, flat_tol_mm=0.05)
            if contours:
                shifted = [[(x + pen_x, y) for (x, y) in c] for c in contours]
                for c in shifted:
                    for x, y in c:
                        if x < lxmin:
                            lxmin = x
                        if x > lxmax:
                            lxmax = x
                        if y < lymin:
                            lymin = y
                        if y > lymax:
                            lymax = y
                line_groups.extend(_classify_contours(shifted))

            pen_x += font.advance(gid) * scale
            prev_gid = gid

        if line_groups:
            rendered_lines.append((line_groups, lxmin, lxmax, lymin, lymax, size_mm))

    for ch in missing_chars:
        warnings.append(f"Skipped unsupported character '{ch}'")

    if not rendered_lines:
        return [], None, warnings

    # Stack lines top-to-bottom, each horizontally centered at x=0
    all_groups = []
    cur_top = 0.0
    for idx, (lgroups, lxmin, lxmax, lymin, lymax, size_mm) in enumerate(rendered_lines):
        dx = -0.5 * (lxmin + lxmax)
        if idx == 0:
            dy = -lymax
            cur_top = lymin + dy
        else:
            prev_size = rendered_lines[idx - 1][5]
            gap = 0.35 * min(prev_size, size_mm)
            target_top = cur_top - gap
            dy = target_top - lymax
            cur_top = lymin + dy

        for outer, holes in lgroups:
            s_outer = [(x + dx, y + dy) for (x, y) in outer]
            s_holes = [[(x + dx, y + dy) for (x, y) in h] for h in holes]
            all_groups.append((s_outer, s_holes))

    # Compute overall text bbox and center at (0, 0)
    xs = [x for o, _ in all_groups for (x, _y) in o]
    ys = [y for o, _ in all_groups for (_x, y) in o]
    txmin, txmax = min(xs), max(xs)
    tymin, tymax = min(ys), max(ys)
    cx = 0.5 * (txmin + txmax)
    cy = 0.5 * (tymin + tymax)

    centered = []
    for outer, holes in all_groups:
        c_outer = [(x - cx, y - cy) for (x, y) in outer]
        c_holes = [[(x - cx, y - cy) for (x, y) in h] for h in holes]
        centered.append((c_outer, c_holes))

    half_w = 0.5 * (txmax - txmin)
    half_h = 0.5 * (tymax - tymin)
    return centered, (-half_w, half_w, -half_h, half_h), warnings


def _shift_groups(groups, dx: float, dy: float):
    if dx == 0.0 and dy == 0.0:
        return groups
    return [
        ([(x + dx, y + dy) for (x, y) in o], [[(x + dx, y + dy) for (x, y) in h] for h in hs])
        for o, hs in groups
    ]


def _recenter_groups(groups):
    """Recentre laid-out groups (after boldening) and return (groups, bbox)."""
    xs = [x for outer, _ in groups for (x, _y) in outer]
    ys = [y for outer, _ in groups for (_x, y) in outer]
    if not xs or not ys:
        return groups, None
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    shifted = _shift_groups(groups, -0.5 * (xmin + xmax), -0.5 * (ymin + ymax))
    return shifted, (
        -0.5 * (xmax - xmin), 0.5 * (xmax - xmin),
        -0.5 * (ymax - ymin), 0.5 * (ymax - ymin),
    )


def _mirror_contour_x(contour):
    """Mirror one contour left-to-right, keeping its winding (CCW outers stay CCW, CW holes stay CW)."""
    return [(-x, y) for (x, y) in reversed(contour)]


def _mirror_groups_x(groups):
    """Mirror laid-out groups left-to-right, keeping outer contours CCW and holes CW."""
    return [(_mirror_contour_x(o), [_mirror_contour_x(h) for h in hs]) for o, hs in groups]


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


def _merge_cut_contours(cut_outlines):
    """Cut outlines for a face-down plate (CCW), with overlapping ones merged into one outline.

    Letters such as Å and Ç draw their accents as separate contours that overlap the base glyph.
    The plate can only be cut along the outline of the combined shape, so crossing outlines are
    replaced by their union; an outline another cut already covers is dropped.
    """
    merged = [list(c) if _signed_area(c) > 0.0 else list(reversed(c)) for c in cut_outlines]
    while True:
        pair = None
        for i in range(len(merged)):
            for j in range(i + 1, len(merged)):
                if _contours_cross(merged[i], merged[j]):
                    pair = (i, j)
                    break
            if pair:
                break
        if not pair:
            break
        i, j = pair
        union = _union_crossing_contours(merged[i], merged[j])
        if not union:
            break
        merged = merged[:i] + union + merged[i + 1:j] + merged[j + 1:]

    kept = []
    for contour in merged:
        px, py = _side_probe(contour, 0, 0.5, True)
        if any(_point_in_polygon(px, py, other) for other in merged if other is not contour):
            continue
        kept.append(contour)
    return kept or merged


def _inlay_groups(plate_outer, plate_holes, mirrored_letters):
    """First-layer outline of a face-down plate: the plate with the letters cut out of it.

    mirrored_letters are already mirrored (outer CCW, counters CW). Each letter outer is cut out of
    the plate as a hole and each letter counter comes back as a solid island of plate, so the plate
    and the letters fill the plate outline side by side in the same layers without overlapping.
    A letter outer (CCW) is cut out as a CW hole; its counters (CW) come back as CCW islands.
    """
    holes = [_mirror_contour_x(h) for h in plate_holes]
    islands = []
    cut_outlines = [outer for outer, _ in mirrored_letters]
    for _, counters in mirrored_letters:
        islands.extend((list(reversed(counter)), []) for counter in counters)
    holes.extend(list(reversed(c)) for c in _merge_cut_contours(cut_outlines))
    return [(_mirror_contour_x(plate_outer), holes)] + islands


def _join_meshes(first: tuple, second: tuple):
    """Two watertight (verts, tris) bodies as one body, both shells kept closed."""
    verts_a, tris_a = first
    verts_b, tris_b = second
    if len(verts_b) == 0:
        return verts_a, tris_a
    if len(verts_a) == 0:
        return verts_b, tris_b
    offset = len(verts_a)
    verts = np.concatenate((verts_a, verts_b)).astype(np.float32)
    tris = np.concatenate((tris_a, (tris_b + offset).astype(np.int32))).astype(np.int32)
    return verts, tris


def _bolden_mm_from_spec(value) -> float:
    """Read spec['bolden_mm'], capped at the safe maximum instead of rejected."""
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        val = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(val) or val <= 0.0:
        return 0.0
    return min(val, _MAX_BOLDEN_MM)


def _icon_scale_from_spec(value) -> float:
    """Read icon scale as a fraction of text height, clamped to printable bounds."""
    if value is None or isinstance(value, bool):
        return 1.0
    try:
        val = float(value)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(val):
        return 1.0
    return min(max(val, _ICON_SCALE_MIN), _ICON_SCALE_MAX)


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


def _thin_stroke_warning(stroke_mm: float, nozzle_mm: float) -> str:
    return (
        f"{_THIN_STROKE_PREFIX} the thinnest letter stroke is {stroke_mm:.2f} mm, "
        f"below what a {nozzle_mm:.2f} mm nozzle prints cleanly. Use larger text or raise Letter boldness."
    )


def _stroke_fields(groups, nozzle_mm: float) -> dict:
    """Stroke estimate + thin-stroke flag for laid-out text groups."""
    stroke_mm = _min_stroke_mm(groups)
    thin = stroke_mm is not None and stroke_mm < nozzle_mm * _THIN_STROKE_FACTOR
    return {
        "stroke_mm": round(stroke_mm, 4) if stroke_mm is not None else None,
        "nozzle_mm": round(nozzle_mm, 4),
        "thin_strokes": bool(thin),
    }


# ---------------------------------------------------------------- Magnet & NFC pockets on the back

def _pocket_preset(preset_id):
    return _POCKET_PRESETS.get(str(preset_id or "").strip().lower())


def _pocket_ids_from_spec(raw):
    """Read spec['pockets'] as known pocket sizes: (preset ids, error)."""
    if raw in (None, "", {}, []):
        return [], None
    if not isinstance(raw, list):
        return None, "Pockets must be a list of pocket sizes."
    ids = []
    for entry in raw:
        if isinstance(entry, dict):
            entry = entry.get("preset") or entry.get("id") or entry.get("name")
        pid = str(entry or "").strip().lower()
        if not pid:
            continue
        if _pocket_preset(pid) is None:
            return None, _POCKET_UNKNOWN_ERROR
        if pid not in ids:
            ids.append(pid)
    if len(ids) > _POCKET_MAX_PRESETS:
        return None, _POCKET_TOO_MANY_ERROR
    return ids, None


def _pocket_open_mm(preset_id):
    """A pocket as it is cut: the item with a little room to drop it in, and how deep it sits."""
    preset = _pocket_preset(preset_id)
    item_w, item_h, item_t = preset["item_mm"]
    return item_w + _POCKET_FIT_MM, item_h + _POCKET_FIT_MM, item_t + _POCKET_FIT_MM


def _pocket_min_floor_mm(nozzle_mm: float) -> float:
    """Solid plate a pocket must leave under its floor, so it stays a pocket and not a hole through."""
    return max(_POCKET_MIN_FLOOR_MM, _POCKET_FLOOR_LAYERS * float(nozzle_mm))


def _pocket_block(preset_id) -> dict:
    preset = _pocket_preset(preset_id)
    open_w, open_h, depth_mm = _pocket_open_mm(preset_id)
    return {
        "preset": str(preset_id).strip().lower(),
        "label": preset["label"],
        "shape": preset["shape"],
        "item_mm": list(preset["item_mm"]),
        "open_mm": [round(open_w, 4), round(open_h, 4)],
        "depth_mm": round(depth_mm, 4),
        "count": preset["count"],
        "hw": 0.5 * open_w,
        "hh": 0.5 * open_h,
    }


def _pocket_contour(cx: float, cy: float, w: float, h: float, shape: str):
    """CW contour of one pocket: a circle for a round item, a rounded rectangle for a block item."""
    if shape == "rect":
        corner = min(_POCKET_CORNER_MM, 0.5 * min(w, h))
        return list(reversed(_shift_contour(_rounded_rect_contour(w, h, corner), cx, cy)))
    return _circle_hole_contour(cx, cy, 0.5 * max(w, h))


def _pocket_rect(cx: float, cy: float, hw: float, hh: float):
    return (cx - hw, cy - hh, cx + hw, cy + hh)


def _rect_grown(rect, by: float):
    return (rect[0] - by, rect[1] - by, rect[2] + by, rect[3] + by)


def _rects_touch(a, b) -> bool:
    """True when two rectangles overlap or meet."""
    return not (a[2] <= b[0] + 1e-6 or b[2] <= a[0] + 1e-6 or a[3] <= b[1] + 1e-6 or b[3] <= a[1] + 1e-6)


def _pocket_rect_fits(rect, plate_outer, forbidden) -> bool:
    """A pocket box that stays inside the plate outline and clear of everything it has to avoid."""
    if any(_rects_touch(rect, f) for f in forbidden):
        return False
    x0, y0, x1, y1 = rect
    mid_x, mid_y = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (mid_x, y0), (x1, mid_y), (mid_x, y1), (x0, mid_y)):
        if not _point_in_polygon(px, py, plate_outer):
            return False
        if _min_dist_to_contour(px, py, plate_outer) < _POCKET_EDGE_CLEAR_MM:
            return False
    return True


def _pocket_zone_centers(block, zone: str, shift: float, text_cx: float, text_cy: float,
                        text_hw: float, text_hh: float):
    """Where one pocket group sits for one arrangement: beside the name, under it, over it, or at one end."""
    hw, hh, count = block["hw"], block["hh"], block["count"]
    if zone == "spread":
        off = text_hw + _POCKET_TEXT_CLEAR_MM + hw
        return [(text_cx - off, text_cy), (text_cx + off, text_cy)]
    if zone in ("below", "above"):
        sign = -1.0 if zone == "below" else 1.0
        cy = text_cy + sign * (text_hh + _POCKET_TEXT_CLEAR_MM + hh) + sign * shift
        off = hw + 0.5 * _POCKET_GAP_MM
        return [(text_cx - off, cy), (text_cx + off, cy)] if count == 2 else [(text_cx, cy)]
    sign = -1.0 if zone == "left" else 1.0
    cx = text_cx + sign * (text_hw + _POCKET_TEXT_CLEAR_MM + hw) + sign * shift
    off = hh + 0.5 * _POCKET_GAP_MM
    return [(cx, text_cy - off), (cx, text_cy + off)] if count == 2 else [(cx, text_cy)]


_POCKET_ZONES = ("spread", "below", "above", "left", "right")


def _pocket_arrangements(blocks, text_cx: float, text_cy: float, text_hw: float, text_hh: float):
    """Pocket placements to try, two groups in the same zone stacked away from the name."""
    for zones in itertools.product(_POCKET_ZONES, repeat=len(blocks)):
        if any(zone == "spread" and block["count"] != 2 for zone, block in zip(zones, blocks)):
            continue
        placed = []
        stacked = {}
        for zone, block in zip(zones, blocks):
            shift = stacked.get(zone, 0.0)
            centers = _pocket_zone_centers(block, zone, shift, text_cx, text_cy, text_hw, text_hh)
            stacked[zone] = shift + (
                2.0 * block["hh"] + _POCKET_GAP_MM if zone in ("below", "above")
                else 2.0 * block["hw"] + _POCKET_GAP_MM
            )
            placed.append((block, zone, centers))
        yield placed


def _pocket_places(plate_outer, forbidden, blocks, text_cx: float, text_cy: float,
                   text_hw: float, text_hh: float):
    """The first arrangement where every pocket fits: [(block, zone, centers)], or None."""
    for placed in _pocket_arrangements(blocks, text_cx, text_cy, text_hw, text_hh):
        boxes = [(_pocket_rect(cx, cy, block["hw"], block["hh"]), block)
                 for block, _, centers in placed for cx, cy in centers]
        for i, (rect, _) in enumerate(boxes):
            neighbours = [_rect_grown(other, 0.5 * _POCKET_GAP_MM) for j, (other, _) in enumerate(boxes) if j != i]
            if not _pocket_rect_fits(rect, plate_outer, list(forbidden) + neighbours):
                break
        else:
            return placed
    return None


def _pocket_grown_to_fit(plate_w: float, plate_h: float, shape: str, corner_mm: float,
                         forbidden, blocks, mode: str, text_cx: float, text_cy: float,
                         text_hw: float, text_hh: float):
    """Grow the plate outline until every pocket fits: (plate_w, plate_h, outer, placed, grew_mm, grew_word).

    The outline grows around the hanging holes and the laid-out name, so a nameplate gets bigger rather
    than a pocket too shallow to hold its magnet. Growth is capped at `_POCKET_GROW_LIMIT_MM` only, so a
    small plate still gets room for the pocket it was asked for, and a plate hung by its ends grows taller
    first so its holes stay at the ends.
    """
    limit = _POCKET_GROW_LIMIT_MM
    if mode in ("ends", "slot"):
        attempts = [(True, False), (True, True), (False, True)]
    elif plate_h <= plate_w:
        attempts = [(True, False), (False, True), (True, True)]
    else:
        attempts = [(False, True), (True, False), (True, True)]

    for grow_height, grow_width in attempts:
        base_w, base_h = plate_w, plate_h
        word = "taller" if grow_height and not grow_width else "wider" if grow_width else "bigger"

        def placed_at(grew: float):
            w = base_w + (grew if grow_width else 0.0)
            h = base_h + (grew if grow_height else 0.0)
            outer = _qr_outer_contour(w, h, shape, corner_mm)
            placed = _pocket_places(outer, forbidden, blocks, text_cx, text_cy, text_hw, text_hh)
            return None if placed is None else (w, h, outer, placed)

        if limit <= 0.0 or placed_at(limit) is None:
            continue
        lo, hi = 0.0, limit
        for _ in range(24):
            mid = 0.5 * (lo + hi)
            if placed_at(mid) is None:
                lo = mid
            else:
                hi = mid
        grown = placed_at(round(hi * 10.0 + 0.999) / 10.0)
        if grown is not None:
            w, h, outer, placed = grown
            return w, h, outer, placed, max(h - base_h, w - base_w), word
    return None


def _plate_recess_body(outer, holes, recesses, z0: float, z1: float, back_at_top: bool):
    """A plate body from z0 to z1 with recess cuts opened on its back face.

    Each recess is (contour, depth_mm) measured from the back face inwards, and the plate is built in
    bands between the depths, so a shallow recess and a deeper one on the same face both keep their floor.
    The back face is the top (z1) for a face-down nameplate and the bottom (z0) for a face-up one.
    """
    span = z1 - z0
    depths = sorted({0.0, span} | {min(max(float(d), 0.0), span) for _, d in recesses})
    body = None
    for a, b in zip(depths, depths[1:]):
        if b - a <= 1e-9:
            continue
        holes_here = list(holes) + [c for c, d in recesses if min(max(float(d), 0.0), span) >= b - 1e-9]
        if back_at_top:
            z_lo, z_hi = z1 - b, z1 - a
        else:
            z_lo, z_hi = z0 + a, z0 + b
        slab = _extrude_groups([(outer, holes_here)], z_lo, z_hi)
        body = slab if body is None else _join_meshes(body, slab)
    if body is None:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)
    return body


def _layout_content(spec: dict, font_path: str, margin_mm: float):
    """The name, boldened, with its icon: (text_groups, content_groups, icon_info, warnings, error)."""
    bolden_mm = _bolden_mm_from_spec(spec.get("bolden_mm"))
    text_groups, bbox, warnings, error = plateletters.layout(spec, font_path)
    if error:
        return [], [], None, warnings, error
    if not text_groups or bbox is None:
        return [], [], None, warnings, "None of these letters are in the lettering. Try plain letters or numbers."

    if bolden_mm > 0.0:
        boldened, applied_mm = _bolden_groups(text_groups, bolden_mm)
        if applied_mm > 0.0:
            recentered, new_bbox = _recenter_groups(boldened)
            if new_bbox is not None:
                text_groups, bbox = recentered, new_bbox

    txmin, txmax, tymin, tymax = bbox
    text_h = tymax - tymin

    # A built-in icon or an SVG logo stands beside the text, scaled to the letters and built in the text colour.
    content_groups = list(text_groups)
    icon_spec = spec.get("icon")
    icon_info = None
    if icon_spec is not None:
        if not isinstance(icon_spec, dict):
            return [], [], None, [], "Icon must be an object or null."
        icon_side = str(icon_spec.get("side") or "right").strip().lower()
        if icon_side not in _ICON_SIDES:
            return [], [], None, [], "Unknown icon side; use left, right, above, below or none."
        icon_scale = _icon_scale_from_spec(icon_spec.get("scale"))
        if icon_side != "none":
            try:
                icon_groups, icon_bbox = _place_icon(
                    _icon_groups_from_spec(icon_spec),
                    bbox,
                    text_h,
                    icon_side,
                    icon_scale,
                    max(1.0, _ICON_GAP_FACTOR * margin_mm),
                )
            except ValueError as exc:
                return [], [], None, [], str(exc)
            if icon_groups:
                content_groups = text_groups + icon_groups
                txmin = min(txmin, icon_bbox[0])
                txmax = max(txmax, icon_bbox[1])
                # The icon widens the block on one side only, so name and icon move together and the
                # whole content is centred at x = 0, which is where every hanging choice lays it out.
                tymin, tymax = min(tymin, icon_bbox[2]), max(tymax, icon_bbox[3])
                content_cx, content_cy = 0.5 * (txmin + txmax), 0.5 * (tymin + tymax)
                content_groups = _shift_groups(content_groups, -content_cx, -content_cy)
                text_groups = _shift_groups(text_groups, -content_cx, -content_cy)
                icon_kind = str(icon_spec.get("kind") or "").strip().lower()
                icon_info = {
                    "kind": icon_kind,
                    "side": icon_side,
                    "scale": icon_scale,
                    "size_mm": [round(icon_bbox[1] - icon_bbox[0], 4), round(icon_bbox[3] - icon_bbox[2], 4)],
                }
                if icon_kind == "builtin":
                    icon_info["name"] = str(icon_spec.get("name") or "").strip().lower()
    return text_groups, content_groups, icon_info, warnings, None


def build(spec: dict, font_path: str = DEFAULT_FONT) -> dict:
    """The nameplate, with cut-in letters and the outline behind the letters laid on the plate as built."""
    def fail(message):
        return {"ok": False, "error": message, "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    if not isinstance(spec, dict):
        return _build_plate(spec, font_path)
    letters, error = plateletters.normalize(spec)
    if not error:
        _back, error = plateback.normalize(spec)
    if error:
        return fail(error)
    outline, cut = letters.get("outline"), letters.get("cut_in")
    try:
        plate = dict(spec)
        text_mm = float(spec.get("text_mm") if spec.get("text_mm") is not None else 1.0)
        if cut:
            plate_mm = float(spec.get("plate_mm") if spec.get("plate_mm") is not None else 2.0)
            plate["plate_mm"] = plateletters.under_cut(plate_mm, text_mm)
            plate["edge"] = "square"
        if outline:
            plate["margin_mm"] = float(spec.get("margin_mm") if spec.get("margin_mm") is not None else 4.0) \
                + outline["w_mm"]
        res = _build_plate(plate, font_path)
        if res.get("ok"):
            if cut:
                res = plateletters.cut_in(res, plate_mm, text_mm)
            if outline:
                res = plateletters.add_outline(res, outline, text_mm)
    except ValueError as exc:
        return fail(str(exc))
    res.pop("layout", None)
    res.pop("backside", None)
    return res


def _build_plate(spec: dict, font_path: str = DEFAULT_FONT, _room=None) -> dict:
    """Build a two-colour nameplate from spec.

    Returns:
      {"ok": bool, "size_mm": [w, h, t], "plate_mm": float, "bodies": {"plate": (verts, tris), "text": (verts, tris)},
       "warnings": [str], ...}

    "plate_mm" is the plate thickness actually built: a pocket can thicken the plate past what the spec
    asked for, and everything measured from the top of the plate (the colour swap height) needs this one.

    With spec["face_down"] the whole nameplate is mirrored left-to-right and built face down: the
    letters sit at z 0..text_mm inlaid into the plate, which fills the rest of the plate outline at
    that height and closes over them at z text_mm..text_mm+plate_mm, so both colours share the bottom
    face and the letter face comes out level with the plate.

    _room is build()'s own: (side, width, height), the square to keep free around the name for a QR code the
    plate cannot carry otherwise, and the size of the plate without it.
    """
    if not isinstance(spec, dict):
        return {"ok": False, "error": "Spec must be an object.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    lines = spec.get("lines")
    if not isinstance(lines, list) or not lines:
        return {"ok": False, "error": "Text cannot be empty.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    has_any_text = any(isinstance(ln, dict) and str(ln.get("text") or "").strip() for ln in lines)
    if not has_any_text:
        return {"ok": False, "error": "Text cannot be empty.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    shape = str(spec.get("shape") or "rounded").strip().lower()
    if shape not in plateshape.SHAPES:
        return {"ok": False, "error": f"Unknown plate shape '{shape}'.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    plate_mm = float(spec.get("plate_mm") if spec.get("plate_mm") is not None else 2.0)
    text_mm = float(spec.get("text_mm") if spec.get("text_mm") is not None else 1.0)
    margin_mm = float(spec.get("margin_mm") if spec.get("margin_mm") is not None else 4.0)
    corner_mm = float(spec.get("corner_mm") if spec.get("corner_mm") is not None else 3.0)
    if plate_mm <= 0 or text_mm <= 0 or margin_mm < 0 or corner_mm < 0:
        return {"ok": False, "error": "Plate and text dimensions must be positive.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    bolden_mm = _bolden_mm_from_spec(spec.get("bolden_mm"))
    nozzle_mm = _nozzle_mm_from_spec(spec.get("nozzle_mm")) or _DEFAULT_NOZZLE_MM
    face_down = bool(spec.get("face_down"))

    qr_text, qr_error = _qr_text_from_spec(spec.get("qr"))
    if qr_error is not None:
        return {"ok": False, "error": qr_error, "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    pocket_ids, pocket_error = _pocket_ids_from_spec(spec.get("pockets"))
    if pocket_error is not None:
        return {"ok": False, "error": pocket_error, "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    hole_spec = spec.get("hole")
    hole_d = 0.0
    hole_wall = 0.0
    if hole_spec is not None:
        if not isinstance(hole_spec, dict):
            return {"ok": False, "error": "Hole spec must be an object or null.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}
        hole_d = float(hole_spec.get("d_mm") or 0.0)
        hole_wall = float(hole_spec.get("wall_mm") or 0.0)
        if hole_d <= 0 or hole_wall <= 0:
            return {"ok": False, "error": "Hole diameter and wall thickness must be positive.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}

    fixing = str(spec.get("fixing") or "").strip().lower()
    if not fixing:
        fixing = "keyring" if hole_d > 0 else "none"
    if fixing not in _FIXINGS:
        return {"ok": False, "error": "Unknown hanging choice; use none, keyring, screws or slot.", "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": []}
    if fixing == "keyring" and hole_d <= 0:
        hole_d, hole_wall = _KEYRING_HOLE_D_MM, _KEYRING_HOLE_WALL_MM

    if plateshape.wanted(spec):
        return plateshape.build(spec, font_path, plate_mm, text_mm, margin_mm, corner_mm, nozzle_mm, qr_text, pocket_ids)

    text_groups, content_groups, icon_info, warnings, error = _layout_content(spec, font_path, margin_mm)
    if error:
        return {"ok": False, "error": error, "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": warnings}
    xs = [x for o, _ in content_groups for x, _y in o]
    ys = [y for o, _ in content_groups for _x, y in o]
    txmin, txmax, tymin, tymax = min(xs), max(xs), min(ys), max(ys)
    text_w, text_h = txmax - txmin, tymax - tymin

    # A QR code bigger than the name gets its room here, so the holes and the slot are laid out around it too.
    if _room is not None:
        half = 0.5 * _room[0]
        cx, cy = 0.5 * (txmin + txmax), 0.5 * (tymin + tymax)
        txmin, txmax = min(txmin, cx - half), max(txmax, cx + half)
        tymin, tymax = min(tymin, cy - half), max(tymax, cy + half)
        text_w, text_h = max(text_w, txmax - txmin), max(text_h, tymax - tymin)

    # Compute plate size, text offset, and the chosen hanging (keyring hole, screw holes, lanyard slot)
    plate_holes = []
    text_dx = 0.0
    text_dy = 0.0

    if fixing == "keyring":
        flat_tol = 0.05
        r_hole = hole_d * 0.5
        # Include 2 * flat_tol so chord error from flattening the plate outline
        # and the circular hole never pulls the built wall below hole_wall.
        req_d = r_hole + hole_wall + 2.0 * flat_tol
        hole_gap = max(margin_mm, hole_wall)
        # Base height must fit both text + margins and hole + 2*(wall + chord buffer)
        plate_h = max(text_h + 2.0 * margin_mm, 2.0 * req_d)
        # Base width: req_d (left wall + r_hole) + r_hole + hole_gap + text_w + margin_mm
        plate_w = req_d + r_hole + hole_gap + text_w + margin_mm
        # Position hole near left edge, text to its right
        hole_x = -plate_w * 0.5 + req_d
        text_left_target = hole_x + r_hole + hole_gap
        text_dx = text_left_target - txmin

        if shape == "rounded":
            # Ensure rounded corners keep at least hole_wall around the built hole polygon
            plate_outer = _rounded_rect_contour(plate_w, plate_h, corner_mm, flat_tol=flat_tol)
            for _ in range(8):
                min_d = _min_dist_to_contour(hole_x, 0.0, plate_outer)
                if min_d >= r_hole + hole_wall:
                    break
                extra = (req_d - min_d) + flat_tol
                plate_h += 2.0 * extra
                plate_outer = _rounded_rect_contour(plate_w, plate_h, corner_mm, flat_tol=flat_tol)
        else:
            # Oval: ensure both the hole keeps >= hole_wall in every direction AND text fits inside oval
            # Analytical condition for a circle of radius req_d internally tangent at (-a, 0):
            # ellipse curvature radius at (-a, 0) is b^2 / a >= req_d.
            a = plate_w * 0.5
            b = plate_h * 0.5
            for _ in range(12):
                hole_x = -a + req_d
                avail_left = hole_x + r_hole + hole_gap
                # Center text in [avail_left, a - margin_mm] so it sits in the wide middle of the oval
                avail_right = max(avail_left + text_w, a - margin_mm)
                target_cx = 0.5 * (avail_left + avail_right)
                text_dx = max(avail_left - txmin, target_cx)
                if b * b / max(a, 1e-6) < req_d:
                    b = math.sqrt(req_d * a)
                ea = max(a - margin_mm, 0.5)
                eb = max(b - margin_mm, 0.5)
                max_u = 0.0
                for o, _ in content_groups:
                    for x, y in o:
                        sx = x + text_dx
                        u = math.hypot(sx / ea, y / eb)
                        if u > max_u:
                            max_u = u
                if max_u > 1.001:
                    scale_up = math.sqrt(max_u)  # gentle step so text recenters cleanly
                    a = max(a, ea * scale_up + margin_mm)
                    b = max(b, eb * scale_up + margin_mm)
                else:
                    break
            plate_w, plate_h = 2.0 * a, 2.0 * b
            hole_x = -a + req_d
            avail_left = hole_x + r_hole + hole_gap
            avail_right = max(avail_left + text_w, a - margin_mm)
            text_dx = max(avail_left - txmin, 0.5 * (avail_left + avail_right))
            plate_outer = _oval_contour(plate_w, plate_h, flat_tol=flat_tol)
            # Final discrete polygon wall check
            for _ in range(8):
                min_d = _min_dist_to_contour(hole_x, 0.0, plate_outer)
                if min_d >= r_hole + hole_wall:
                    break
                grow = (req_d - min_d) + flat_tol
                plate_h += 2.0 * grow
                plate_w += 2.0 * grow
                hole_x = -plate_w * 0.5 + req_d + grow
                avail_left = hole_x + r_hole + hole_gap
                avail_right = max(avail_left + text_w, plate_w * 0.5 - margin_mm)
                text_dx = max(avail_left - txmin, 0.5 * (avail_left + avail_right))
                plate_outer = _oval_contour(plate_w, plate_h, flat_tol=flat_tol)

        plate_holes.append(_circle_hole_contour(hole_x, 0.0, r_hole, flat_tol=flat_tol))
    elif fixing == "screws":
        # Two through-holes, one at each end and centered in height (a #6 or M3.5 screw into a door or a desk).
        flat_tol = 0.05
        r_hole = _SCREW_HOLE_D_MM * 0.5
        hole_wall = _SCREW_WALL_MM
        req_d = r_hole + hole_wall + 2.0 * flat_tol
        hole_gap = max(margin_mm, hole_wall)
        plate_h = max(text_h + 2.0 * margin_mm, 2.0 * req_d)
        # Both ends: req_d (edge wall + hole center) + r_hole, then the gap to the text
        plate_w = text_w + 2.0 * (req_d + r_hole + hole_gap)

        if shape == "rounded":
            plate_outer = _rounded_rect_contour(plate_w, plate_h, corner_mm, flat_tol=flat_tol)
            for _ in range(8):
                edge_x = plate_w * 0.5 - req_d
                min_d = min(_min_dist_to_contour(hx, 0.0, plate_outer) for hx in (-edge_x, edge_x))
                if min_d >= r_hole + hole_wall:
                    break
                extra = (req_d - min_d) + flat_tol
                plate_h += 2.0 * extra
                plate_outer = _rounded_rect_contour(plate_w, plate_h, corner_mm, flat_tol=flat_tol)
        else:
            # Oval: the curvature radius at the extremes (b^2 / a) must hold a circle of radius req_d,
            # and the text must still sit inside the ellipse with margin_mm.
            a = plate_w * 0.5
            b = plate_h * 0.5
            for _ in range(12):
                if b * b / max(a, 1e-6) < req_d:
                    b = math.sqrt(req_d * a)
                ea = max(a - margin_mm, 0.5)
                eb = max(b - margin_mm, 0.5)
                max_u = 0.0
                for o, _ in content_groups:
                    for x, y in o:
                        u = math.hypot(x / ea, y / eb)
                        if u > max_u:
                            max_u = u
                if max_u > 1.001:
                    scale_up = math.sqrt(max_u)
                    a = max(a, ea * scale_up + margin_mm)
                    b = max(b, eb * scale_up + margin_mm)
                else:
                    break
            plate_w, plate_h = 2.0 * a, 2.0 * b
            plate_outer = _oval_contour(plate_w, plate_h, flat_tol=flat_tol)
            for _ in range(8):
                edge_x = plate_w * 0.5 - req_d
                min_d = min(_min_dist_to_contour(hx, 0.0, plate_outer) for hx in (-edge_x, edge_x))
                if min_d >= r_hole + hole_wall:
                    break
                grow = (req_d - min_d) + flat_tol
                plate_w += 2.0 * grow
                plate_h += 2.0 * grow
                plate_outer = _oval_contour(plate_w, plate_h, flat_tol=flat_tol)

        end_x = plate_w * 0.5 - req_d
        plate_holes = [
            _circle_hole_contour(hx, 0.0, r_hole, flat_tol=flat_tol) for hx in (-end_x, end_x)
        ]
    elif fixing == "slot":
        # One rounded slot (14 x 4 mm) centered above the text for a lanyard; the plate grows taller.
        flat_tol = 0.05
        half_slot_w = _SLOT_W_MM * 0.5
        slot_wall = max(margin_mm, _SLOT_WALL_MM)

        def slot_layout(wall: float, swell: float = 1.0):
            top = text_h * 0.5 + wall + _SLOT_H_MM + wall
            bottom = -(text_h * 0.5 + margin_mm)
            w = max(text_w + 2.0 * margin_mm, _SLOT_W_MM + 2.0 * wall) * swell
            h = (top - bottom) * swell
            dy = -0.5 * (top + bottom)
            cy = text_h * 0.5 + wall + _SLOT_H_MM * 0.5 + dy
            outer = (_rounded_rect_contour(w, h, corner_mm, flat_tol=flat_tol) if shape == "rounded"
                     else _oval_contour(w, h, flat_tol=flat_tol))
            slot = _slot_hole_contour(0.0, cy, _SLOT_W_MM, _SLOT_H_MM, flat_tol=flat_tol)
            return w, h, dy, outer, slot

        def slot_fits():
            if not (min(_min_dist_to_contour(px, py, plate_outer) for px, py in slot) >= slot_wall
                    and all(_point_in_polygon(px, py, plate_outer) for px, py in slot)):
                return False
            if shape != "oval":
                return True
            ea = max(plate_w * 0.5 - margin_mm, 0.5)
            eb = max(plate_h * 0.5 - margin_mm, 0.5)
            return all(math.hypot(x / ea, (y + text_dy) / eb) <= 1.001 for o, _ in content_groups for x, y in o)

        first_wall = slot_wall
        plate_w, plate_h, text_dy, plate_outer, slot = slot_layout(slot_wall)
        for _ in range(8):
            if slot_fits():
                break
            slot_wall += _SLOT_WALL_MM * 0.5
            plate_w, plate_h, text_dy, plate_outer, slot = slot_layout(slot_wall)
        if shape == "oval" and not slot_fits():
            # A long name: a taller oval is no wider where the letters' corners are, so it grows both ways.
            slot_wall, swell = first_wall, 1.0
            plate_w, plate_h, text_dy, plate_outer, slot = slot_layout(slot_wall)
            for _ in range(60):
                if slot_fits():
                    break
                swell *= 1.03
                plate_w, plate_h, text_dy, plate_outer, slot = slot_layout(slot_wall, swell)

        plate_holes = [slot]
    else:
        plate_w = text_w + 2.0 * margin_mm
        plate_h = text_h + 2.0 * margin_mm
        if shape == "rounded":
            plate_outer = _rounded_rect_contour(plate_w, plate_h, corner_mm)
        else:
            # Expand oval minimally so text corners sit comfortably inside with margin_mm
            a = plate_w * 0.5
            b = plate_h * 0.5
            ea = max(a - margin_mm, 0.5)
            eb = max(b - margin_mm, 0.5)
            max_u = 0.0
            for o, _ in content_groups:
                for x, y in o:
                    u = math.hypot(x / ea, y / eb)
                    if u > max_u:
                        max_u = u
            if max_u > 1.0:
                a = ea * max_u + margin_mm
                b = eb * max_u + margin_mm
            plate_w, plate_h = 2.0 * a, 2.0 * b
            plate_outer = _oval_contour(plate_w, plate_h)

    content_groups = _shift_groups(content_groups, text_dx, text_dy)
    text_groups = _shift_groups(text_groups, text_dx, text_dy)

    stroke_info = _stroke_fields(text_groups, nozzle_mm)
    if stroke_info["thin_strokes"]:
        warnings.append(_thin_stroke_warning(stroke_info["stroke_mm"], nozzle_mm))

    # An optional text or link goes into the back of the plate as a shallow recessed QR code.
    qr_info = None
    qr_grid = None
    code_square = None
    light_groups = None
    if qr_text is not None:
        if plate_mm <= _QR_DEPTH_MM:
            return {"ok": False, "error": _QR_THIN_ERROR, "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": warnings}
        try:
            qr_grid, qr_version = _qr_encode(qr_text)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": warnings}
        built_holes = [_mirror_contour_x(h) for h in plate_holes] if face_down else plate_holes
        placed = _qr_fit(plate_w, plate_h, plate_outer, built_holes, len(qr_grid))
        if placed is None:
            grown = _qr_grown_to_fit(
                plate_w, plate_h, shape, corner_mm, built_holes, len(qr_grid),
                mode="ends" if fixing in ("keyring", "screws") else "slot" if fixing == "slot" else "plain",
            )
            if grown is None:
                # Growing the finished outline is not enough: lay the plate out again around the code itself, a
                # little roomier each time, because an oval or a hole takes some of it.
                side = (len(qr_grid) + 2 * _QR_QUIET_MODULES) * _QR_MIN_MODULE_MM + 2.0 * _QR_EDGE_CLEAR_MM
                room = side if _room is None else _room[0] * 1.08
                if room > side * _QR_ROOM_MAX:
                    return {"ok": False, "error": _QR_ROOM_ERROR, "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": warnings}
                return _build_plate(spec, font_path, _room=(room, *(_room[1:] if _room else (plate_w, plate_h))))
            plate_w, plate_h, plate_outer, placed, grew_mm, grew_word = grown
            if _room is None:
                warnings.append(f"The plate is {grew_mm:.0f} mm {grew_word} so the QR code fits on the back.")
        if _room is not None:
            wider, taller = plate_w - _room[1], plate_h - _room[2]
            grew_word = "bigger" if min(wider, taller) >= 0.5 else "wider" if wider > taller else "taller"
            warnings.append(f"The plate is {max(wider, taller):.0f} mm {grew_word} so the QR code fits on the back.")
        qr_cx, qr_cy, qr_half, qr_module = placed
        code_square = _qr_rect_contour(qr_cx - qr_half, qr_cy - qr_half, qr_cx + qr_half, qr_cy + qr_half, True)
        light_groups = _qr_light_groups(qr_grid, qr_cx, qr_cy, qr_half, not face_down)
        qr_info = {
            "version": qr_version,
            "chars": len(qr_text),
            "side_mm": round(2.0 * qr_half, 4),
            "module_mm": round(qr_module, 4),
            "depth_mm": _QR_DEPTH_MM,
            "center_mm": [round(qr_cx, 4), round(qr_cy, 4)],
        }

    # Magnet and NFC pockets cut open on the back of the plate, clear of the name, the holes and the code.
    pocket_blocks = [_pocket_block(pid) for pid in pocket_ids]
    pocket_info = None
    pocket_cuts = []
    if pocket_blocks:
        built_holes = [_mirror_contour_x(h) for h in plate_holes] if face_down else plate_holes
        laid_groups = _mirror_groups_x(content_groups) if face_down else content_groups
        laid_x = [p[0] for outer, holes in laid_groups for p in itertools.chain(outer, *holes)]
        laid_y = [p[1] for outer, holes in laid_groups for p in itertools.chain(outer, *holes)]
        x_lo, x_hi, y_lo, y_hi = min(laid_x), max(laid_x), min(laid_y), max(laid_y)
        text_cx, text_cy = 0.5 * (x_lo + x_hi), 0.5 * (y_lo + y_hi)
        text_hw, text_hh = 0.5 * (x_hi - x_lo), 0.5 * (y_hi - y_lo)

        forbidden = [_rect_grown(_qr_hole_bounds(h), _POCKET_HOLE_CLEAR_MM) for h in built_holes]
        forbidden.append(_rect_grown((x_lo, y_lo, x_hi, y_hi), _POCKET_TEXT_CLEAR_MM))
        if qr_info is not None:
            forbidden.append(_rect_grown(
                (qr_cx - qr_half, qr_cy - qr_half, qr_cx + qr_half, qr_cy + qr_half), _POCKET_QR_CLEAR_MM))

        placed = _pocket_places(plate_outer, forbidden, pocket_blocks, text_cx, text_cy, text_hw, text_hh)
        if placed is None:
            if qr_info is not None:       # beside the name and the code together, whichever sticks out further
                x_lo, x_hi = min(x_lo, qr_cx - qr_half), max(x_hi, qr_cx + qr_half)
                y_lo, y_hi = min(y_lo, qr_cy - qr_half), max(y_hi, qr_cy + qr_half)
                text_cx, text_cy = 0.5 * (x_lo + x_hi), 0.5 * (y_lo + y_hi)
                text_hw, text_hh = 0.5 * (x_hi - x_lo), 0.5 * (y_hi - y_lo)
            grown = _pocket_grown_to_fit(
                plate_w, plate_h, shape, corner_mm, forbidden, pocket_blocks,
                "ends" if fixing in ("keyring", "screws") else "slot" if fixing == "slot" else "plain",
                text_cx, text_cy, text_hw, text_hh,
            )
            if grown is None:
                return {"ok": False, "error": _POCKET_ROOM_ERROR, "size_mm": [0.0, 0.0, 0.0], "bodies": {},
                        "warnings": warnings}
            plate_w, plate_h, plate_outer, placed, grew_mm, grew_word = grown
            warnings.append(f"The plate is {grew_mm:.0f} mm {grew_word} so the pockets fit on the back.")

        deepest = max(block["depth_mm"] for block, _, _ in placed)
        floor_mm = _pocket_min_floor_mm(nozzle_mm)
        if plate_mm < deepest + floor_mm:
            plate_mm = math.ceil((deepest + floor_mm) * 10.0) / 10.0
            warnings.append(
                f"The plate is {plate_mm:.1f} mm thick so the pockets keep their {plate_mm - deepest:.1f} mm floor."
            )

        pocket_info = []
        for block, zone, centers in placed:
            open_w, open_h = block["open_mm"]
            for cx, cy in centers:
                pocket_cuts.append(
                    (_pocket_contour(cx, cy, open_w, open_h, block["shape"]), block["depth_mm"])
                )
            pocket_info.append({
                "preset": block["preset"],
                "label": block["label"],
                "item_mm": block["item_mm"],
                "open_mm": [round(open_w, 4), round(open_h, 4)],
                "depth_mm": block["depth_mm"],
                "count": len(centers),
                "where": zone,
                "centers_mm": [[round(cx, 4), round(cy, 4)] for cx, cy in centers],
            })

    back, back_groups = plateback.normalize(spec)[0].get("back"), []
    if back:
        taken = [_mirror_contour_x(h) for h in plate_holes] if face_down else list(plate_holes)
        taken += ([code_square] if qr_info is not None else []) + [c for c, _ in pocket_cuts]
        try:
            back_groups = plateback.place(back, DEFAULT_FONT, _mirror_contour_x(plate_outer) if face_down else plate_outer,
                                          taken, plate_mm, face_down, warnings)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "size_mm": [0.0, 0.0, 0.0], "bodies": {}, "warnings": warnings}

    total_t = plate_mm + text_mm

    # Recess cuts on the back face of the plate: the code area and any magnet or NFC pockets.
    recesses = ([(code_square, _QR_DEPTH_MM)] if qr_info is not None else []) + pocket_cuts + plateback.cuts(back_groups)

    # Extrude plate and text. Face down mirrors the whole layout and inlays the letters into the
    # bottom of the plate, so both colours share the bottom face and sit on the bed together.
    if face_down:
        raised_groups = _mirror_groups_x(content_groups)
        text_verts, text_tris = _extrude_groups(raised_groups, 0.0, text_mm)
        first_layer = _extrude_groups(_inlay_groups(plate_outer, plate_holes, raised_groups), 0.0, text_mm)
        plate_band = [(_mirror_contour_x(plate_outer), [_mirror_contour_x(h) for h in plate_holes])]
        # The back of a face-down plate is its top face, so the cuts open down from total_t.
        body = _plate_recess_body(plate_band[0][0], plate_band[0][1], recesses, text_mm, total_t, True)
        plate_verts, plate_tris = _join_meshes(first_layer, body)
        if qr_info is not None:
            plate_verts, plate_tris = _join_meshes(
                (plate_verts, plate_tris),
                _extrude_groups(light_groups, total_t - _QR_DEPTH_MM, total_t),
            )
    else:
        # The back of a face-up plate is its bottom face, so the cuts open up from z = 0.
        plate_verts, plate_tris = _plate_recess_body(plate_outer, plate_holes, recesses, 0.0, plate_mm, False)
        text_verts, text_tris = _extrude_groups(content_groups, plate_mm, total_t)
        if qr_info is not None:
            plate_verts, plate_tris = _join_meshes(
                (plate_verts, plate_tris),
                _extrude_groups(light_groups, 0.0, _QR_DEPTH_MM),
            )

    if back_groups:
        z = (total_t - plateback.DEPTH_MM, total_t) if face_down else (0.0, plateback.DEPTH_MM)
        (plate_verts, plate_tris), (text_verts, text_tris) = plateback.meshes(
            (plate_verts, plate_tris), (text_verts, text_tris), back_groups, back["style"], *z)
        if back["style"] == "flush":
            warnings.append("Flush text on the back is in the letter colour. That takes two heads.")

    if len(plate_tris) == 0 or len(text_tris) == 0:
        return {
            "ok": False,
            "error": "Failed to generate printable geometry.",
            "size_mm": [0.0, 0.0, 0.0],
            "bodies": {},
            "warnings": warnings,
        }

    overlay = None
    if qr_info is not None:
        colours = spec.get("colours") if isinstance(spec.get("colours"), dict) else {}
        paint, rects = _qr_preview_rects(
            qr_grid, qr_cx, qr_cy, qr_half, not face_down,
            total_t + 0.02 if face_down else -0.02,
            _normalize_colour(colours.get("plate"), _DEFAULT_COLOURS["plate"]),
        )
        overlay = {"colour": paint, "rects": rects, "up": face_down}
    if back_groups and back["style"] == "cut":
        colours = spec.get("colours") if isinstance(spec.get("colours"), dict) else {}
        overlay = plateback.preview(overlay, back_groups,
                                    _normalize_colour(colours.get("plate"), _DEFAULT_COLOURS["plate"]),
                                    total_t + 0.02 if face_down else -0.02, face_down)

    return {
        "ok": True,
        "overlay": overlay,
        "size_mm": [round(float(plate_w), 4), round(float(plate_h), 4), round(float(total_t), 4)],
        "plate_mm": round(float(plate_mm), 4),
        "bodies": {
            "plate": (plate_verts, plate_tris),
            "text": (text_verts, text_tris),
        },
        "layout": (plate_outer, plate_holes, content_groups),
        # what is cut into the back, what stands in the cuts again (with its depth), and flush letters there
        "backside": (recesses,
                     ([(g, _QR_DEPTH_MM) for g in light_groups] if qr_info is not None else [])
                     + [((list(reversed(h)), []), None) for _, hs in back_groups for h in hs],
                     back_groups if back_groups and back["style"] == "flush" else []),
        "warnings": warnings,
        "stroke_mm": stroke_info["stroke_mm"],
        "nozzle_mm": stroke_info["nozzle_mm"],
        "thin_strokes": stroke_info["thin_strokes"],
        "bolden_mm": round(bolden_mm, 4),
        "face_down": face_down,
        "icon": icon_info,
        "qr": qr_info,
        "pockets": pocket_info,
    }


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
    v_lines = [f'          <vertex x="{v[0]:.4f}" y="{v[1]:.4f}" z="{v[2]:.4f}" />' for v in verts]
    t_lines = [f'          <triangle v1="{int(t[0])}" v2="{int(t[1])}" v3="{int(t[2])}" />' for t in tris]
    return (
        "      <mesh>\n"
        "        <vertices>\n"
        + "\n".join(v_lines)
        + "\n        </vertices>\n"
        "        <triangles>\n"
        + "\n".join(t_lines)
        + "\n        </triangles>\n"
        "      </mesh>"
    )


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


def write_3mf(spec: dict, path: str, font_path: str = DEFAULT_FONT) -> dict:
    """Build nameplate from spec and write a core-spec two-object 3MF to path.

    When spec['colour_change'] is true (the default), also writes Orca-family
    Metadata/custom_gcode_per_layer.xml so the swap happens before the first layer above the built plate.
    Face-down nameplates (spec['face_down']) get no such pause: both colours are printed in the first layers.
    Returns the same dict as build(spec) without the 'bodies' key.
    """
    res = build(spec, font_path=font_path)
    out = {k: v for k, v in res.items() if k != "bodies"}
    if not res.get("ok"):
        return out

    colours = spec.get("colours") if isinstance(spec.get("colours"), dict) else {}
    plate_col = _normalize_colour(colours.get("plate"), _DEFAULT_COLOURS["plate"])
    text_col = _normalize_colour(colours.get("text"), _DEFAULT_COLOURS["text"])
    # The thickness actually built: a pocket thickens the plate, and the swap must sit above its real top.
    plate_mm = float(res["plate_mm"]) if res.get("plate_mm") is not None else 2.0
    raw_cc = spec.get("colour_change")
    colour_change = True if raw_cc is None else bool(raw_cc)
    if res.get("face_down") or spec.get("cut_in"):
        # Both colours land in the first layers, so there is no mid-print swap to ask for.
        colour_change = False

    plate_verts, plate_tris = res["bodies"]["plate"]
    text_verts, text_tris = res["bodies"]["text"]
    behind = res["bodies"].get("outline")
    behind_col = spec["outline"]["colour"] if behind else None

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
            swaps = [(plate_mm + 0.01, behind_col), (res["outline_top_mm"] + 0.01, text_col)] if behind \
                else [(plate_mm + 0.01, text_col)]
            zf.writestr("Metadata/custom_gcode_per_layer.xml", _custom_gcode_per_layer_xml(swaps))

    return out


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


def _default_printer_nozzle_mm() -> float:
    """Nozzle diameter of the app's default printer profile, for specs that do not say."""
    try:
        bed_info, err = _resolve_printer_bed(None)
    except Exception:
        return _DEFAULT_NOZZLE_MM
    if err is not None or not bed_info:
        return _DEFAULT_NOZZLE_MM
    return _nozzle_mm_from_spec(bed_info.get("nozzle_mm")) or _DEFAULT_NOZZLE_MM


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
    for name in ("paw", "bone", "fish", "cat", "dog", "heart", "star", "crown", "bow", "moon", "lightning",
                 "home", "smile", "trophy", "wrench", "gear"):
        groups = plateicons.groups(name) if name in plateicons.SHAPES else ICONS.get(name)
        if not groups:
            continue
        out.append({
            "name": name,
            "label": _ICON_LABELS.get(name, name.title()),
            "svg": _icon_preview_svg(groups),
        })
    return 200, {"icons": out}


def parse_batch_names(raw_names) -> tuple[list[list[str]] | None, str | None]:
    """Parse pasted text, CSV text, or a list of rows into [[line1, ...], ...] (1..3 lines per row)."""
    rows = []
    if isinstance(raw_names, str):
        text = raw_names.lstrip("\ufeff")
        try:
            reader = csv.reader(io.StringIO(text, newline=""))
            raw_rows = list(reader)
        except csv.Error as e:
            return None, f"Could not read names list: {e}"
        for raw_row in raw_rows:
            cells = [c.strip() for c in raw_row]
            while cells and not cells[-1]:
                cells.pop()
            if not cells or not any(cells):
                continue
            if len(cells) > 3:
                return None, "Each name can have at most 3 lines."
            if sum(len(c) for c in cells) > 200:
                return None, "A name row is too long (at most 200 characters)."
            rows.append(cells)
    elif isinstance(raw_names, list):
        for entry in raw_names:
            if isinstance(entry, str):
                s = entry.strip()
                if not s:
                    continue
                if len(s) > 200:
                    return None, "A name row is too long (at most 200 characters)."
                rows.append([s])
            elif isinstance(entry, (list, tuple)):
                cells = []
                for c in entry:
                    if c is None:
                        cells.append("")
                    elif isinstance(c, str):
                        cells.append(c.strip())
                    else:
                        return None, "Each line in a name row must be text."
                while cells and not cells[-1]:
                    cells.pop()
                if not cells or not any(cells):
                    continue
                if len(cells) > 3:
                    return None, "Each name can have at most 3 lines."
                if sum(len(c) for c in cells) > 200:
                    return None, "A name row is too long (at most 200 characters)."
                rows.append(cells)
            else:
                return None, "Each name entry must be text or a list of lines."
    else:
        return None, "Names must be pasted text, CSV text, or a list of rows."

    if not rows:
        return None, "Add at least one name."
    if len(rows) > _MAX_BATCH_NAMES:
        return None, f"Too many names (at most {_MAX_BATCH_NAMES} per batch)."
    return rows, None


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


def write_batch_3mf(batch_spec: dict, path: str, font_path: str = DEFAULT_FONT) -> dict:
    """Build a batch of nameplates nested onto printer plates and write one Orca-family multi-plate 3MF."""
    rows = batch_spec["names"]
    line_sizes = batch_spec["line_sizes"]
    bed_mm = batch_spec["bed_mm"]
    bed_origin = batch_spec["bed_origin"]
    built_plate_mm = float(batch_spec["plate_mm"])  # build() thickens the plate when a pocket needs the room
    colours = batch_spec["colours"]
    plate_col = colours["plate"]
    text_col = colours["text"]
    colour_change = bool(batch_spec["colour_change"])
    face_down = bool(batch_spec.get("face_down"))
    if face_down or batch_spec.get("cut_in"):
        colour_change = False
    behind_col = (batch_spec.get("outline") or {}).get("colour")
    outline_top = 0.0
    bolden_mm = _bolden_mm_from_spec(batch_spec.get("bolden_mm"))
    nozzle_mm = _nozzle_mm_from_spec(batch_spec.get("nozzle_mm")) or _DEFAULT_NOZZLE_MM

    built_items = []
    warnings = []
    seen_warnings = set()
    thin_count = 0
    thinnest = None
    pocket_layout = None

    if not batch_spec.get("bed_known", True):
        w_msg = f"No printer bed size found in profiles; using {bed_mm[0]:g} × {bed_mm[1]:g} mm."
        warnings.append(w_msg)
        seen_warnings.add(w_msg)

    name_counts = {}
    for idx, row in enumerate(rows):
        row_lines = []
        for col_i, cell in enumerate(row):
            if not cell:
                continue
            sz = line_sizes[col_i] if col_i < len(line_sizes) else line_sizes[-1]
            row_lines.append({"text": cell, "size_mm": sz})
        label = next((c for c in row if c), f"Nameplate {idx + 1}")
        single_spec = {
            "lines": row_lines,
            "shape": batch_spec["shape"],
            "plate_mm": batch_spec["plate_mm"],
            "text_mm": batch_spec["text_mm"],
            "margin_mm": batch_spec["margin_mm"],
            "corner_mm": batch_spec["corner_mm"],
            "bolden_mm": bolden_mm,
            "nozzle_mm": nozzle_mm,
            "hole": batch_spec["hole"],
            "fixing": batch_spec.get("fixing") or ("keyring" if batch_spec["hole"] else "none"),
            "colour_change": colour_change,
            "face_down": face_down,
            "colours": colours,
            "icon": batch_spec.get("icon"),
            "qr": batch_spec.get("qr"),
            "pockets": batch_spec.get("pockets"),
            **{k: batch_spec[k] for k in ("size", "ring", "border", "edge", "font", "spacing_mm", "first_scale",
                                          "curve", "outline", "cut_in", "back") if k in batch_spec},
        }
        own_back = batch_spec.get("backs") and batch_spec["backs"][idx]
        if own_back:
            single_spec["back"] = own_back
        res = build(single_spec, font_path=font_path)
        if res.get("plate_mm") is not None:
            built_plate_mm = max(built_plate_mm, float(res["plate_mm"]))
        if pocket_layout is None and res.get("pockets"):
            pocket_layout = res["pockets"]
        s = res.get("stroke_mm")
        if s is not None and (thinnest is None or s < thinnest):
            thinnest = s
        if res.get("thin_strokes"):
            thin_count += 1
        for w in res.get("warnings") or []:
            if w.startswith(_THIN_STROKE_PREFIX):
                continue
            if w not in seen_warnings:
                seen_warnings.add(w)
                warnings.append(w)
        if not res.get("ok"):
            return {
                "ok": False,
                "error": f"Row {idx + 1} ('{label}'): {res.get('error') or 'Could not build nameplate.'}",
                "plates": 0,
                "count": 0,
                "warnings": warnings,
            }

        cnt = name_counts.get(label, 0) + 1
        name_counts[label] = cnt
        obj_name = label if cnt == 1 else f"{label} ({cnt})"

        pv, pt = res["bodies"]["plate"]
        tv, tt = res["bodies"]["text"]
        # Use exact vertex extents so placement matches built geometry cleanly
        w_mm = float(pv[:, 0].max() - pv[:, 0].min())
        h_mm = float(pv[:, 1].max() - pv[:, 1].min())
        outline_top = max(outline_top, float(res.get("outline_top_mm") or 0.0))
        built_items.append({
            "index": idx,
            "label": label,
            "obj_name": obj_name,
            "w": w_mm,
            "h": h_mm,
            "plate_body": (pv, pt),
            "text_body": (tv, tt),
            "outline_body": res["bodies"].get("outline"),
            "overlay": res.get("overlay"),
        })

    if thin_count:
        thinnest_txt = f" (the thinnest is {thinnest:.2f} mm)" if thinnest is not None else ""
        warnings.append(
            f"{_THIN_STROKE_PREFIX} {thin_count} of {len(rows)} nameplates have letter strokes thinner than a "
            f"{nozzle_mm:.2f} mm nozzle prints cleanly{thinnest_txt}. Use larger text or raise Letter boldness."
        )

    plates, nest_err = _nest_items(
        built_items,
        (bed_mm[0], bed_mm[1]),
        (bed_origin[0], bed_origin[1]),
        gap_mm=_BATCH_GAP_MM,
        edge_margin_mm=_BATCH_EDGE_MARGIN_MM,
    )
    if nest_err is not None:
        return {"ok": False, "error": nest_err, "plates": 0, "count": 0, "warnings": warnings}

    # Assemble 3D/3dmodel.model and Metadata/model_settings.config
    obj_xml_parts = []
    build_items = []
    ms_objects = []
    ms_plates = []

    bx0, by0 = float(bed_origin[0]), float(bed_origin[1])
    bw, bd = float(bed_mm[0]), float(bed_mm[1])
    plate_count = len(plates)

    next_id = 2
    identify_id = 1
    overlay = None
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
            ov = it["overlay"]
            if ov:
                if overlay is None:
                    overlay = {"colour": ov["colour"], "rects": [], "up": ov["up"]}
                for x0, y0, x1, y1, z in ov["rects"]:
                    if rotated:
                        x0, y0, x1, y1 = -y1, x0, -y0, x1
                    overlay["rects"].append([x0 + wx, y0 + wy, x1 + wx, y1 + wy, z])
            esc_name = _xml_escape(it["obj_name"], {'"': "&quot;", "'": "&apos;"})

            obj_xml_parts.append(
                f'    <object id="{plate_part_id}" type="model" name="Plate" pid="1" pindex="0">\n'
                + _mesh_xml(pv, pt)
                + "\n    </object>"
            )
            obj_xml_parts.append(
                f'    <object id="{text_part_id}" type="model" name="Text" pid="1" pindex="1">\n'
                + _mesh_xml(tv, tt)
                + "\n    </object>"
            )
            if behind:
                obj_xml_parts.append(
                    f'    <object id="{behind_id}" type="model" name="Outline" pid="1" pindex="2">\n'
                    + _mesh_xml(*behind)
                    + "\n    </object>"
                )
            obj_xml_parts.append(
                f'    <object id="{asm_id}" type="model" name="{esc_name}">\n'
                "      <components>\n"
                f'        <component objectid="{plate_part_id}" />\n'
                f'        <component objectid="{text_part_id}" />\n'
                + (f'        <component objectid="{behind_id}" />\n' if behind else "") +
                "      </components>\n"
                "    </object>"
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

    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        "  <resources>\n"
        '    <basematerials id="1">\n'
        f'      <base name="Plate" displaycolor="{plate_col}FF" />\n'
        f'      <base name="Text" displaycolor="{text_col}FF" />\n'
        + (f'      <base name="Outline" displaycolor="{behind_col}FF" />\n' if behind_col else "") +
        "    </basematerials>\n"
        + "\n".join(obj_xml_parts)
        + "\n  </resources>\n"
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
    if batch_spec.get("printer"):
        project_cfg["printer_model"] = batch_spec["printer"]
        project_cfg["printer_settings_id"] = batch_spec["printer"]

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _RELS_XML)
        zf.writestr("3D/3dmodel.model", model_xml)
        zf.writestr("Metadata/model_settings.config", model_settings_xml)
        zf.writestr("Metadata/project_settings.config", json.dumps(project_cfg, indent=2))
        if colour_change:
            # The same height on every plate, above the thickest nameplate built.
            zf.writestr("Metadata/custom_gcode_per_layer.xml",
                        _custom_gcode_per_layer_xml(
                            [(built_plate_mm + 0.01, behind_col), (outline_top + 0.01, text_col)] if behind_col
                            else [(built_plate_mm + 0.01, text_col)], plate_count))

    return {
        "ok": True,
        "overlay": overlay,
        "plates": len(plates),
        "count": len(built_items),
        "bed_mm": [bw, bd],
        "printer": batch_spec.get("printer") or "",
        "warnings": warnings,
        "stroke_mm": round(thinnest, 4) if thinnest is not None else None,
        "nozzle_mm": round(nozzle_mm, 4),
        "thin_strokes": thin_count > 0,
        "thin_count": thin_count,
        "bolden_mm": round(bolden_mm, 4),
        "pockets": pocket_layout,
    }


# ---------------------------------------------------------------- Draft preview & library save

def _draft_dir() -> str:
    import config
    return os.path.join(config.DATA, "nameplates")


def draft_path(key: str) -> str:
    """Return the on-disk path of a nameplate draft 3MF for `key` (raises NotFound if key is invalid)."""
    import config
    k = str(key or "").strip()
    if not _DRAFT_KEY_RE.match(k):
        raise config.NotFound("Nameplate draft not found.")
    return os.path.join(_draft_dir(), f"{k}.3mf")


def _draft_meta_path(key: str) -> str:
    return draft_path(key)[:-4] + ".json"


def _parse_num(value, default: float, label: str, lo: float, hi: float, strict_lo: bool = False):
    if value is None:
        return default, None
    if isinstance(value, bool):
        return None, f"{label} must be a number."
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None, f"{label} must be a number."
    if not math.isfinite(v):
        return None, f"{label} must be a finite number."
    if (strict_lo and v <= lo) or (not strict_lo and v < lo):
        return None, f"{label} must be positive." if lo == 0 else f"{label} must be at least {lo}."
    if v > hi:
        return None, f"{label} must be at most {hi} mm."
    return round(v, 4), None


def _normalize_icon_spec(raw) -> tuple[dict | None, str | None]:
    """Validate and canonicalize the optional icon beside the text."""
    if raw is None:
        return None, None
    if not isinstance(raw, dict):
        return None, "Icon must be an object or null."

    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in ("builtin", "svg"):
        return None, "Unknown icon kind; use a built-in icon or an SVG logo."

    side = str(raw.get("side") or "right").strip().lower()
    if side not in _ICON_SIDES:
        return None, "Unknown icon side; use left, right, above, below or none."

    scale = _icon_scale_from_spec(raw.get("scale"))
    if side == "none":
        return None, None

    if kind == "builtin":
        name = str(raw.get("name") or "").strip().lower()
        if name not in ICONS and name not in plateicons.SHAPES:
            return None, "Pick one of the built-in icons."
        return {"kind": "builtin", "name": name, "side": side, "scale": scale}, None

    svg = raw.get("svg")
    if not isinstance(svg, str):
        return None, "Upload an SVG logo or pick a built-in icon."
    svg = svg.strip()
    if not svg:
        return None, "The SVG logo is empty. Upload an SVG file with filled shapes."
    if len(svg) > _MAX_SVG_CHARS:
        return None, "This SVG logo is too large. Save it as a simpler SVG and try again."
    return {"kind": "svg", "svg": svg, "side": side, "scale": scale}, None


def _normalize_template(spec: dict) -> tuple[dict | None, str | None]:
    """Validate and canonicalize template fields shared by single-plate and batch specs."""
    shape = str(spec.get("shape") or "rounded").strip().lower()
    if shape not in plateshape.SHAPES:
        return None, f"Unknown plate shape '{shape}'."
    shaped, shaped_err = plateshape.normalize(spec)
    if shaped_err is not None:
        return None, shaped_err

    plate_mm, err = _parse_num(spec.get("plate_mm"), 2.0, "Plate thickness", 0.0, 50.0, strict_lo=True)
    if err:
        return None, err
    text_mm, err = _parse_num(spec.get("text_mm"), 1.0, "Text thickness", 0.0, 50.0, strict_lo=True)
    if err:
        return None, err
    margin_mm, err = _parse_num(spec.get("margin_mm"), 4.0, "Margin", 0.0, 100.0, strict_lo=False)
    if err:
        return None, err
    corner_mm, err = _parse_num(spec.get("corner_mm"), 3.0, "Corner radius", 0.0, 100.0, strict_lo=False)
    if err:
        return None, err
    # Extra thickness is capped at the safe maximum rather than refused.
    bolden_mm, err = _parse_num(spec.get("bolden_mm"), 0.0, "Letter boldness", 0.0, 1000.0, strict_lo=False)
    if err:
        return None, err
    bolden_mm = min(bolden_mm, _MAX_BOLDEN_MM)

    norm_icon, icon_err = _normalize_icon_spec(spec.get("icon"))
    if icon_err is not None:
        return None, icon_err

    norm_qr, qr_err = _qr_text_from_spec(spec.get("qr"))
    if qr_err is not None:
        return None, qr_err

    norm_pockets, pocket_err = _pocket_ids_from_spec(spec.get("pockets"))
    if pocket_err is not None:
        return None, pocket_err

    hole_spec = spec.get("hole")
    norm_hole = None
    if hole_spec is not None:
        if not isinstance(hole_spec, dict):
            return None, "Hole spec must be an object or null."
        hole_d, err = _parse_num(hole_spec.get("d_mm"), 0.0, "Hole diameter", 0.0, 50.0, strict_lo=True)
        if err:
            return None, "Hole diameter and wall thickness must be positive."
        hole_wall, err = _parse_num(hole_spec.get("wall_mm"), 0.0, "Hole wall thickness", 0.0, 50.0, strict_lo=True)
        if err:
            return None, "Hole diameter and wall thickness must be positive."
        norm_hole = {"d_mm": hole_d, "wall_mm": hole_wall}

    fixing = str(spec.get("fixing") or "").strip().lower()
    if not fixing:
        fixing = "keyring" if norm_hole is not None else "none"
    if fixing not in _FIXINGS:
        return None, "Unknown hanging choice; use none, keyring, screws or slot."

    raw_cols = spec.get("colours")
    if raw_cols is not None and not isinstance(raw_cols, dict):
        return None, "Colours must be an object with plate and text hex values."
    raw_cols = raw_cols or {}
    norm_cols = {}
    for k in ("plate", "text"):
        val = raw_cols.get(k)
        if val in (None, ""):
            norm_cols[k] = _DEFAULT_COLOURS[k]
        elif isinstance(val, str) and _HEX_COLOUR.match(val.strip()):
            norm_cols[k] = "#" + val.strip().lstrip("#").upper()
        else:
            return None, f"Invalid {k} colour; use #RRGGBB."

    letters, letters_err = plateletters.normalize(spec)
    if letters_err is not None:
        return None, letters_err
    back, back_err = plateback.normalize(spec)
    if back_err is not None:
        return None, back_err

    raw_cc = spec.get("colour_change")
    if raw_cc is None:
        colour_change = True
    elif isinstance(raw_cc, bool):
        colour_change = raw_cc
    else:
        return None, "colour_change must be true or false."

    raw_fd = spec.get("face_down")
    if raw_fd is None:
        face_down = False
    elif isinstance(raw_fd, bool):
        face_down = raw_fd
    else:
        return None, "face_down must be true or false."
    if face_down or letters.get("cut_in"):
        # A face-down plate swaps colours inside the first layers, so there is nothing to swap mid-print.
        colour_change = False

    return {
        "shape": shape,
        "plate_mm": plate_mm,
        "text_mm": text_mm,
        "margin_mm": margin_mm,
        "corner_mm": corner_mm,
        "bolden_mm": bolden_mm,
        "hole": norm_hole,
        "fixing": fixing,
        "colour_change": colour_change,
        "face_down": face_down,
        "colours": norm_cols,
        "icon": norm_icon,
        "qr": norm_qr,
        "pockets": norm_pockets,
        **shaped,
        **letters,
        **back,
    }, None


def _normalize_spec(spec) -> tuple[dict | None, str | None]:
    """Validate and canonicalize a single-plate nameplate spec for hashing and building."""
    if not isinstance(spec, dict):
        return None, "Spec must be a JSON object."

    raw_lines = spec.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        return None, "Text cannot be empty."
    if len(raw_lines) > 10:
        return None, "Too many lines of text (at most 10)."

    norm_lines = []
    total_chars = 0
    has_text = False
    for entry in raw_lines:
        if not isinstance(entry, dict):
            return None, "Each text line must be an object."
        text = entry.get("text")
        if text is None:
            text = ""
        elif not isinstance(text, str):
            return None, "Line text must be a string."
        size_mm, err = _parse_num(entry.get("size_mm"), 12.0, "Text size", 0.0, 200.0, strict_lo=True)
        if err:
            return None, err
        if text.strip():
            has_text = True
        total_chars += len(text)
        norm_lines.append({"text": text, "size_mm": size_mm})

    if not has_text:
        return None, "Text cannot be empty."
    if total_chars > 200:
        return None, "Text is too long (at most 200 characters)."

    tmpl, err = _normalize_template(spec)
    if err is not None:
        return None, err
    nozzle_spec_mm, err = _parse_num(spec.get("nozzle_mm"), None, "Nozzle diameter", _MIN_NOZZLE_MM, _MAX_NOZZLE_MM)
    if err:
        return None, err
    nozzle_mm = nozzle_spec_mm or _default_printer_nozzle_mm()
    out = {"lines": norm_lines, "nozzle_mm": nozzle_mm}
    out.update(tmpl)
    return out, None


def _normalize_batch_spec(spec) -> tuple[dict | None, str | None]:
    """Validate and canonicalize a batch nameplate spec (template + names + printer bed)."""
    if not isinstance(spec, dict):
        return None, "Spec must be a JSON object."

    rows, err = parse_batch_names(spec.get("names"))
    if err is not None:
        return None, err

    tmpl, err = _normalize_template(spec)
    if err is not None:
        return None, err

    # Line sizes from template `lines` (text ignored) or `line_sizes`, else defaults.
    line_sizes = []
    raw_lines = spec.get("lines")
    raw_sizes = spec.get("line_sizes")
    if raw_lines is not None:
        if not isinstance(raw_lines, list):
            return None, "Lines must be a list of line size objects."
        if len(raw_lines) > 10:
            return None, "Too many lines of text (at most 10)."
        for entry in raw_lines[:3]:
            if not isinstance(entry, dict):
                return None, "Each text line must be an object."
            sz, serr = _parse_num(entry.get("size_mm"), 12.0, "Text size", 0.0, 200.0, strict_lo=True)
            if serr:
                return None, serr
            line_sizes.append(sz)
    elif raw_sizes is not None:
        if not isinstance(raw_sizes, list):
            return None, "line_sizes must be a list of numbers."
        for val in raw_sizes[:3]:
            sz, serr = _parse_num(val, 12.0, "Text size", 0.0, 200.0, strict_lo=True)
            if serr:
                return None, serr
            line_sizes.append(sz)
    if not line_sizes:
        line_sizes = list(_DEFAULT_BATCH_LINE_SIZES)

    printer_arg = spec.get("printer")
    if printer_arg is not None and not isinstance(printer_arg, str):
        return None, "Printer must be a string."
    bed_info, berr = _resolve_printer_bed(printer_arg)
    if berr is not None:
        return None, berr

    nozzle_spec_mm, err = _parse_num(spec.get("nozzle_mm"), None, "Nozzle diameter", _MIN_NOZZLE_MM, _MAX_NOZZLE_MM)
    if err:
        return None, err

    out = {
        "batch": True,
        "names": rows,
        "line_sizes": line_sizes,
        "printer": bed_info["printer"],
        "bed_mm": bed_info["bed_mm"],
        "bed_origin": bed_info["bed_origin"],
        "bed_known": bed_info["bed_known"],
        "nozzle_mm": nozzle_spec_mm or bed_info.get("nozzle_mm") or _DEFAULT_NOZZLE_MM,
    }
    out.update(tmpl)
    backs, err = plateback.per_name(spec, rows)
    if err:
        return None, err
    out.update(backs)
    return out, None


# Raise it when the same choices give another file, so a draft kept from before an update is not used again.
_BUILD_VERSION = b"4"


def _spec_key(norm_spec: dict) -> str:
    payload = json.dumps(norm_spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(_BUILD_VERSION + payload).hexdigest()[:20]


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


def _api_preview_batch(body: dict) -> tuple[int, dict]:
    """Handle batch preview for POST /api/nameplate/preview when `names` is supplied."""
    norm, err = _normalize_batch_spec(body)
    if err is not None:
        return 400, {"error": err}

    key = _spec_key(norm)
    ddir = _draft_dir()
    os.makedirs(ddir, exist_ok=True)
    p3mf = os.path.join(ddir, f"{key}.3mf")
    pmeta = os.path.join(ddir, f"{key}.json")

    with _DRAFT_LOCK:
        if os.path.isfile(p3mf) and os.path.isfile(pmeta):
            meta = _read_draft_meta(key)
            if "plates" in meta and "count" in meta and "warnings" in meta and "stroke_mm" in meta and "overlay" in meta:
                try:
                    os.utime(p3mf, None)
                except OSError:
                    pass
                return 200, {
                    "key": key,
                    "plates": meta["plates"],
                    "count": meta["count"],
                    "bed_mm": meta.get("bed_mm", norm["bed_mm"]),
                    "printer": meta.get("printer", norm["printer"]),
                    "warnings": meta["warnings"],
                    "stroke_mm": meta.get("stroke_mm"),
                    "nozzle_mm": meta.get("nozzle_mm", norm.get("nozzle_mm", _DEFAULT_NOZZLE_MM)),
                    "thin_strokes": bool(meta.get("thin_strokes")),
                    "thin_count": meta.get("thin_count", 0),
                    "bolden_mm": meta.get("bolden_mm", 0.0),
                    "pockets": meta.get("pockets"),
                }

    tmp3mf = os.path.join(ddir, f".{key}.{secrets.token_hex(4)}.3mf.tmp")
    tmpmeta = os.path.join(ddir, f".{key}.{secrets.token_hex(4)}.json.tmp")
    try:
        res = write_batch_3mf(norm, tmp3mf)
        if not res.get("ok"):
            return 400, {"error": res.get("error") or "Could not build nameplate batch."}

        count = res["count"]
        default_name = f"Batch of {count}"
        meta = {
            "plates": res["plates"],
            "count": count,
            "bed_mm": res["bed_mm"],
            "printer": res["printer"],
            "warnings": res["warnings"],
            "stroke_mm": res.get("stroke_mm"),
            "nozzle_mm": res.get("nozzle_mm"),
            "thin_strokes": res.get("thin_strokes"),
            "thin_count": res.get("thin_count", 0),
            "bolden_mm": res.get("bolden_mm"),
            "first_line": default_name,
            "overlay": res.get("overlay"),
            "pockets": res.get("pockets"),
        }
        with open(tmpmeta, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)

        with _DRAFT_LOCK:
            os.replace(tmp3mf, p3mf)
            os.replace(tmpmeta, pmeta)
            _prune_drafts(ddir, _MAX_DRAFTS)

        return 200, {
            "key": key,
            "plates": res["plates"],
            "count": count,
            "bed_mm": res["bed_mm"],
            "printer": res["printer"],
            "warnings": res["warnings"],
            "stroke_mm": res.get("stroke_mm"),
            "nozzle_mm": res.get("nozzle_mm"),
            "thin_strokes": bool(res.get("thin_strokes")),
            "thin_count": res.get("thin_count", 0),
            "bolden_mm": res.get("bolden_mm"),
            "pockets": res.get("pockets"),
        }
    finally:
        for tmp in (tmp3mf, tmpmeta):
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


def _too_big_for_bed(size_mm, line_count: int) -> str:
    """Warning for a single plate the default printer's bed cannot take either way round, else ''."""
    try:
        bed, err = _resolve_printer_bed(None)
    except Exception:
        return ""  # an unreadable printer profile must not stop the preview
    if err is not None or not bed:
        return ""
    usable_w, usable_d = (float(v) - 2 * _BATCH_EDGE_MARGIN_MM for v in bed["bed_mm"])
    w, h = float(size_mm[0]), float(size_mm[1])
    if (w <= usable_w + 1e-6 and h <= usable_d + 1e-6) or (h <= usable_w + 1e-6 and w <= usable_d + 1e-6):
        return ""
    advice = ("add a second line" if line_count == 1 else
              "split the text over three lines" if line_count == 2 else "shorten the text")
    return (f"Too big to print: the plate can be at most {usable_w:.0f} × {usable_d:.0f} mm on this printer. "
            f"Use smaller letters or {advice}.")


def api_preview(body: dict) -> tuple[int, dict]:
    """Handle POST /api/nameplate/preview (single plate, or batch when `names` is present)."""
    if isinstance(body, dict) and body.get("names") is not None:
        return _api_preview_batch(body)

    norm, err = _normalize_spec(body)
    if err is not None:
        return 400, {"error": err}

    key = _spec_key(norm)
    ddir = _draft_dir()
    os.makedirs(ddir, exist_ok=True)
    p3mf = os.path.join(ddir, f"{key}.3mf")
    pmeta = os.path.join(ddir, f"{key}.json")

    with _DRAFT_LOCK:
        if os.path.isfile(p3mf) and os.path.isfile(pmeta):
            meta = _read_draft_meta(key)
            if "size_mm" in meta and "warnings" in meta and "stroke_mm" in meta and "spec" in meta:
                try:
                    os.utime(p3mf, None)
                except OSError:
                    pass
                return 200, {
                    "key": key,
                    "size_mm": meta["size_mm"],
                    "too_big": _too_big_for_bed(meta["size_mm"], len(norm["lines"])),
                    "warnings": meta["warnings"],
                    "stroke_mm": meta.get("stroke_mm"),
                    "nozzle_mm": meta.get("nozzle_mm", _DEFAULT_NOZZLE_MM),
                    "thin_strokes": bool(meta.get("thin_strokes")),
                    "bolden_mm": meta.get("bolden_mm", 0.0),
                    "pockets": meta.get("pockets"),
                }

    tmp3mf = os.path.join(ddir, f".{key}.{secrets.token_hex(4)}.3mf.tmp")
    tmpmeta = os.path.join(ddir, f".{key}.{secrets.token_hex(4)}.json.tmp")
    try:
        res = write_3mf(norm, tmp3mf)
        if not res.get("ok"):
            return 400, {"error": res.get("error") or "Could not build nameplate."}

        first_line = next((ln["text"].strip() for ln in norm["lines"] if ln["text"].strip()), "Nameplate")
        meta = {
            "size_mm": res["size_mm"],
            "warnings": res["warnings"],
            "stroke_mm": res.get("stroke_mm"),
            "nozzle_mm": res.get("nozzle_mm"),
            "thin_strokes": res.get("thin_strokes"),
            "bolden_mm": res.get("bolden_mm"),
            "first_line": first_line,
            "spec": norm,
            "overlay": res.get("overlay"),
            "pockets": res.get("pockets"),
        }
        with open(tmpmeta, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)

        with _DRAFT_LOCK:
            os.replace(tmp3mf, p3mf)
            os.replace(tmpmeta, pmeta)
            _prune_drafts(ddir, _MAX_DRAFTS)

        return 200, {
            "key": key,
            "size_mm": res["size_mm"],
            "too_big": _too_big_for_bed(res["size_mm"], len(norm["lines"])),
            "warnings": res["warnings"],
            "stroke_mm": res.get("stroke_mm"),
            "nozzle_mm": res.get("nozzle_mm"),
            "thin_strokes": bool(res.get("thin_strokes")),
            "bolden_mm": res.get("bolden_mm"),
            "pockets": res.get("pockets"),
        }
    finally:
        for tmp in (tmp3mf, tmpmeta):
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


def draft_mesh(key: str, max_faces=None) -> bytes:
    """Encode a draft 3MF into the viewer's binary mesh format."""
    import config
    import meshio

    p = draft_path(key)
    if not os.path.isfile(p):
        raise config.NotFound("Nameplate draft not found.")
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
    overlay = _read_draft_meta(key).get("overlay")
    if overlay and overlay["rects"]:
        tris, slots, palette = _add_overlay(tris, slots, palette, overlay)
    return meshio.encode(tris, slots, palette, total)


def _add_overlay(tris, slots, palette, overlay):
    """The preview mesh with the QR patches added as one more colour."""
    quads = []
    for x0, y0, x1, y1, z in overlay["rects"]:
        a, b, c, d = (x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)
        if overlay["up"]:
            quads += [(a, b, c), (a, c, d)]
        else:
            quads += [(a, c, b), (a, d, c)]
    extra = np.asarray(quads, dtype=tris.dtype)
    palette = list(palette or []) + [overlay["colour"]]
    if slots is None:
        slots = np.zeros(len(tris), dtype=np.uint8)
    slots = np.concatenate([slots, np.full(len(extra), len(palette), dtype=slots.dtype)])
    return np.concatenate([tris, extra]), slots, palette


def draft_download(key: str, name: str = "") -> tuple[str, str]:
    """Return (disk_path, download_filename) for a nameplate draft."""
    import config

    p = draft_path(key)
    if not os.path.isfile(p):
        raise config.NotFound("Nameplate draft not found.")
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

    if not isinstance(body, dict):
        return 400, {"error": "Request body must be a JSON object."}

    key = str(body.get("key") or "").strip()
    if not key:
        return 400, {"error": "No draft key was given."}
    if not _DRAFT_KEY_RE.match(key):
        return 400, {"error": "Invalid draft key."}

    src = draft_path(key)
    if not os.path.isfile(src):
        return 404, {"error": "That nameplate draft is no longer available. Preview it again to rebuild."}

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
            part = _SAFE_NAME_RE.sub("", part).lstrip(".").strip()
            if not part:
                return 400, {"error": "Invalid folder path."}
            parts.append(part)
        folder_rel = "/".join(parts) or "Nameplates"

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
        return 400, {"error": f"Could not save nameplate: {e}"}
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
    import platefiles
    return 200, {"path": rel_out, "swaps": platefiles.swaps_in(dst)}
