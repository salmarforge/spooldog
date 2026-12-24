"""The letters Helvetica does not have: Greek and Cyrillic from the Arimo files in fonts/, which are as wide as
Helvetica. Reads just enough of a TrueType file to measure text and to cut a copy holding only the letters used."""
import functools
import os
import struct

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


class Font:
    def __init__(self, name):
        self.name = name
        with open(os.path.join(_DIR, name + ".ttf"), "rb") as f:
            data = f.read()
        self.tables = {}
        for i in range(struct.unpack_from(">H", data, 4)[0]):
            tag, _, at, size = struct.unpack_from(">4sIII", data, 12 + 16 * i)
            self.tables[tag.decode("ascii")] = data[at:at + size]
        head, hhea = self.tables["head"], self.tables["hhea"]
        self.em = struct.unpack_from(">H", head, 18)[0]
        self.box = [self.scale(v) for v in struct.unpack_from(">4h", head, 36)]
        self.ascent, self.descent = (self.scale(v) for v in struct.unpack_from(">2h", hhea, 4))
        count = struct.unpack_from(">H", self.tables["maxp"], 4)[0]
        metrics = struct.unpack_from(">H", hhea, 34)[0]
        hmtx = self.tables["hmtx"]
        self.metrics = [struct.unpack_from(">Hh", hmtx, 4 * i) for i in range(metrics)]
        last = self.metrics[-1][0]
        self.metrics += [(last, struct.unpack_from(">h", hmtx, 4 * metrics + 2 * i)[0])
                         for i in range(count - metrics)]
        if struct.unpack_from(">h", head, 50)[0]:
            at = struct.unpack(">%dI" % (count + 1), self.tables["loca"][:4 * (count + 1)])
        else:
            at = [2 * v for v in struct.unpack(">%dH" % (count + 1), self.tables["loca"][:2 * (count + 1)])]
        self.glyphs = [self.tables["glyf"][at[i]:at[i + 1]] for i in range(count)]
        self.cmap = self._cmap()

    def _cmap(self):
        """Code point to glyph number, from the file's Windows Unicode table (format 4)."""
        t = self.tables["cmap"]
        for i in range(struct.unpack_from(">H", t, 2)[0]):
            platform, encoding, at = struct.unpack_from(">HHI", t, 4 + 8 * i)
            if (platform, encoding) == (3, 1) and struct.unpack_from(">H", t, at)[0] == 4:
                break
        else:
            raise ValueError("no usable cmap in " + self.name)
        n = struct.unpack_from(">H", t, at + 6)[0] // 2
        ends, starts = at + 14, at + 16 + 2 * n
        deltas, ranges = starts + 2 * n, starts + 4 * n
        out = {}
        for s in range(n):
            end, start, delta, offset = (struct.unpack_from(">H", t, base + 2 * s)[0]
                                         for base in (ends, starts, deltas, ranges))
            for code in range(start, min(end, 0xFFFE) + 1):
                if offset:
                    gid = struct.unpack_from(">H", t, ranges + 2 * s + offset + 2 * (code - start))[0]
                    gid = (gid + delta) & 0xFFFF if gid else 0
                else:
                    gid = (code + delta) & 0xFFFF
                if gid:
                    out[code] = gid
        return out

    def scale(self, units):
        """Font units as thousandths of the text size, which is what a PDF counts in."""
        return int(round(units * 1000.0 / self.em))

    def advance(self, char):
        return self.scale(self.metrics[self.cmap[ord(char)]][0])

    def _parts(self, gid):
        """The other glyphs a composite glyph is put together from (an accented letter is its letter and accent)."""
        g = self.glyphs[gid]
        if len(g) < 10 or struct.unpack_from(">h", g, 0)[0] >= 0:
            return
        at, flags = 10, 0x20
        while flags & 0x20:
            flags, part = struct.unpack_from(">HH", g, at)
            yield part
            at += 4 + (4 if flags & 1 else 2) + (2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0)

    def subset(self, gids):
        """A TrueType file with only these glyphs drawn. They keep their numbers; the others are left empty."""
        keep, todo = set(), [0, *gids]
        while todo:
            gid = todo.pop()
            if gid not in keep:
                keep.add(gid)
                todo.extend(self._parts(gid))
        count = max(keep) + 1
        glyf, loca = bytearray(), [0]
        for gid in range(count):
            if gid in keep:
                glyf += self.glyphs[gid] + b"\0" * (-len(self.glyphs[gid]) % 4)
            loca.append(len(glyf))
        head, hhea, maxp = (bytearray(self.tables[t]) for t in ("head", "hhea", "maxp"))
        struct.pack_into(">I", head, 8, 0)
        struct.pack_into(">h", head, 50, 1)
        struct.pack_into(">H", hhea, 34, count)
        struct.pack_into(">H", maxp, 4, count)
        tables = {"glyf": bytes(glyf), "head": bytes(head), "hhea": bytes(hhea),
                  "hmtx": b"".join(struct.pack(">Hh", *m) for m in self.metrics[:count]),
                  "loca": struct.pack(">%dI" % len(loca), *loca), "maxp": bytes(maxp)}
        return _file(tables)


def _sum(data):
    data += b"\0" * (-len(data) % 4)
    return sum(struct.unpack(">%dI" % (len(data) // 4), data)) & 0xFFFFFFFF


def _file(tables):
    n = len(tables)
    power = 1 << (n.bit_length() - 1)
    out = bytearray(struct.pack(">IHHHH", 0x00010000, n, power * 16, power.bit_length() - 1, (n - power) * 16))
    at, body = 12 + 16 * n, bytearray()
    for tag in sorted(tables):
        data = tables[tag]
        if tag == "head":
            head_at = at + len(body)
        out += struct.pack(">4sIII", tag.encode("ascii"), _sum(data), at + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    out += body
    struct.pack_into(">I", out, head_at + 8, (0xB1B0AFBA - _sum(bytes(out))) & 0xFFFFFFFF)
    return bytes(out)


@functools.lru_cache(maxsize=None)
def font(bold=False):
    return Font("Arimo-GreekCyrillic-" + ("Bold" if bold else "Regular"))
