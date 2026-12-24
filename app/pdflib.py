"""A small PDF maker: A4 pages of text, thin rules and pictures. Plain Python and the packages the site already
has: Latin letters use the Helvetica every PDF reader ships with, Greek and Cyrillic ones a font put in the file
with only the letters used (pdffont.py), so the text stays selectable, sharp at any zoom, and the file stays
small. Coordinates here are measured down from the top of the page (a sheet is laid out top to
bottom); this turns them into the bottom-up numbers a PDF file keeps."""
import hashlib
import io
import itertools
import time
import unicodedata
import zlib

from PIL import Image

import pdffont

A4 = (595.28, 841.89)
INK, FAINT, RULE = "#22252a", "#6b7076", "#dadde1"

# Helvetica and Helvetica-Bold glyph widths (thousandths of the size), from space to ~.
_H = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 334, 278, 278] + [556] * 10 + \
     [278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722,
      778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500,
      556, 556, 278, 556, 556, 278, 278, 556, 278, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500,
      500, 500, 334, 260, 334, 584]
_B = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 334, 278, 278] + [556] * 10 + \
     [333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722,
      778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556,
      611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 722, 556,
      556, 500, 389, 280, 389, 584]

# Marks a PDF's Helvetica cannot draw, and the plain one to put in their place.
_SWAP = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...",
         "•": "·", " ": " ", "−": "-", "′": "'", "″": '"',
         # letters with a stroke or no dot, which have no accent to take off
         "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ħ": "h", "Ħ": "H", "ŧ": "t", "Ŧ": "T", "ı": "i", "ĸ": "k",
         "ŋ": "n", "Ŋ": "N", "ẞ": "SS"}


# Stands where a name has letters neither font can draw, explained at the foot of the page.
LOST = "[...]"
_LOST_NOTE = LOST + " stands for letters this sheet cannot draw. The site shows the name in full."


def _plain(c):
    """Whether Helvetica, as the file encodes it, has this character."""
    try:
        c.encode("cp1252")
    except UnicodeEncodeError:
        return False
    return c.isprintable()


def _can(c):
    return _plain(c) or ord(c) in pdffont.font().cmap


def drawable(text):
    """Text as the sheet can draw it: curly quotes and long dashes swapped for their plain twins, a Latin letter
    Helvetica does not have without its accent (ő becomes o; é stays é), Greek and Cyrillic as they are, and each
    stretch of anything else shown as [...]."""
    text = str(text)
    for bad, ok in _SWAP.items():
        text = text.replace(bad, ok)
    out, lost = [], False
    for c in unicodedata.normalize("NFC", text):
        if not _can(c):
            if c.isspace():
                c = " "
            elif unicodedata.category(c)[0] in "MC":
                continue                          # accents and joiners of a letter already dealt with
            else:
                c = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
        if c and all(_can(x) for x in c):
            out.append(c)
            lost = False
        elif not lost:
            out.append(LOST)
            lost = True
    return "".join(out)


def width(text, size, bold=False):
    row = _B if bold else _H
    total = 0
    for c in text:
        if 32 <= ord(c) <= 126:
            total += row[ord(c) - 32]
        elif not _plain(c) and ord(c) in pdffont.font(bold).cmap:
            total += pdffont.font(bold).advance(c)
        else:
            total += 556
    return total * size / 1000.0


def clip(text, size, max_width, bold=False):
    """Text that fits max_width, cut with ... when it has to be."""
    text = drawable(text)
    if width(text, size, bold) <= max_width:
        return text
    while text and width(text + "...", size, bold) > max_width:
        text = text[:-1]
    return text.rstrip() + "..."


def _hex(text):
    """Letters as a PDF hex string, which needs no escaping of brackets or backslashes."""
    return "<" + text.encode("cp1252", "replace").hex() + ">"


def _to_unicode(chars):
    """The table that lets a reader copy and search text written as glyph numbers."""
    rows = ["<%04X> <%04X>" % (gid, ord(c)) for gid, c in sorted(chars.items())]
    blocks = "".join("%d beginbfchar\n%s\nendbfchar\n" % (len(rows[i:i + 100]), "\n".join(rows[i:i + 100]))
                     for i in range(0, len(rows), 100))
    return ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
            "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
            + blocks + "endcmap CMapName currentdict /CMap defineresource pop end end").encode("ascii")


