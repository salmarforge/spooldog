"""Which spool is on a printer head: the one place that decides it.

The printer reports only the preset chosen on it (material, sub-type, the preset's vendor, a colour), never the
spool's real brand. match_head ranks the usable spools against that report: material must match, then the
finish the sub-type names, then open spools before sealed ones, then the brand (only when the vendor is real
evidence, not a printer maker's preset name), then the nearest colour. A spool the person chose for a head
comes before all that while the head reports what it did when they chose. Pure functions, no I/O.
"""
import re

CAP = 60            # no spool further than this in colour is "the one on the head"
CAP_FINISH = 75     # ... unless its finish is the one the head names (a preset's colour is only roughly the spool's)
CLOSE = 15          # two spools of a different kind this close in colour leave the match unsure
WEAK_VENDORS = {"", "generic", "snapmaker", "bambu", "bambu lab", "bambulab", "elegoo", "creality", "prusa",
                "anycubic"}


def hexdist(a, b):
    """Plain RGB distance between '#RRGGBB' colours (the same closeness the queue uses); huge when unreadable."""
    try:
        x = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
        y = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
        return sum((p - q) ** 2 for p, q in zip(x, y)) ** 0.5
    except (ValueError, TypeError, IndexError):
        return 1e9


_HUES = ((15, "red"), (40, "orange"), (68, "yellow"), (165, "green"), (195, "teal"), (255, "blue"), (290, "purple"),
         (340, "pink"), (361, "red"))


def colour_word(hx):
    r, g, b = (int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5))
    hi, lo = max(r, g, b), min(r, g, b)
    if hi < 0.2:
        return "black"
    if hi - lo < 0.12:
        return "white" if lo > 0.82 else "grey"
    d = hi - lo
    hue = 60 * (((g - b) / d) % 6 if hi == r else (b - r) / d + 2 if hi == g else (r - g) / d + 4)
    return next(name for top, name in _HUES if hue < top)


def same_colour(want, have):
    """Whether a spool of colour `have` can print the file colour `want`."""
    far = hexdist(want, have)
    # a file's pure red is a little over CAP from a real red spool: the same colour word gets the wider limit
    return far <= CAP or (far <= CAP_FINISH and colour_word(want) == colour_word(have))


def spool_for_colour(hx, rows):
    """The nearest usable spool that can print the file colour `hx`, or None."""
    fit = [r for r in rows if usable(r) and same_colour(hx, r["hex"])]
    return min(fit, key=lambda r: hexdist(hx, r["hex"]), default=None)


def _finish_of(text):
    """'matte', 'silk', 'high speed', 'plain' from free text; '' when it is empty."""
    t = str(text or "").strip().lower()
    if not t:
        return ""
    if "matte" in t:
        return "matte"
    if "silk" in t:
        return "silk"
    if "speed" in t or re.search(r"\b(hs|hf)\b", t):
        return "high speed"
    return "plain"


def head_finish(head):
    return _finish_of(head.get("sub"))


def spool_finish(row):
    """The spool's finish column; Spoolman rows have none, so their filament name says it when it can."""
    f = _finish_of(row.get("finish"))
    if f:
        return f
    name = _finish_of(row.get("colour"))
    return name if name != "plain" else ""


def strong_vendor(head):
    """The head's vendor when it says something about the spool; '' for a printer maker's preset name."""
    v = str(head.get("vendor") or "").strip()
    return "" if v.lower() in WEAK_VENDORS else v


def usable(row):
    """A spool that could be on a head: has a colour, isn't used up, isn't only wanted."""
    status = str(row.get("status") or "").strip().lower()
    return (not row.get("out") and not row.get("nocolour") and row.get("hex") not in (None, "", "rainbow")
            and not status.startswith(("out", "empty", "used up", "gone", "want")))


def is_open(row):
    return str(row.get("status") or "").strip().lower() != "unopened"


