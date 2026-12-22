"""The shared filament list: the public SpoolmanDB database of filament facts, read by the site itself.

Off until someone turns it on (the "filament_list" setting). While it is off nothing is asked for at all: no
request, no copy, nothing on the page. Turning it on asks once, in the background, and after that it asks again at
most once a week, only while it stays on. A request that fails keeps the copy made before it.

The list is SpoolmanDB (MIT, https://donkie.github.io/SpoolmanDB/), read from
https://donkie.github.io/SpoolmanDB/filaments.json. Nothing about the install is sent there: it is one public GET.
Its entries are checked and kept small — only the facts a spool needs, and a fact the entry does not have stays
null instead of being guessed.

filament-list.json  {"version": 1, "updated": "YYYY-MM-DD", "tried": "YYYY-MM-DDTHH:MM:SS", "items": [
    {"id", "label", "maker", "material", "finish", "colour", "hex", "hex2", "weight_g", "empty_g",
     "nozzle_c", "bed_c"}]}
"""
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request

import settings
from config import DATA, ValidationError, log
from store import atomic_write_text

URL = "https://donkie.github.io/SpoolmanDB/filaments.json"
FILE = os.path.join(DATA, "filament-list.json")
MAX_ANSWER = 16 * 1024 * 1024       # the whole list is a few MB; an answer bigger than this is not kept
MAX_ITEMS = 60000                  # and no more entries than this are kept
TIMEOUT = 60
WEEK = 7 * 24 * 3600               # asked for again no sooner than this after the last request
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
MAX_WORDS = 8
_ID_RE = re.compile(r"[^\s\x00-\x1f\x7f<>\"]+\Z")     # real ids hold "+", "(", "&" and more (pla+)
_HEX_RE = re.compile(r"[0-9a-fA-F]{6}\Z")
_WORD_RE = re.compile(r"[^\s/|,()+]+")

_lock = threading.RLock()
_gate = threading.Lock()
_cache = {"sig": None, "day": None, "tried": None, "items": []}
_busy = False
_problem = ""


class ListError(Exception):
    """The address did not give the list; the message is what a person is shown."""


# ------------------------------------------------------------------ One entry -> the facts we keep
def _words(v, n):
    """A name from the answer as plain words: no control or invisible characters, single spaces, at most n."""
    if not isinstance(v, str):
        return ""
    v = "".join(" " if c.isspace() else c for c in v if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(v.split())[:n]


def _grams(v):
    """A weight in grams -> whole grams, or None when the entry has no usable number."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        g = int(round(float(v)))
    except (TypeError, ValueError, OverflowError):
        return None
    return g if 0 <= g <= 100000 else None


def _degrees(v):
    """A temperature -> whole degrees, or None when the entry has no usable number."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        d = int(round(float(v)))
    except (TypeError, ValueError, OverflowError):
        return None
    return d if 0 < d <= 500 else None


def _mm(v):
    """A diameter in mm -> thousandths of a millimetre (1.75 -> 1750), or None when it is not a usable number."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(round(f * 1000)) if 0 < f <= 10 else None


def _hex(v):
    """A colour as #RRGGBB, or None. A value with more digits (one with an alpha channel) is not a colour here."""
    return "#" + v.upper() if isinstance(v, str) and _HEX_RE.match(v.strip()) else None


def _label(maker, material, colour):
    parts = []
    for p in (maker, material, colour):
        if p and p.lower() not in [x.lower() for x in parts]:
            parts.append(p)
    return " ".join(parts)


def _clean(e):
    """One entry of the answer -> the spool facts we keep, or None when it is not a filament entry."""
    eid = e.get("id")
    if not isinstance(eid, str) or not _ID_RE.match(eid.strip()) or len(eid) > 140:
        return None
    maker, material = _words(e.get("manufacturer"), 60), _words(e.get("material"), 40)
    colour, finish = _words(e.get("name"), 90), _words(e.get("finish"), 30)
    if not (colour or material):
        return None
    raw = [e.get("color_hex")] + (e.get("color_hexes") if isinstance(e.get("color_hexes"), list) else [])
    hexes, seen = [], set()
    for v in raw:
        h = _hex(v)
        if h and h not in seen and len(hexes) < 2:
            seen.add(h)
            hexes.append(h)
    hx, hx2 = (hexes + [None, None])[:2]
    return {
        "id": eid.strip(), "label": _label(maker, material, colour),
        "maker": maker or None, "material": material or None, "finish": finish or None,
        "colour": colour or None, "hex": hx, "hex2": hx2,
        "weight_g": _grams(e.get("weight")), "empty_g": _grams(e.get("spool_weight")),
        "nozzle_c": _degrees(e.get("extruder_temp")), "bed_c": _degrees(e.get("bed_temp")),
        "_d": _mm(e.get("diameter")),
    }


def _dedupe(items):
    """The list sells the same filament in more than one diameter. Entries whose facts are all the same are
    kept once, preferring the 1.75 mm one; another spool weight is another entry, or a 1 kg spool could be filled
    in as a 500 g one."""
    out = {}
    for e in items:
        k = (str(e["label"]).lower(), str(e["hex"] or ""), str(e["hex2"] or ""), str(e["weight_g"]), str(e["empty_g"]),
             str(e["nozzle_c"]), str(e["bed_c"]))
        was = out.get(k)
        rank = 0 if e["_d"] in (None, 1750) else 1
        if was is None or rank < was[0]:
            out[k] = (rank, e)
    return [v[1] for v in out.values()]


# ------------------------------------------------------------------ The copy on disk, and its search index
def _index(item):
    """An item plus what a search reads: one line of words, and the words of each field."""
    get = item.get
    fields = {"c": get("colour"), "m": get("maker"), "o": " ".join(x for x in (get("material"), get("finish")) if x)}
    row = dict(item)
    row["_t"] = " ".join(x.lower() for x in (get("maker"), get("material"), get("finish"), get("colour"),
                                             get("label")) if x)
    for k, v in fields.items():
        row["_" + k] = frozenset(_WORD_RE.findall((v or "").lower()))
    return row


def _read():
    """The cached copy (with its search index), re-read when the file changed."""
    try:
        st = os.stat(FILE)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    with _lock:
        if _cache["sig"] != sig:
            d = {}
            if sig is not None:
                try:
                    with open(FILE, encoding="utf-8") as f:
                        got = json.load(f)
                    if isinstance(got, dict):
                        d = got
                except (OSError, ValueError) as e:
                    log(f"filamentdb: could not read the filament list copy: {e}")
            items = d.get("items") if isinstance(d.get("items"), list) else []
            _cache.update(sig=sig, day=d.get("updated") if isinstance(d.get("updated"), str) else None,
                          tried=d.get("tried") if isinstance(d.get("tried"), str) else None,
                          items=[_index(x) for x in items[:MAX_ITEMS] if isinstance(x, dict)])
        return _cache


def _row(r):
    """What the page gets for one item: the facts, and none of what the search uses."""
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _found(rows, words, limit):
    """Every word has to turn up somewhere in an item; the best-fitting ones come first, and the shorter labels
    ahead of the longer ones among those that fit equally well."""
    hits = []
    for r in rows:
        score = 0
        for w in words:
            if w not in r["_t"]:
                score = -1
                break
            score += 6 if w in r["_c"] else 4 if w in r["_m"] else 3 if w in r["_o"] else 1
        if score >= 0:      # an item where one of the words is nowhere is not an answer at all
            hits.append((-score, len(r["label"]), r["id"], r))
    hits.sort(key=lambda h: h[:3])
    return [_row(h[3]) for h in hits[:limit]]


# ------------------------------------------------------------------ Asking for the list
def _stamp(s):
    """The time in a "tried" or "updated" value, or None when it holds none."""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(str(s), fmt))
        except (TypeError, ValueError):
            continue
    return None


