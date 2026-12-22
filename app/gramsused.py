"""What a print really used, read off its own sliced file.

`layer_table` streams a sliced file (a stream of byte chunks, never the whole file in memory) and writes down
what every layer put out: how high it sits, how thick it is, and the millimetres each head's filament moved.
`used` answers the shop's question from that table together with what the slicer and the printer said: how many
grams of which spool a print that stopped part-way really took.

Nothing is guessed. Grams per millimetre come from the sliced file's own totals (its `filament used` lines), so
no density table is needed, and a print whose usage cannot be worked out comes back with no grams and plain
words saying why. Slots follow the slicer: tool `T0` is slot 1 and `T15` is slot 16, the numbering `gcode.parse`
reports.
"""
import math
import re

MAX_SLOTS = 16              # T0 .. T15
_MIN_Z_STEP = 0.04          # a height move smaller than this is the same layer (what the viewer uses)
_FINISHED = frozenset(("printed", "finished", "complete", "completed", "done", "success", "ok"))

# A slicer writes `.5` and `-.8` as readily as `0.5` and `-0.8`, so a number never has to start with a digit.
_NUM = r"-?(?:\d+\.?\d*|\.\d+)"

_LAYER_RE = re.compile(r"^\s*[;|]+\s*(LAYER_CHANGE|CHANGE_LAYER|LAYER[:\s]+\d+)", re.I)
_HEIGHT_RE = re.compile(r"^\s*[;|]+\s*(Z_HEIGHT|LAYER_HEIGHT|HEIGHT|Z)\s*[:=]?\s*(" + _NUM + r")\s*$", re.I)
_CMD_RE = re.compile(r"^([GM])\s*(\d+)")
_TOOL_RE = re.compile(r"^T\s*(\d+)\b")
_ARG_RE = re.compile(r"([XYZE])(" + _NUM + r")")


def _lines(chunks):
    """Whole text lines from a stream of byte chunks, joining a line split across two chunks."""
    rest = b""
    for chunk in chunks or ():
        if not chunk:
            continue
        parts = chunk.split(b"\n")
        parts[0] = rest + parts[0]
        rest = parts.pop()
        for part in parts:
            yield part
    if rest:
        yield rest


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _args(body):
    """The X, Y, Z and E of a command; a damaged number is dropped, the rest of the line still counts."""
    out = {}
    for letter, value in _ARG_RE.findall(body):
        out.setdefault(letter, float(value))
    return out


class _Track:
    """What the file says about the machine: which head is active, absolute or relative extrusion, where E stands.

    E is kept per head (a dual-head machine carries one position each). `back` is filament a retraction pulled
    back: the priming that follows repays it instead of counting as new filament, so a retract is not counted
    twice and a retraction that is never repaid is simply not usage.
    """

    def __init__(self):
        self.tool = 0
        self.abs_e = True
        self.e = [0.0] * MAX_SLOTS
        self.back = [0.0] * MAX_SLOTS

    def move(self, code, args):
        """(slot, millimetres moved) for this command; negative millimetres are a retraction, None if no E."""
        if code == 92:
            if "E" in args:
                self.e[self.tool] = args["E"]
            return None
        if "E" not in args:
            return None
        if self.abs_e:
            de = args["E"] - self.e[self.tool]
            self.e[self.tool] = args["E"]
        else:
            de = args["E"]
            self.e[self.tool] += args["E"]
        return self.tool + 1, de

    def extruded(self, slot, de):
        """The filament this move really put out: 0 for a retraction, and repaid priming is not counted again."""
        if de < 0:
            self.back[slot - 1] += -de
            return 0.0
        if self.back[slot - 1]:
            repaid = min(self.back[slot - 1], de)
            self.back[slot - 1] -= repaid
            de -= repaid
        return de


