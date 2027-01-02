"""Printable sheets of the queue: one list as a sheet to take to the printer, and a span of the history as a
record, both as PDF with the models' own pictures. The site's CSV files hold the same rows in the same order;
these are for paper, so they hold what you look at while printing and nothing else."""
import datetime
import io
import os
import time

from PIL import Image

import media
import pdflib
import plates
import settings
from config import PHOTO_DIR, stem_of
from names import sheet_name
from queue_service import _check_list, q_history
from store import QUEUE_STORE

LEFT, RIGHT = 40.0, 555.0
NAME_X, NAME_W = 84.0, 246.0
PIC, ROW = 34.0, 42.0
BOTTOM = 44.0
DONE_R, LEFT_R, TIME_R, GRAM_R = 372.0, 424.0, 486.0, RIGHT
INK, FAINT, RULE = pdflib.INK, pdflib.FAINT, pdflib.RULE
STATUS_TEXT = {"queued": "Queued", "sliced": "Sliced", "uploaded": "On the printer", "printed": "Printed"}
OUTCOME_TEXT = {"printed": "Printed", "failed": "Failed", "cancelled": "Cancelled"}
OUTCOME_INK = {"printed": "#1d7a3c", "failed": "#b23b34", "cancelled": "#8a6a2f"}
_DAYS = "Mon Tue Wed Thu Fri Sat Sun".split()
_MONTHS = "January February March April May June July August September October November December".split()


def _date(day, year=False):
    """2026-12-22 as Tue 22 December, or Tue 22 December 2026."""
    try:
        y, m, d = (int(x) for x in str(day).split("-"))
        out = "%s %d %s" % (_DAYS[datetime.date(y, m, d).weekday()], d, _MONTHS[m - 1])
        return out + (" %d" % y if year else "")
    except Exception:
        return str(day)


def _copies_of(n):
    return "1 copy" if int(n) == 1 else f"{int(n)} copies"


def _due(due):
    """The site's due (2026-12-24 18:00) as Thu 24 December 2026, 18:00."""
    day, _, at = str(due or "").partition(" ")
    try:
        y, m, d = (int(x) for x in day.split("-"))
        out = "%s %d %s %d" % (_DAYS[datetime.date(y, m, d).weekday()], d, _MONTHS[m - 1], y)
        return out + (", " + at if at else "")
    except Exception:
        return str(due)


def _month(key):
    """2026-12 as December 2026."""
    try:
        y, m = (int(x) for x in str(key).split("-"))
        return "%s %d" % (_MONTHS[m - 1], y)
    except Exception:
        return str(key)


