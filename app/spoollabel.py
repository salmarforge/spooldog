"""A spool's label: its colour, name and material beside a QR code that opens the spool's page, as PNG or PDF."""
import io
import os
import re

from PIL import Image, ImageDraw, ImageFont

import nameplate
from config import NotFound, ValidationError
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


def _font(mm):
    return ImageFont.truetype(nameplate.DEFAULT_FONT, _px(mm))


def _fit(draw, text, width, mm, least):
    """(text, font): the biggest letters from mm down to least that fit the width, else cut off with an ellipsis."""
    while mm > least and draw.textlength(text, font=_font(mm)) > width:
        mm -= 0.25
    font = _font(mm)
    if draw.textlength(text, font=font) > width:
        while text and draw.textlength(text + "…", font=font) > width:
            text = text[:-1]
        text = text.rstrip() + "…"
    return text, font


def _two_lines(draw, text, width, mm):
    words = text.split()
    if draw.textlength(text, font=_font(mm)) <= width or len(words) < 2:
        return [text]
    cut = min(range(1, len(words)), key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:]))))
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def _label(spool, url, w_mm, h_mm):
    w, h = _px(w_mm), _px(h_mm)
    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)

    matrix, _version = nameplate._qr_encode(url)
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

    finish = spool.get("finish") or ""
    kind = " ".join(x for x in (spool.get("material"), "" if finish.lower() == "plain" else finish) if x)
    lines = [(part, 5.2, 3.0) for part in _two_lines(draw, str(spool.get("colour") or "Spool"), width, _px(4) / _px(1))]
    lines += [(t, mm, 2.2) for t, mm in ((kind, 3.8), (str(spool.get("brand") or ""), 3.2)) if t]
    for text, mm, least in lines:
        text, font = _fit(draw, text, width, mm * scale, least * scale)
        draw.text((pad, y), text, font=font, fill="black")
        y += int(font.size * 1.18)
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