def _spool(row):
    out = {k: row.get(k, "") for k in ("colour", "hex", "material", "finish", "brand", "status")}
    if row.get("spoolman_id") is not None:
        out["spoolman_id"] = row["spoolman_id"]
    else:
        out["line"] = row.get("line")
    return out


def _kind(row):
    return (str(row.get("colour") or "").strip().lower(), str(row.get("brand") or "").strip().lower(),
            spool_finish(row))


def rank_spools(material, hx, rows, finish="", vendor="", cap=None, cap_finish=None, finish_of=None):
    """[(key, distance, row)] for usable spools of `material`, best first. key = (finish, open, brand,
    distance): each 0 is better. A spool with no finish known sits between a match and a mismatch."""
    mat = str(material or "").strip().upper()
    hx = str(hx or "")
    if not mat or not hx:
        return []
    want = str(finish or "").strip().lower()
    vendor = str(vendor or "").strip().lower()
    get_finish = finish_of or spool_finish
    out = []
    for r in rows:
        if not usable(r) or str(r.get("material") or "").strip().upper() != mat:
            continue
        d = hexdist(r["hex"], hx)
        f = get_finish(r)
        fin = 0 if not want or f == want else (1 if not f else 2)
        limit = cap_finish if (cap_finish is not None and want and f == want) else cap
        if limit is not None and d > limit:
            continue
        brand = 0 if not vendor or vendor in str(r.get("brand") or "").lower() else 1
        out.append(((fin, 0 if is_open(r) else 1, brand, round(d, 3)), d, r))
    out.sort(key=lambda x: x[0])
    return out


def rank(head, rows):
    """[(key, distance, row)] for the spools that can be on this head, best first. key = (finish, open, brand,
    distance): each 0 is better. A spool with no finish known sits between a match and a mismatch."""
    return rank_spools(
        head.get("type"),
        head.get("hex"),
        rows,
        finish=head_finish(head),
        vendor=strong_vendor(head),
        cap=CAP,
        cap_finish=CAP_FINISH,
    )


def _auto(head, rows):
    """The ranked guess for one head: None when no spool of that material is close enough in colour."""
    ranked = rank(head, rows)
    if not ranked:
        return None
    key, d, best = ranked[0]
    mat = str(best.get("material") or "").strip()
    want, f = head_finish(head), spool_finish(best)
    why, sure = [], True

    if want and key[0] == 2:
        sure = False
        why.append(f"no {want} {mat} in your list")
    rival = next((r for k, dd, r in ranked[1:] if k[:3] == key[:3] and dd - d <= CLOSE and _kind(r) != _kind(best)),
                 None)
    if rival is not None:
        sure = False
        a, b = str(best.get("colour") or "").strip(), str(rival.get("colour") or "").strip()
        if a.lower() == b.lower():
            why.append(f"two {a.lower()} {mat} spools are close")
        else:
            why.append(f"{a} and {b} ({mat}) are close in colour")
    if not why:
        why.append(_why(head, key, best, True))
    return {"spool": _spool(best), "sure": sure, "chosen": False, "asked": False, "why": ", ".join(why),
            "alts": [_spool(r) for _k, _d, r in ranked[1:3]]}


def _why(head, key, row, first):
    """'matte PLA, open spool, Acme, nearest colour': why a ranked spool fits the head."""
    mat = str(row.get("material") or "").strip()
    f = spool_finish(row)
    why = [f"{f} {mat}" if f and head_finish(head) else mat,
           "open spool" if is_open(row) else ("sealed spool, no open one fits" if first else "sealed spool")]
    if key[2] == 0 and strong_vendor(head):
        why.append(str(row.get("brand") or strong_vendor(head)))
    why.append("nearest colour" if first else "close in colour")
    return ", ".join(why)


def identity(row):
    """What a choice keeps of a spool: its Spoolman id, else its line in the list with colour, brand, material."""
    if row.get("spoolman_id") is not None:
        return {"spoolman_id": row["spoolman_id"]}
    return {"line": row.get("line"), **{k: str(row.get(k) or "") for k in ("colour", "brand", "material")}}