def _rgb(value):
    h = value.lstrip("#")
    return " ".join(f"{int(h[i:i + 2], 16) / 255:.3f}" for i in (0, 2, 4))


def jpeg(image, max_px=200, quality=82):
    """(bytes, pixels wide, pixels high) of a PIL picture as a JPEG that fits max_px on a side, on white."""
    image.load()
    image.thumbnail((max_px, max_px), Image.LANCZOS)
    if image.mode != "RGB":
        src = image.convert("RGBA")
        flat = Image.new("RGB", src.size, "white")
        flat.paste(src, (0, 0), src)
        image = flat
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=quality)
    return buf.getvalue(), image.width, image.height


class Page:
    def __init__(self, doc):
        self.doc = doc
        self.ops = []
        self.art = []
        self.lost = False

    def _up(self, y):
        """A distance down from the top of the page, as a PDF measures it: up from the bottom edge."""
        return self.doc.height - y

    def _note(self, text):
        """Remember that some of this text could not be drawn, for the line at the foot of the page."""
        self.lost = self.lost or drawable(text).count(LOST) > str(text).count(LOST)

    def text(self, x, y, text, size=9.5, bold=False, color=INK, max_width=None):
        """Letters with their left edge at x and their baseline at y. Returns how wide what it drew is, so the
        caller can carry on straight after it."""
        t = clip(text, size, max_width, bold) if max_width is not None else drawable(text)
        if not t:
            return 0.0
        self._note(text)
        show = []
        for plain, chars in itertools.groupby(t, _plain):
            chars = "".join(chars)
            if plain:
                show.append("/F%s %.2f Tf %s Tj" % ("2" if bold else "1", size, _hex(chars)))
            else:
                show.append("/F%s %.2f Tf <%s> Tj"
                            % ("4" if bold else "3", size, self.doc._glyphs(chars, bold)))
        self.ops.append("%s rg BT 1 0 0 1 %.2f %.2f Tm %s ET"
                        % (_rgb(color), x, self._up(y), " ".join(show)))
        return width(t, size, bold)

    def run(self, x, y, parts, size=9.5, bold=False):
        """Words on one line: (text, colour) pairs, each one starting where the last one stopped."""
        used = 0.0
        for text, color in parts:
            used += self.text(x + used, y, text, size, bold, color)
        return used

    def right(self, edge, y, text, size=9.5, bold=False, color=INK, max_width=None):
        """Letters with their right edge at edge: for the columns of numbers."""
        t = clip(text, size, max_width, bold) if max_width is not None else drawable(text)
        self._note(text)
        return self.text(edge - width(t, size, bold), y, t, size, bold, color)

    def rule(self, x0, x1, y, color=RULE, weight=0.7):
        self.ops.append("%s RG %.2f w %.2f %.2f m %.2f %.2f l S"
                        % (_rgb(color), weight, x0, self._up(y), x1, self._up(y)))

    def picture(self, picture, x, y, w, h):
        """A picture (as pdflib.jpeg returns it) inside the box x, y, w, h: kept in proportion and centred."""
        data, px, py = picture
        name = self._image(data, px, py)
        scale = min(w / px, h / py)
        wide, high = px * scale, py * scale
        left, top = x + (w - wide) / 2.0, y + (h - high) / 2.0
        if name not in self.art:
            self.art.append(name)
        self.ops.append("q %.2f 0 0 %.2f %.2f %.2f cm /%s Do Q"
                        % (wide, high, left, self._up(top + high), name))

    def _image(self, data, px, py):
        return self.doc._image(data, px, py)