def layer_table(chunks):
    """Stream a sliced file into its layers: {"count", "slots", "mm", "total_mm", "lead", "marked", "layers"}.

    Each layer is {"i", "z", "height", "mm"} where mm maps slot -> filament millimetres, and "mm" and
    "total_mm" are the file's own totals. Layers come from the slicer's marks (`;LAYER_CHANGE`,
    `; CHANGE_LAYER`, `;LAYER:n`, with `;Z:` / `;Z_HEIGHT:` for the height it sits at and `;HEIGHT:` /
    `;LAYER_HEIGHT:` for how thick it is, the names the viewer reads); a file with no marks is cut by its
    height moves instead. Filament extruded before the first mark (a purge line) goes into "lead" instead of
    making a phantom layer. Arcs (`G2`, `G3`) count like any other move, by the E the command carries. Only the
    layer records are kept, so the file itself never sits in memory.
    """
    track = _Track()
    layers = []
    lead = {}
    z = 0.0
    marked = False
    pending = False
    pend_z = None
    pend_h = None
    cur = None

    def open_layer(at_z):
        nonlocal cur, pending, pend_z, pend_h
        height = pend_h if pend_h is not None else at_z - (cur["z"] if cur else 0.0)
        cur = {"i": len(layers) + 1, "z": round(at_z, 4), "height": round(height, 4), "mm": {}}
        layers.append(cur)
        pending, pend_z, pend_h = False, None, None

    def put(slot, de):
        if cur is None:
            lead[slot] = round(lead.get(slot, 0.0) + de, 6)
        else:
            cur["mm"][slot] = round(cur["mm"].get(slot, 0.0) + de, 6)

    for raw in _lines(chunks):
        line = raw.decode("latin-1", "replace").strip()
        if not line:
            continue
        if line[0] in ";|":
            if _LAYER_RE.match(line):
                if not marked and layers:
                    # The file is slicer-marked after all: layers cut by height before the first mark were its
                    # lead-in (a purge line), not print layers, so they move to `lead`.
                    for lay in layers:
                        for slot, value in lay["mm"].items():
                            lead[slot] = round(lead.get(slot, 0.0) + value, 6)
                    layers.clear()
                    cur = None
                marked = True
                pending = True
                continue
            m = _HEIGHT_RE.match(line)
            if m and pending:
                value = _number(m.group(2))
                if value is not None:
                    if m.group(1).upper() in ("Z", "Z_HEIGHT"):
                        pend_z = value
                    else:
                        pend_h = value
            continue

        body = line.split(";")[0].strip()                     # a comment may follow a command
        m = _TOOL_RE.match(body)
        if m:
            tool = int(m.group(1))
            if 0 <= tool < MAX_SLOTS:
                track.tool = tool
            continue
        m = _CMD_RE.match(body)
        if not m:
            continue
        code = int(m.group(2))
        if m.group(1) == "M":
            if code == 82:
                track.abs_e = True
            elif code == 83:
                track.abs_e = False
            continue
        if code not in (0, 1, 2, 3, 92):
            continue
        if "E" not in body and "Z" not in body:
            continue                                       # a move with neither: nothing here counts
        args = _args(body)
        if code != 92 and "Z" in args:
            z = args["Z"]
        at_z = args.get("Z", z)
        if pending and code != 92:
            open_layer(at_z if pend_z is None else pend_z)
        moved = track.move(code, args)
        if moved is None:
            continue
        slot, de = moved
        de = track.extruded(slot, de)
        if de <= 0:
            continue
        if not marked:
            if cur is None or abs(at_z - cur["z"]) >= _MIN_Z_STEP:
                open_layer(at_z)          # no marks in this file: its height moves are its layers
        put(slot, de)

    mm = {}
    for lay in layers:
        for slot, value in lay["mm"].items():
            mm[slot] = round(mm.get(slot, 0.0) + value, 6)
    for slot, value in lead.items():
        mm[slot] = round(mm.get(slot, 0.0) + value, 6)
    return {"count": len(layers), "slots": sorted(mm), "mm": mm, "total_mm": round(sum(mm.values()), 3),
            "lead": lead, "marked": marked, "layers": layers}


def _filaments(facts):
    return {f["slot"]: f for f in ((facts or {}).get("filaments") or [])
            if isinstance(f, dict) and isinstance(f.get("slot"), int)}