def find_spool(ident, rows):
    """The row a stored identity means, or None. A list row is found by its line when colour, brand and material
    still agree, else (lines moved after an edit) by the first row with that colour, brand and material."""
    if not isinstance(ident, dict):
        return None
    if ident.get("spoolman_id") is not None:
        return next((r for r in rows if r.get("spoolman_id") is not None
                     and str(r["spoolman_id"]) == str(ident["spoolman_id"])), None)
    norm = lambda r: tuple(str(r.get(k) or "").strip().lower() for k in ("colour", "brand", "material"))  # noqa: E731
    want = norm(ident)
    if not want[0]:
        return None
    same = [r for r in rows if r.get("spoolman_id") is None and norm(r) == want]
    return next((r for r in same if r.get("line") == ident.get("line")), None) or (same[0] if same else None)


def match_head(head, rows, chosen=None):
    """The spool on one printer head. chosen is the head's stored choice ({"spool", "report", "at"}, spool None
    while the site is asking). A choice made for the head's current report, whose spool is still in the list and
    usable, answers {"spool", "sure": True, "chosen": True, "why": "chosen by you", "alts"}. Otherwise the ranked
    guess (None when nothing fits) with "chosen": False, and "asked": True when a choice was there but no longer
    holds (the head reports another spool, or the chosen spool is gone or used up)."""
    if isinstance(chosen, dict):
        row = find_spool(chosen.get("spool"), rows) if chosen.get("report") == head_report(head) else None
        if row is not None and usable(row):
            return {"spool": _spool(row), "sure": True, "chosen": True, "asked": False, "why": "chosen by you",
                    "alts": [_spool(r) for _k, _d, r in rank(head, rows) if r is not row][:2]}
        auto = _auto(head, rows)
        return dict(auto, asked=True) if auto else None
    return _auto(head, rows)


def match_heads(loaded, rows, chosen=None):
    """printers.loaded() with match added to each present head (None when nothing fits). chosen: the stored
    choices by head number (as a string, the way the file keeps them). Not changed in place."""
    if not isinstance(loaded, dict) or not isinstance(loaded.get("heads"), list):
        return loaded
    chosen = chosen if isinstance(chosen, dict) else {}
    heads = []
    for h in loaded["heads"]:
        h = dict(h)
        if h.get("present"):
            h["match"] = match_head(h, rows or [], chosen.get(str(h.get("head"))))
        heads.append(h)
    return dict(loaded, heads=heads)


def candidates(head, rows, q="", chosen=None):
    """The pick list for one head: the ranked spools first (best first, each with why), then every other usable
    spool by name. q keeps the spools whose colour, brand, material and finish hold every word of it. head may be
    None (the printer isn't answering): then all usable spools by name."""
    words = str(q or "").lower().split()

    def hit(r):
        text = " ".join(str(r.get(k) or "") for k in ("colour", "brand", "material")) + " " + spool_finish(r)
        text = text.lower()
        return all(w in text for w in words)

    pick = find_spool((chosen or {}).get("spool"), rows) if isinstance(chosen, dict) else None
    out, seen = [], set()
    ranked = rank(head, rows) if head else []
    for i, (key, _d, r) in enumerate(ranked):
        seen.add(id(r))
        if hit(r):
            out.append(dict(_spool(r), why=_why(head, key, r, i == 0), chosen=r is pick))
    rest = sorted((r for r in rows if usable(r) and id(r) not in seen and hit(r)),
                  key=lambda r: (str(r.get("colour") or "").lower(), str(r.get("brand") or "").lower(),
                                 str(r.get("material") or "").lower()))
    for r in rest:
        f = spool_finish(r)
        out.append(dict(_spool(r), why=" ".join(x for x in (f, str(r.get("material") or "").strip()) if x),
                        chosen=r is pick))
    return out


def head_report(head):
    """What is kept of a head on a sent job, to book its grams by later."""
    return {k: str(head.get(k) or "") for k in ("type", "sub", "vendor", "hex")}