def _dur(minutes):
    """Minutes as 45 m or 8 h 20 m; nothing when it is not known."""
    if minutes is None:
        return ""
    m = int(round(float(minutes)))
    return "%d h %02d m" % (m // 60, m % 60) if m >= 60 else "%d m" % m


def _grams(grams):
    return "" if grams is None else "%d g" % int(round(float(grams)))


def _sum_bits(minutes, grams):
    """The time and grams of an added-up span, and nothing when it has none."""
    return [b for b in (_dur(minutes) if minutes else "", _grams(grams) if grams else "") if b]


def _money(value):
    """An amount with the sign or word typed in Setup: $4.20, 4.20 kr or just 4.20."""
    if value is None:
        return ""
    sign = str(settings.load().get("currency") or "")
    body = "%.2f" % round(float(value), 2)
    return f"{body} {sign}" if sign[-1:].isalpha() else sign + body


def _thumb(rel, plate=None):
    """A model's own picture for a sheet, or None when it has none the site can read. A print of one plate has that
    plate's picture, or the file's when the plate has none or is gone."""
    if plate:
        try:
            with Image.open(io.BytesIO(plates.picture(rel, plate))) as im:
                return pdflib.jpeg(im, 200)
        except Exception:
            pass
    try:
        path = media.make_thumb(rel, 200)
        if not path or not os.path.isfile(path):
            return None
        with Image.open(path) as im:
            return pdflib.jpeg(im, 200)
    except Exception:
        return None


def _plate_word(it, title):
    """"plate 2" for a print of one plate whose title, as it fits on the sheet, doesn't already end with it."""
    word = f"plate {it['plate']}" if it.get("plate") else ""
    return "" if pdflib.clip(title, 10.5, NAME_W, True).endswith(", " + word) else word


def _photo(name):
    """A print's photo from the history for a sheet, or None when it is not there."""
    name = str(name or "")
    if not name or "/" in name or ".." in name:
        return None
    try:
        path = os.path.join(PHOTO_DIR, name if name.lower().endswith(".jpg") else name + ".jpg")
        if not os.path.isfile(path):
            return None
        with Image.open(path) as im:
            return pdflib.jpeg(im, 260)
    except Exception:
        return None


class Sheet:
    """Rows down an A4 sheet, starting the next sheet when they run out of room."""

    def __init__(self, doc, title, summary, cols):
        self.doc, self.title, self.summary, self.cols = doc, title, summary, cols
        self.page, self.y, self.first = None, 0.0, True

    def room(self, height):
        """The page to draw the next `height` of rows on, a fresh one when they would run past the bottom."""
        if self.page is None or self.y + height > self.doc.height - BOTTOM:
            self._head()
        return self.page

    def _head(self):
        self.page = self.doc.new_page()
        p, first = self.page, self.first
        size, tail = (15, "") if first else (11.5, "  (continued)")
        room = RIGHT - LEFT - pdflib.width(tail, size, True)
        p.text(LEFT, 52 if first else 44, pdflib.clip(self.title, size, room, True) + tail, size, True)
        y = 68 if first else 57
        if self.summary:
            p.text(LEFT, y, self.summary, 9, color=FAINT, max_width=RIGHT - LEFT)
            y += 14
        p.rule(LEFT, RIGHT, y)
        y += 14
        for text, edge, at_right in self.cols:
            p.right(edge, y, text, 8, color=FAINT) if at_right else p.text(edge, y, text, 8, color=FAINT)
        self.y = y + 10
        self.first = False

    def take(self, height):
        self.y += height


def _copies(it):
    """(copies done, copies still to print) the way the list's CSV counts them."""
    copies = max(int(it.get("copies", 1) or 1), 1)
    done = copies if it.get("status") == "printed" else min(int(it.get("copies_done", 0) or 0), copies)
    return done, copies - done


def _list_cols():
    return [("model", NAME_X, False), ("done", DONE_R, True), ("left", LEFT_R, True),
            ("time", TIME_R, True), ("grams", GRAM_R, True)]


def _list_row(p, it, names, y):
    d, left = _copies(it)
    est = it.get("estimate") or {}
    pic = _thumb(it["path"], it.get("plate")) if it.get("path") else None
    if pic:
        p.picture(pic, LEFT, y + 4, PIC, PIC)
    title = it.get("title") or stem_of(it.get("path", ""))
    p.text(NAME_X, y + 17, title, 10.5, True, max_width=NAME_W)
    bits = ["won't print" if it.get("wont_print") else STATUS_TEXT.get(it.get("status"), it.get("status") or ""),
            _plate_word(it, title)]
    priority = it.get("priority") or "normal"
    if priority != "normal" and names.get(priority):
        bits.append(names[priority])
    if it.get("outcome"):
        bits.append("last print " + OUTCOME_TEXT.get(it["outcome"], it["outcome"]).lower())
    p.text(NAME_X, y + 30, "   ·   ".join(b for b in bits if b), 8.5, color=FAINT, max_width=NAME_W)
    p.right(DONE_R, y + 17, str(d) if d else "-", 9.5, color=FAINT)
    p.right(LEFT_R, y + 17, str(left) if left else "-", 9.5, bold=left > 0)
    mins = est.get("minutes") * left if est.get("minutes") is not None else None
    g = est.get("grams") * left if est.get("grams") is not None else None
    p.right(TIME_R, y + 17, _dur(mins) if mins else "-", 9.5, color=INK if left and not it.get("wont_print") else FAINT)
    p.right(GRAM_R, y + 17, _grams(g) if g else "-", 9.5, color=INK if left and not it.get("wont_print") else FAINT)


def list_pdf(lid):
    """(file name, PDF bytes) of one list: its models with their pictures, copies done and left, the time and
    grams still to print, and the due date."""
    q = QUEUE_STORE.load()
    _check_list(q, lid)
    lst = next(x for x in q["lists"] if x["id"] == lid)
    names = {p["id"]: p["name"] for p in settings.priorities()}
    items = [it for it in q["items"] if it["list"] == lid]
    copies = done = left = 0
    minutes = grams = 0.0
    for it in items:
        d, l = _copies(it)
        copies, done, left = copies + d + l, done + d, left + (0 if it.get("wont_print") else l)
        if it.get("wont_print"):
            continue
        est = it.get("estimate") or {}
        minutes += float(est.get("minutes") or 0) * l
        grams += float(est.get("grams") or 0) * l
    bits = [f"{len(items)} models" if len(items) != 1 else "1 model", f"{done} of {copies} copies done"]
    if left:
        bits.append(f"{left} to print")
        still = _sum_bits(minutes, grams)
        if still:
            bits.append(" · ".join(still) + " still to print")
    if lst.get("due"):
        bits.append("due " + _due(lst["due"]))
    doc = pdflib.Doc(lst["name"])
    sheet = Sheet(doc, lst["name"], "   ·   ".join(bits), _list_cols())
    for it in items:
        sheet.room(ROW)
        _list_row(sheet.page, it, names, sheet.y)
        sheet.take(ROW)
    if not items:
        sheet.room(ROW)
        sheet.page.text(LEFT, sheet.y + 16, "Nothing on this list.", 10, color=FAINT)
    return sheet_name(lst["name"]) + ".pdf", doc.bytes()


def _history_cols():
    return [("print", NAME_X, False), ("time", TIME_R, True), ("grams", GRAM_R, True)]


def _cost_line(totals):
    bits = []
    if totals.get("printed"):
        bits.append(_money(totals["printed"]) + " on prints")
    if totals.get("failed"):
        bits.append(_money(totals["failed"]) + " on failed or cancelled")
    if totals.get("unknown"):
        bits.append(f"{totals['unknown']} {'print' if totals['unknown'] == 1 else 'prints'} without a known cost not counted")
    return "   ·   ".join(bits)


def _history_row(p, r, y):
    """One print; its time, grams and cost are of all its copies together, so the rows add up to the day's line."""
    n = r.get("copies", 1)
    minutes, grams = (None if r.get(k) is None else float(r[k]) * n for k in ("minutes", "grams"))
    cost = r.get("cost_all")
    pic = _photo(r.get("photo")) or (_thumb(r["path"], r.get("plate")) if r.get("path") else None)
    if pic:
        p.picture(pic, LEFT, y + 4, PIC, PIC)
    title = r.get("title") or stem_of(r.get("path", ""))
    p.text(NAME_X, y + 17, title, 10.5, True, max_width=NAME_W)
    outcome = r.get("outcome") or ""
    parts = [(r.get("time") or "", FAINT), ("   ·   ", FAINT),
             (OUTCOME_TEXT.get(outcome, outcome), OUTCOME_INK.get(outcome, FAINT)),
             (f"   ·   {_copies_of(r.get('copies', 1))}", FAINT)]
    word = _plate_word(r, title)
    if word:
        parts.insert(3, ("   ·   " + word, FAINT))
    if cost is not None:
        parts.append(("   ·   " + _money(cost) + " spent", FAINT))
    while len(parts) > 3 and sum(pdflib.width(t, 8.5) for t, _ in parts) > DONE_R - NAME_X - 8:
        parts.pop()
    p.run(NAME_X, y + 30, parts, 8.5)
    p.right(TIME_R, y + 17, _dur(minutes) or "-", 9.5, color=FAINT if minutes is None else INK)
    p.right(GRAM_R, y + 17, _grams(grams) or "-", 9.5, color=FAINT if grams is None else INK)


def history_pdf(frm=None, to=None):
    """(file name, PDF bytes) of the history between two days, oldest first with its days and months added up:
    a month of it on paper. With no span asked for it takes the last 30 days."""
    if not frm and not to:
        frm = time.strftime("%Y-%m-%d", time.localtime(time.time() - 29 * 86400))
    data = q_history(frm, to)
    days = list(reversed(data["days"]))
    months = data.get("months") or {}
    bits = [f"{_date(frm, True)} to {_date(to, True)}" if frm and to
            else ("up to " + _date(to, True) if to else "since " + _date(frm, True))]
    for key, word in (("printed", "printed"), ("failed", "failed"), ("cancelled", "cancelled")):
        n = sum(d[key] for d in days)
        if n:
            bits.append(f"{n} {word}")
    if not days:
        bits.append("nothing printed")
    bits += _sum_bits(sum(d["minutes"] for d in days), sum(d["grams"] for d in days))
    doc = pdflib.Doc("Print history")
    sheet = Sheet(doc, "Print history", "   ·   ".join(bits), _history_cols())
    seen = None
    for d in days:
        month = d["date"][:7]
        if month != seen:
            seen = month
            sheet.room(40)
            w = sheet.page.text(LEFT, sheet.y + 14, _month(month), 12, True)
            if months.get(month):
                sheet.page.text(LEFT + w + 4, sheet.y + 14, _cost_line(months[month]), 8.5, color=FAINT,
                                max_width=RIGHT - LEFT - w - 4)
            sheet.take(24)
        sheet.room(24 + ROW)                      # a day's line stays with its first print
        w = sheet.page.text(LEFT, sheet.y + 12, _date(d["date"]), 10.5, True)
        parts = [f"{d['printed']} printed"] if d["printed"] else []
        parts += [f"{d[key]} {key}" for key in ("failed", "cancelled") if d[key]]
        parts += _sum_bits(d["minutes"], d["grams"])
        sheet.page.text(LEFT + w + 4, sheet.y + 12, "   ·   " + "   ·   ".join(parts), 9, color=FAINT,
                        max_width=RIGHT - LEFT - w - 4)
        sheet.take(22)
        for r in d["rows"]:
            sheet.room(ROW)
            _history_row(sheet.page, r, sheet.y)
            sheet.take(ROW)
    if not days:
        sheet.room(ROW)
        sheet.page.text(LEFT, sheet.y + 16, "Nothing printed in this span.", 10, color=FAINT)
    return "print-history.pdf", doc.bytes()