def _due():
    """Ask when nothing has been asked for yet, or the last request — a good one or not — is at least a week old.
    A failed one waits out the week too: a page load does not keep knocking at an address that did not answer."""
    t = _stamp(_cache["tried"] or _cache["day"])
    return t is None or time.time() - t >= WEEK


def _note():
    """Write down that a request was just made, keeping whatever copy there was."""
    with _lock:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        atomic_write_text(FILE, json.dumps(
            {"version": 1, "updated": _cache["day"], "tried": now, "items": [_row(r) for r in _cache["items"]]},
            indent=1, ensure_ascii=False))
        _cache.update(sig=None, tried=now)


def _fetch():
    """Ask once and write what comes back; anything wrong stops here and leaves the old copy alone."""
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "spooldog"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read(MAX_ANSWER + 1)
    except urllib.error.HTTPError as e:
        why = {404: "there is nothing at that address", 429: "it says there are too many requests",
               503: "it says it is not ready"}.get(e.code, f"it answered with error {e.code}")
        raise ListError(f"The shared filament list could not be read: {why}.")
    except Exception as e:       # no such host, refused, timed out
        log(f"filamentdb: {type(e).__name__}")
        raise ListError("The shared filament list could not be read: the address did not answer.")
    if len(raw) > MAX_ANSWER:
        raise ListError("The shared filament list answer was too big to keep.")
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, list):
        raise ListError("The shared filament list answer was not a list of filaments.")
    items = [x for x in (_clean(e) for e in data if isinstance(e, dict)) if x][:MAX_ITEMS]
    if not items:
        raise ListError("The shared filament list answer held no filaments.")
    items = _dedupe(items)
    day = time.strftime("%Y-%m-%d")
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    atomic_write_text(FILE, json.dumps({"version": 1, "updated": day, "tried": now,
                                        "items": [_row(x) for x in items]}, indent=1, ensure_ascii=False))
    with _lock:
        _cache.update(sig=None)
    return len(items)


def _ask(force=False):
    """Start the one request that may be running, in the background. `force` is a person having just turned it on."""
    global _busy
    with _gate:
        if _busy:
            return
        if not force and not _due():
            return
        _busy = True

    def run():
        global _busy, _problem
        try:
            n = _fetch()
            _problem = ""
            log(f"filamentdb: shared filament list has {n} entries")
        except ListError as e:
            _problem = str(e)
            log("filamentdb: " + _problem)
            _note()
        finally:
            _busy = False

    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ What the site asks for
def on_change():
    """Setup was saved: turning the list on asks for it right away, in the background."""
    if not settings.filament_list():
        return
    with _lock:
        _read()
        _ask(force=not _cache["items"])


def listing(q="", limit=""):
    """GET /api/filament-list: {"state", "updated", "message", "items"}. state is "off", "fetching", "ready" or
    "failed"; it is "ready" whenever a copy is here and the setting is on, whatever the last request did."""
    try:
        lim = int(str(limit).strip() or DEFAULT_LIMIT)
    except ValueError:
        raise ValidationError("The number of results is a whole number.")
    lim = max(1, min(lim, MAX_LIMIT))
    words = [w for w in _WORD_RE.findall(str(q or "").lower())][:MAX_WORDS]
    with _lock:
        c = _read()
        if not settings.filament_list():
            return {"state": "off", "updated": c["day"], "message": "", "items": []}
        _ask()
        if not c["items"]:
            return {"state": "fetching" if _busy else "failed", "updated": None,
                    "message": "" if _busy else _problem, "items": []}
        found = _found(c["items"], words, lim)
        return {"state": "ready", "updated": c["day"], "message": _problem, "items": found}