def _ratios(facts, table):
    """Grams per millimetre for each slot, from the sliced file's own figures: no density table needed."""
    out = {}
    fil = _filaments(facts)
    totals = (table or {}).get("mm") or {}
    for slot, f in fil.items():
        grams, length = f.get("g"), f.get("mm") or totals.get(slot)
        if grams and length:
            out[slot] = grams / length
    if not out:
        total_g = (facts or {}).get("grams")
        total_mm = (table or {}).get("total_mm") or sum(f.get("mm") or 0.0 for f in fil.values())
        if total_g and total_mm and len(fil) <= 1:
            out[next(iter(fil)) if fil else 1] = total_g / total_mm
    return out


def _lead(table):
    return {slot: float(value) for slot, value in (table.get("lead") or {}).items()}


def _to_mm(table, target, cap=None):
    """Filament mm per slot up to the length the printer counted, the last layer cut in proportion.

    Filament before the first layer (the purge line) counts first, since a print that stopped early still
    purged. `cap` stops the walk at the layer the printer reached.
    """
    left = max(float(target), 0.0)
    per = {}
    done = 0

    def take(slot, value):
        per[slot] = round(per.get(slot, 0.0) + value, 6)

    for slot, value in _lead(table).items():
        if left <= 0:
            break
        got = min(value, left)
        take(slot, got)
        left -= got
    for index, lay in enumerate(table["layers"]):
        if left <= 0 or (cap is not None and done >= cap):
            break
        total = sum(lay["mm"].values())
        if total <= left + 1e-9:
            for slot, value in lay["mm"].items():
                take(slot, value)
            left -= total
        else:
            share = (left / total) if total > 0 else 0.0
            for slot, value in lay["mm"].items():
                take(slot, value * share)
            left = 0.0
        done = index + 1
    return per, done


def _to_layer(table, count):
    """Filament mm per slot for the whole layers up to the one the printer reached."""
    count = max(0, min(int(count), table["count"]))
    per = _lead(table)
    for lay in table["layers"][:count]:
        for slot, value in lay["mm"].items():
            per[slot] = round(per.get(slot, 0.0) + value, 6)
    return per, count


def _grams(per_mm, ratios, table):
    """Grams per slot from millimetres per slot, or None when a head's weight cannot be worked out."""
    grams = {}
    for slot, value in sorted(per_mm.items()):
        if value <= 0:
            continue
        ratio = ratios.get(slot)
        if ratio is None:
            return None
        grams[slot] = round(value * ratio, 2)
    return {s: g for s, g in grams.items() if g > 0}


def _unknown(why):
    return {"grams": {}, "how": "unknown", "why": why}


def _share(value):
    """A progress number as a fraction: 0.4 and 40 both mean 40%."""
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    if p > 1:
        p /= 100.0
    return min(max(p, 0.0), 1.0)


def _clamp(value):
    """A fraction already worked out (a counted length over the file's own): only kept within 0..1, never
    re-read as a percentage, so a printer counting a little more than the file says cannot shrink the answer."""
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    return min(max(p, 0.0), 1.0)


def _from_facts(facts, share, how, words):
    """A share of the slicer's grams, which only works when the print used a single head."""
    fil = _filaments(facts)
    if share is None:
        return _unknown("The printer's number is not a number.")
    if len(fil) > 1:
        return _unknown("The print ran more than one head and the printer only gave one total, "
                        "so which head used what cannot be worked out.")
    grams = (next(iter(fil.values())).get("g") if fil else None) or (facts or {}).get("grams")
    if not grams:
        return _unknown("The sliced file gives no filament weights to take a share of.")
    slot = next(iter(fil)) if fil else 1
    out = {slot: round(grams * share, 2)}
    return {"grams": out, "how": how, "why": words}


