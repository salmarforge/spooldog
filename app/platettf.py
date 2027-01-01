"""Reads the letters of a TrueType font: their outlines, widths and kerning."""
import os
import struct

from plategeom import clean_polygon, flatten_quad, signed_area

DEFAULT_FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "AtkinsonHyperlegible-Bold.ttf")

# Limits on what a font file may make the reader do; no real font comes near them.
_MAX_CMAP_CODES = 0x10000
MAX_KERN_PAIRS = 200_000
_MAX_GLYPH_POINTS = 20_000


class TTFont:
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
            if slen < 14 or read >= MAX_KERN_PAIRS:
                break
            fmt = cov >> 8
            horiz = cov & 1
            if fmt == 0 and horiz and p + 14 <= koff + klen:
                npairs = struct.unpack(">H", data[p + 6:p + 8])[0]
                q = p + 14
                npairs = min(npairs, MAX_KERN_PAIRS - read)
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
                cleaned = clean_polygon(scaled)
                if len(cleaned) >= 3 and abs(signed_area(cleaned)) > 1e-6:
                    out.append(cleaned)
        return out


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
            flatten_quad(cur, ctrl, end, tol, out)
            cur = end
    # Close back to start if last point isn't start
    if len(out) > 1 and (out[-1][0] - out[0][0]) ** 2 + (out[-1][1] - out[0][1]) ** 2 < 1e-12:
        out.pop()
    return out