class Doc:
    def __init__(self, title="", size=A4):
        self.width, self.height = size
        self.title = title
        self.pages = []
        self.images = {}
        self.used = {}                            # bold or not: {glyph number: letter} of the embedded font

    def _glyphs(self, chars, bold):
        """Letters as the glyph numbers of the embedded font, remembered so the file carries only those."""
        font, used = pdffont.font(bold), self.used.setdefault(bold, {})
        gids = [font.cmap[ord(c)] for c in chars]
        used.update(zip(gids, chars))
        return "".join("%04x" % g for g in gids)

    def new_page(self):
        page = Page(self)
        self.pages.append(page)
        return page

    def _image(self, data, px, py):
        """A picture once, however many times it is used: the same JPEG bytes get one object and one name."""
        key = hashlib.sha1(data).hexdigest()
        if key not in self.images:
            self.images[key] = ("Im%d" % (len(self.images) + 1), data, px, py)
        return self.images[key][0]

    def bytes(self):
        """The whole PDF file."""
        if not self.pages:
            self.new_page()
        obj = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
               2: b"",
               3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
               4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"}

        def put(num, head, body, compress=True):
            data = zlib.compress(body, 6) if compress else body
            obj[num] = (head + " /Length %d >>\nstream\n" % len(data)).encode() + data + b"\nendstream"

        n = 5
        where = {}
        embedded = ""
        for bold, chars in sorted(self.used.items()):
            font = pdffont.font(bold)
            name = "SPOOLD+" + font.name
            file, about, cid, uni, top = range(n + 1, n + 6)
            n = top
            data = font.subset(chars)
            put(file, "<< /Filter /FlateDecode /Length1 %d" % len(data), data)
            obj[about] = ("<< /Type /FontDescriptor /FontName /%s /Flags 32 /FontBBox [%d %d %d %d] /ItalicAngle 0 "
                          "/Ascent %d /Descent %d /CapHeight 716 /StemV %d /FontFile2 %d 0 R >>"
                          % (name, *font.box, font.ascent, font.descent, 140 if bold else 80, file)).encode()
            widths = " ".join("%d [%d]" % (g, font.advance(c)) for g, c in sorted(chars.items()))
            obj[cid] = ("<< /Type /Font /Subtype /CIDFontType2 /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) "
                        "/Ordering (Identity) /Supplement 0 >> /FontDescriptor %d 0 R /CIDToGIDMap /Identity "
                        "/W [%s] >>" % (name, about, widths)).encode()
            put(uni, "<< /Filter /FlateDecode", _to_unicode(chars))
            obj[top] = ("<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H "
                        "/DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>" % (name, cid, uni)).encode()
            embedded += " /F%d %d 0 R" % (4 if bold else 3, top)
        for name, data, px, py in self.images.values():
            n += 1
            where[name] = n
            put(n, "<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                   "/BitsPerComponent 8 /Filter /DCTDecode" % (px, py), data, compress=False)
        kids = []
        for page in self.pages:
            n += 1
            ops = page.ops
            if page.lost:
                ops = ops + ["%s rg BT 1 0 0 1 40.00 22.00 Tm /F1 7.50 Tf %s Tj ET" % (_rgb(FAINT), _hex(_LOST_NOTE))]
            put(n, "<< /Filter /FlateDecode", "\n".join(ops).encode("ascii"))
            res = "<< /Font << /F1 3 0 R /F2 4 0 R" + embedded + " >>"
            if page.art:
                res += " /XObject << " + " ".join("/%s %d 0 R" % (a, where[a]) for a in page.art) + " >>"
            res += " >>"
            n += 1
            obj[n] = ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Resources %s /Contents %d 0 R >>"
                      % (self.width, self.height, res, n - 1)).encode()
            kids.append("%d 0 R" % n)
        obj[2] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(kids), len(kids))).encode()
        obj[5] = ("<< /Producer (Spooldog) /Title %s /CreationDate (D:%s) >>"
                  % ("<feff%s>" % str(self.title).encode("utf-16-be", "replace").hex(), time.strftime("%Y%m%d%H%M%S", time.gmtime()))).encode()
        out = bytearray(b"%PDF-1.4\n")
        marks = []
        for num in sorted(obj):
            marks.append((num, len(out)))
            out += ("%d 0 obj\n" % num).encode() + obj[num] + b"\nendobj\n"
        start = len(out)
        out += ("xref\n0 %d\n" % (len(obj) + 1)).encode() + b"0000000000 65535 f \n"
        for _, at in marks:
            out += ("%010d 00000 n \n" % at).encode()
        out += ("trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (len(obj) + 1, start)).encode()
        return bytes(out)
