"""Outlines of an OpenType font with CFF outlines (most .otf files): the Type 2 charstrings, flattened."""
import math
import struct

from plategeom import clean_polygon, signed_area

_MAX_OPS = 20000
_MAX_DEPTH = 10


def _index(data, p):
    """A CFF INDEX at p: (its entries, the offset after it)."""
    count = struct.unpack(">H", data[p:p + 2])[0]
    if not count:
        return [], p + 2
    size = data[p + 2]
    base = p + 3
    offs = [int.from_bytes(data[base + i * size:base + (i + 1) * size], "big") for i in range(count + 1)]
    if offs != sorted(offs):
        raise ValueError("the font's letters lie across each other")
    start = base + (count + 1) * size - 1
    return [data[start + offs[i]:start + offs[i + 1]] for i in range(count)], start + offs[-1]


def _dict(data):
    """A CFF DICT: {operator: operands}."""
    out, args, i = {}, [], 0
    while i < len(data):
        b = data[i]
        if b <= 21:
            op = b if b != 12 else 1200 + data[i + 1]
            i += 1 if b != 12 else 2
            out[op], args = args, []
        elif b == 28:
            args.append(struct.unpack(">h", data[i + 1:i + 3])[0])
            i += 3
        elif b == 29:
            args.append(struct.unpack(">i", data[i + 1:i + 5])[0])
            i += 5
        elif b == 30:       # a real number; no offset is written as one, so only skip it
            i += 1
            while i < len(data) and data[i] & 0x0F != 0x0F and data[i] >> 4 != 0x0F:
                i += 1
            i += 1
            args.append(0)
        elif b < 247:
            args.append(b - 139)
            i += 1
        elif b < 251:
            args.append((b - 247) * 256 + data[i + 1] + 108)
            i += 2
        else:
            args.append(-(b - 251) * 256 - data[i + 1] - 108)
            i += 2
    return out


def _bias(subrs):
    return 107 if len(subrs) < 1240 else 1131 if len(subrs) < 33900 else 32768