def used(facts, table, outcome, *, mm=None, layer=None, layers=None, progress=None):
    """How much a print used: {"grams": {slot: grams}, "how", "why"}.

    `facts` is what `gcode.parse` read off the sliced file, `table` is this module's `layer_table` for that same
    file (None when it was not read), and `outcome` is the print's outcome: "printed" or "finished" for one that
    ran to the end, anything else for one that stopped.

    A print that finished takes the slicer's own figures. A print that stopped is worked out from whatever the
    printer gave: `mm` (the filament length it counted), `layer` (the layer it got to), or `progress` (0.4 or 40).
    `layers` is the printer's total layer count; it comes with `layer` from the printer, and it never says how far
    the print got. `how` names the route that answered it ("slicer", "layers", "length", "progress") and `why`
    says it in plain words. Nothing is guessed: an answer that cannot be worked out gives no grams and says why.
    """
    o = (outcome or "").strip().lower()
    finished = o in _FINISHED
    ratios = _ratios(facts, table)
    fil = _filaments(facts)

    if finished:
        grams = {slot: round(f["g"], 2) for slot, f in sorted(fil.items()) if f.get("g")}
        if grams:
            return {"grams": grams, "how": "slicer", "why": "The print finished, so the slicer's own figures count."}
        total = (facts or {}).get("grams")
        if total and table and table.get("total_mm"):
            grams = {}
            for slot, value in sorted((table.get("mm") or {}).items()):
                if value > 0:
                    grams[slot] = round(total * value / table["total_mm"], 2)
            if grams:
                return {"grams": grams, "how": "slicer",
                        "why": "The slicer gave one weight for the whole print; its layers say which heads used what."}
        return _unknown("The sliced file gives no filament weights.")

    bad = [name for name, value in (("filament length", mm), ("layer", layer), ("progress", progress))
           if value is not None and _number(value) is None]
    if bad:
        return _unknown("The printer's %s is not a number." % " and ".join(bad))
    mm, layer, progress = _number(mm), _number(layer), _number(progress)
    if mm is not None and mm <= 0 and ((layer or 0) > 0 or (progress or 0) > 0):
        mm = None          # some drivers report 0 mm meaning "not counted", not "nothing used yet"
    if layer is not None and layer <= 0 and ((mm or 0) > 0 or (progress or 0) > 0):
        layer = None       # the same for layer 0: a file that never tells the printer its layers

    if mm is None and layer is None:
        if progress is None:
            return _unknown("The print stopped and nothing was said about how far it got.")
        share = _share(progress)
        return _from_facts(facts, share, "progress",
                           "The printer said it was %d%% through." % int(round((share or 0) * 100)))

    if table:
        if mm is not None and layer is not None:
            per, done = _to_mm(table, mm, cap=int(layer))
            how, words = "layers", ("The printer counted %s mm of filament by layer %d of %d; "
                                    "the sliced file's layers split that between its heads."
                                    % (_mm(mm), done, table["count"]))
        elif mm is not None:
            per, done = _to_mm(table, mm)
            how, words = "length", ("The printer counted %s mm of the %s mm this file uses; "
                                    "its layers say which head used each part."
                                    % (_mm(mm), _mm(table["total_mm"])))
        else:
            per, done = _to_layer(table, int(layer))
            how, words = "layers", "The printer stopped at layer %d of %d, so those layers count." % (done, table["count"])
        grams = _grams(per, ratios, table)
        if grams is None:
            return _unknown("The sliced file gives no weight for one of the heads this print used.")
        if not grams:
            return _unknown("Nothing of this print had been used yet.")
        return {"grams": grams, "how": how, "why": words}

    if mm is not None:
        length = sum((f.get("mm") or 0.0) for f in fil.values()) or (table or {}).get("total_mm")
        if not length:
            return _unknown("The printer gave a filament length, but the sliced file gives none to compare it with.")
        return _from_facts(facts, _clamp(float(mm) / length), "length",
                           "The printer counted %s mm of the %s mm this file uses." % (_mm(mm), _mm(length)))
    return _unknown("The print stopped at a layer the sliced file was not read for, so nothing could be counted.")


def _mm(value):
    return "%.1f" % float(value)
