"""A spool's label: its colour, name and material beside a QR code that opens the spool's page, as PNG or PDF."""
import functools
import io
import itertools
import os
import re
import unicodedata

from PIL import Image, ImageDraw, ImageFont

import pdffont
from config import NotFound, ValidationError
from plateqr import qr_encode
from platettf import DEFAULT_FONT
from store import CODE_COL

DPI = 300
ROLL_SIZES = {"40x30": (40, 30), "50x30": (50, 30), "62x29": (62, 29), "89x36": (89, 36)}
PAPER_SIZES = {"a4": (210, 297), "letter": (215.9, 279.4)}   # one 62 x 29 mm label with a line to cut along
_CODE_RE = re.compile(r"^(sm\d{1,9}|[0-9a-f]{6})$")


def _px(mm):
    return int(round(mm / 25.4 * DPI))


def find(code, rows):
    if not _CODE_RE.match(code or ""):
        raise NotFound("That spool code isn't one of this site's.")
    for r in rows:
        if (f"sm{r['spoolman_id']}" if r.get("spoolman_id") is not None else r.get(CODE_COL)) == code:
            return r
    raise NotFound("That spool isn't in the list any more.")


def link(site, code):
    return f"{site}/#l/{code}"


# The label's own letters, and the PDF sheets' Greek and Cyrillic ones for what those lack.
_FONTS = (DEFAULT_FONT, os.path.join(os.path.dirname(pdffont.__file__), "fonts", "Arimo-GreekCyrillic-Bold.ttf"))


@functools.lru_cache(maxsize=None)
def _has():
    """The code points each of _FONTS can draw."""
    return (pdffont.Font(os.path.splitext(os.path.basename(_FONTS[0]))[0]).cmap, pdffont.font(True).cmap)


def _face(c):
    """Which of _FONTS draws this letter, or None."""
    own, other = _has()
    return 1 if ord(c) in other else 0 if ord(c) in own else None


def _clean(value):
    return " ".join(unicodedata.normalize("NFC", str(value or "")).split())


def lost(spool):
    """The letters of this spool's names that no label font has; the label shows each as "?"."""
    text = "".join(_clean(spool.get(k)) for k in ("colour", "material", "finish", "brand"))
    return "".join(dict.fromkeys(c for c in text if c != " " and _face(c) is None))


def _font(mm, face=0):
    return ImageFont.truetype(_FONTS[face], _px(mm))


def _runs(text):
    """text as (font number, letters) stretches."""
    text = "".join(c if _face(c) is not None else "?" for c in text)
    return [(face, "".join(run)) for face, run in itertools.groupby(text, _face)]


def _length(draw, text, mm):
    return sum(draw.textlength(run, font=_font(mm, face)) for face, run in _runs(text))


def _write(draw, x, y, text, mm):
    base = y + _font(mm).getmetrics()[0]
    for face, run in _runs(text):
        font = _font(mm, face)
        draw.text((x, base), run, font=font, fill="black", anchor="ls")
        x += draw.textlength(run, font=font)


def _fit(draw, text, width, mm, least):
    """(text, mm): the biggest letters from mm down to least that fit the width, else cut off with an ellipsis."""
    while mm > least and _length(draw, text, mm) > width:
        mm -= 0.25
    if _length(draw, text, mm) > width:
        while text and _length(draw, text + "…", mm) > width:
            text = text[:-1]
        text = text.rstrip() + "…"
    return text, mm


def _two_lines(draw, text, width, mm):
    words = text.split()
    if _length(draw, text, mm) <= width or len(words) < 2:
        return [text]
    cut = min(range(1, len(words)), key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:]))))
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def _label(spool, url, w_mm, h_mm):
    w, h = _px(w_mm), _px(h_mm)
    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)

    matrix, _version = qr_encode(url)
    n = len(matrix)
    dot = min(h, int(w * 0.62)) // (n + 4)      # whole pixels per module, two modules of white around
    side = dot * n
    qx, qy = w - side - 2 * dot, (h - side) // 2
    for r, row in enumerate(matrix):
        for c, on in enumerate(row):
            if on:
                draw.rectangle([qx + c * dot, qy + r * dot, qx + (c + 1) * dot - 1, qy + (r + 1) * dot - 1], fill="black")

    pad = _px(2)
    width = qx - 2 * dot - pad
    scale = h_mm / 30
    bar_h = _px(3 * scale)
    colours = [c for c in (spool.get("hex"), spool.get("hex2")) if re.match(r"^#[0-9A-Fa-f]{6}$", c or "")]
    y = pad
    if colours:
        for i, c in enumerate(colours):
            x0 = pad + width * i // len(colours)
            draw.rectangle([x0, y, pad + width * (i + 1) // len(colours), y + bar_h], fill=c)
        draw.rectangle([pad, y, pad + width, y + bar_h], outline="black")
        y += bar_h + _px(1.2 * scale)

    finish = _clean(spool.get("finish"))
    kind = " ".join(x for x in (_clean(spool.get("material")), "" if finish.lower() == "plain" else finish) if x)
    lines = [(part, 5.2, 3.0) for part in _two_lines(draw, _clean(spool.get("colour")) or "Spool", width, _px(4) / _px(1))]
    lines += [(t, mm, 2.2) for t, mm in ((kind, 3.8), (_clean(spool.get("brand")), 3.2)) if t]
    for text, mm, least in lines:
        text, size = _fit(draw, text, width, mm * scale, least * scale)
        _write(draw, pad, y, text, size)
        y += int(_px(size) * 1.18)
    return img


def render(spool, url, size, fmt):
    """(bytes, content type) of the label. size is a ROLL_SIZES or PAPER_SIZES key, fmt "png" or "pdf"."""
    if fmt not in ("png", "pdf"):
        raise ValidationError("A label is a PNG or a PDF.")
    if size in ROLL_SIZES:
        img = _label(spool, url, *ROLL_SIZES[size])
    elif size in PAPER_SIZES:
        img = Image.new("RGB", tuple(_px(v) for v in PAPER_SIZES[size]), "white")
        one = _label(spool, url, 62, 29)
        x = y = _px(15)
        img.paste(one, (x, y))
        ImageDraw.Draw(img).rectangle([x - 1, y - 1, x + one.width, y + one.height], outline="#999999")
    else:
        raise ValidationError("That label size isn't one the site makes.")
    out = io.BytesIO()
    if fmt == "png":
        img.save(out, "PNG", dpi=(DPI, DPI))
        return out.getvalue(), "image/png"
    img.save(out, "PDF", resolution=DPI, quality=95)
    return out.getvalue(), "application/pdf"