class Outlines:
    """Stands before platettf's TrueType reader, which keeps the letter map and the widths."""

    def _load_outlines(self):
        data = self._data
        cff = data[self._tables["CFF "][0]:sum(self._tables["CFF "])]
        _names, p = _index(cff, cff[2])
        tops, p = _index(cff, p)
        _strings, p = _index(cff, p)
        self._gsubrs, _ = _index(cff, p)
        top = _dict(tops[0])
        self._chars, _ = _index(cff, top[17][0])

        def local_subrs(font_dict):
            if 18 not in font_dict:
                return []
            size, at = font_dict[18]
            private = _dict(cff[at:at + size])
            return _index(cff, at + private[19][0])[0] if 19 in private else []

        self._fd_of = None
        if 1236 in top:     # CID-keyed: each glyph names its own private dict
            fds, _ = _index(cff, top[1236][0])
            self._subrs = [local_subrs(_dict(d)) for d in fds]
            at = top[1237][0]
            if cff[at] == 0:
                self._fd_of = list(cff[at + 1:at + 1 + len(self._chars)])
            else:
                self._fd_of = [0] * len(self._chars)
                for r in range(struct.unpack(">H", cff[at + 1:at + 3])[0]):
                    first, fd, last = struct.unpack(">HBH", cff[at + 3 + r * 3:at + 8 + r * 3])
                    self._fd_of[first:last] = [fd] * (last - first)
        else:
            self._subrs = [local_subrs(top)]

    def _contours(self, gid: int, tol: float):
        subrs = self._subrs[self._fd_of[gid] if self._fd_of else 0]
        out, cur, stack = [], [], []
        x = y = 0.0
        stems, ops = 0, 0

        def close():
            if len(cur) >= 3:
                out.append(list(cur))
            cur.clear()

        def move(dx, dy):
            nonlocal x, y
            close()
            x, y = x + dx, y + dy
            cur.append((x, y))

        def line(dx, dy):
            nonlocal x, y
            x, y = x + dx, y + dy
            cur.append((x, y))

        def curve(dx1, dy1, dx2, dy2, dx3, dy3):
            nonlocal x, y
            p0 = (x, y)
            p1 = (x + dx1, y + dy1)
            p2 = (p1[0] + dx2, p1[1] + dy2)
            x, y = p2[0] + dx3, p2[1] + dy3
            bend = max(math.dist(p0, p1), math.dist(p1, p2), math.dist(p2, (x, y)))
            n = max(2, min(32, int(math.ceil(math.sqrt(bend / max(tol, 0.1))))))
            for k in range(1, n + 1):
                t = k / n
                a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
                cur.append((a * p0[0] + b * p1[0] + c * p2[0] + d * x, a * p0[1] + b * p1[1] + c * p2[1] + d * y))

        def run(code, depth):
            """True once the glyph has ended."""
            nonlocal stems, ops
            i = 0
            while i < len(code):
                ops += 1
                if ops > _MAX_OPS:
                    raise ValueError("A letter in this font is too complicated.")
                b = code[i]
                i += 1
                if b == 28:
                    stack.append(struct.unpack(">h", code[i:i + 2])[0])
                    i += 2
                elif b >= 32:
                    if b < 247:
                        stack.append(b - 139)
                    elif b < 251:
                        stack.append((b - 247) * 256 + code[i] + 108)
                        i += 1
                    elif b < 255:
                        stack.append(-(b - 251) * 256 - code[i] - 108)
                        i += 1
                    else:
                        stack.append(struct.unpack(">i", code[i:i + 4])[0] / 65536.0)
                        i += 4
                elif b in (1, 3, 18, 23):
                    stems += len(stack) // 2
                    stack.clear()
                elif b in (19, 20):
                    stems += len(stack) // 2
                    stack.clear()
                    i += (stems + 7) // 8
                elif b in (21, 22, 4):     # moveto; a leading width is left under the arguments
                    n = 2 if b == 21 else 1
                    a = stack[-n:]
                    move(*(a if b == 21 else (a[0], 0) if b == 22 else (0, a[0])))
                    stack.clear()
                elif b == 5:
                    for k in range(0, len(stack) - 1, 2):
                        line(stack[k], stack[k + 1])
                    stack.clear()
                elif b in (6, 7):
                    flat = b == 6
                    for v in stack:
                        line(*((v, 0) if flat else (0, v)))
                        flat = not flat
                    stack.clear()
                elif b in (8, 24):
                    end = len(stack) - (2 if b == 24 else 0)
                    for k in range(0, end - 5, 6):
                        curve(*stack[k:k + 6])
                    if b == 24:
                        line(*stack[-2:])
                    stack.clear()
                elif b == 25:
                    for k in range(0, len(stack) - 6, 2):
                        line(stack[k], stack[k + 1])
                    curve(*stack[-6:])
                    stack.clear()
                elif b in (26, 27):
                    k = len(stack) % 2
                    first = stack[0] if k else 0
                    while k + 3 < len(stack):
                        a, bx, by, c = stack[k:k + 4]
                        curve(*((first, a, bx, by, 0, c) if b == 26 else (a, first, bx, by, c, 0)))
                        first, k = 0, k + 4
                    stack.clear()
                elif b in (30, 31):
                    k, flat = 0, b == 31
                    while k + 3 < len(stack):
                        a, bx, by, c = stack[k:k + 4]
                        last = stack[k + 4] if len(stack) - k == 5 else 0
                        curve(*((a, 0, bx, by, last, c) if flat else (0, a, bx, by, c, last)))
                        flat, k = not flat, k + 4
                    stack.clear()
                elif b in (10, 29):
                    table = subrs if b == 10 else self._gsubrs
                    if depth >= _MAX_DEPTH:
                        raise ValueError("A letter in this font is too complicated.")
                    if run(table[int(stack.pop()) + _bias(table)], depth + 1):
                        return True
                elif b == 11:
                    return False
                elif b == 14:
                    return True
                elif b == 12:
                    op, a = code[i], stack
                    i += 1
                    if op == 35:            # flex
                        curve(*a[0:6])
                        curve(*a[6:12])
                    elif op == 34:          # hflex
                        curve(a[0], 0, a[1], a[2], a[3], 0)
                        curve(a[4], 0, a[5], -a[2], a[6], 0)
                    elif op == 36:          # hflex1
                        curve(a[0], a[1], a[2], a[3], a[4], 0)
                        curve(a[5], 0, a[6], a[7], a[8], -(a[1] + a[3] + a[7]))
                    elif op == 37:          # flex1
                        dx, dy = sum(a[0:10:2]), sum(a[1:10:2])
                        curve(*a[0:6])
                        curve(a[6], a[7], a[8], a[9], *((a[10], -dy) if abs(dx) > abs(dy) else (-dx, a[10])))
                    stack.clear()
                else:
                    stack.clear()
            return False

        run(self._chars[gid], 0)
        close()
        return out

    def glyph_polygons(self, gid: int, scale: float, flat_tol_mm: float = 0.05):
        if not 0 <= gid < len(self._chars):
            return []
        out = []
        for contour in self._contours(gid, flat_tol_mm / max(scale, 1e-9)):
            cleaned = clean_polygon([(x * scale, y * scale) for x, y in contour])
            if len(cleaned) >= 3 and abs(signed_area(cleaned)) > 1e-6:
                out.append(cleaned)
        return out
